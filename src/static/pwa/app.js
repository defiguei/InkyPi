// InkyPi mobile app — vanilla JS, no build step.
(() => {
    "use strict";

    const SEND_TIMEOUT_MS = 120000;   // e-ink refresh + image processing on a Pi can take a while
    const POLL_MS = 60000;
    const JPEG_QUALITY = 0.9;

    const $ = (id) => document.getElementById(id);
    const els = {
        dot: $("statusDot"), name: $("frameName"), reload: $("reloadBtn"),
        currentFrame: $("currentFrame"), currentImage: $("currentImage"),
        currentEmpty: $("currentEmpty"), currentMeta: $("currentMeta"),
        fileInput: $("fileInput"), picker: $("picker"), editor: $("editor"),
        previewFrame: $("previewFrame"), previewImg: $("previewImg"), previewBg: $("previewBg"),
        bgGroup: $("bgGroup"), change: $("changeBtn"), send: $("sendBtn"), toast: $("toast"),
    };

    const state = {
        width: 800, height: 480,   // replaced by /api/v1/status
        file: null,                // original File
        previewUrl: null,
        sending: false,
    };

    // ---- helpers ------------------------------------------------------------

    let toastTimer;
    function toast(message, isError = false) {
        els.toast.textContent = message;
        els.toast.classList.toggle("error", isError);
        els.toast.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { els.toast.hidden = true; }, isError ? 6000 : 3500);
    }

    const rtf = new Intl.RelativeTimeFormat("fr", { numeric: "auto" });
    function timeAgo(iso) {
        const date = new Date(iso);
        if (isNaN(date)) return "";
        const seconds = Math.round((date - Date.now()) / 1000);
        const units = [["day", 86400], ["hour", 3600], ["minute", 60]];
        for (const [unit, size] of units) {
            if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit);
        }
        return "à l'instant";
    }

    function describeRefresh(refresh) {
        if (!refresh || !refresh.refresh_time) return "Aucun affichage enregistré";
        let what;
        if (refresh.refresh_type === "Manual Update" && refresh.plugin_id === "image_upload") {
            what = "Photo envoyée";
        } else if (refresh.refresh_type === "Playlist") {
            what = [refresh.playlist, refresh.plugin_instance].filter(Boolean).join(" · ");
        } else {
            what = refresh.plugin_id || "Mise à jour";
        }
        return `${what} — ${timeAgo(refresh.refresh_time)}`;
    }

    function setRatio(width, height) {
        document.documentElement.style.setProperty("--ratio", `${width} / ${height}`);
    }

    async function fetchWithTimeout(url, options = {}, timeoutMs = 10000) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            return await fetch(url, { ...options, signal: controller.signal, cache: "no-store" });
        } finally {
            clearTimeout(timer);
        }
    }

    // ---- status -------------------------------------------------------------

    async function loadStatus() {
        els.reload.classList.add("spin");
        try {
            const response = await fetchWithTimeout("/api/v1/status");
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            renderStatus(await response.json());
            els.dot.className = "status-dot ok";
        } catch (e) {
            els.dot.className = "status-dot ko";
            els.currentMeta.textContent = navigator.onLine ? "Cadre injoignable" : "Hors ligne";
            if (els.currentImage.hidden) els.currentEmpty.textContent = "Cadre injoignable";
        } finally {
            els.reload.classList.remove("spin");
        }
    }

    function renderStatus(status) {
        state.width = status.width;
        state.height = status.height;
        setRatio(status.width, status.height);
        els.name.textContent = status.name || "InkyPi";
        els.currentMeta.textContent = describeRefresh(status.refresh);

        if (status.current_image) {
            if (els.currentImage.getAttribute("src") !== status.current_image) {
                els.currentImage.src = status.current_image;
            }
            els.currentImage.hidden = false;
            els.currentEmpty.hidden = true;
        } else {
            els.currentImage.hidden = true;
            els.currentEmpty.hidden = false;
            els.currentEmpty.textContent = "Aucune image";
        }
    }

    // ---- picking & preview --------------------------------------------------

    function selectedValue(name) {
        return document.querySelector(`input[name="${name}"]:checked`).value;
    }

    function updatePreviewStyle() {
        const fit = selectedValue("fit");
        const background = selectedValue("background");
        els.bgGroup.hidden = fit !== "contain";
        els.previewFrame.style.setProperty("--fit", fit);
        els.previewBg.hidden = !(fit === "contain" && background === "blur");
        els.previewFrame.style.setProperty("--pad", background === "black" ? "#000" : "#fff");
    }

    function onFileChosen() {
        const file = els.fileInput.files && els.fileInput.files[0];
        if (!file) return;
        state.file = file;
        if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
        state.previewUrl = URL.createObjectURL(file);
        els.previewImg.src = state.previewUrl;
        els.previewBg.src = state.previewUrl;
        els.picker.hidden = true;
        els.editor.hidden = false;
        updatePreviewStyle();
        els.previewImg.onerror = () => {
            // e.g. HEIC on Android: the browser can't decode it, the Pi can.
            els.previewImg.removeAttribute("src");
            els.previewBg.removeAttribute("src");
            toast("Aperçu indisponible pour ce format, l'image sera convertie par le cadre.");
        };
    }

    function resetPicker() {
        els.fileInput.value = "";
        els.editor.hidden = true;
        els.picker.hidden = false;
    }

    // Downscale on the phone so the Pi receives a small JPEG instead of a 12 MP photo.
    // The result still covers the whole display, so both "Remplir" and "Photo entière" work.
    async function prepareUpload(file) {
        try {
            const img = new Image();
            img.src = state.previewUrl;
            await img.decode();   // browsers apply the EXIF orientation when decoding
            const w = img.naturalWidth, h = img.naturalHeight;
            const scale = Math.min(1, Math.max(state.width / w, state.height / h));
            const canvas = document.createElement("canvas");
            canvas.width = Math.round(w * scale);
            canvas.height = Math.round(h * scale);
            const ctx = canvas.getContext("2d");
            ctx.imageSmoothingQuality = "high";
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
            if (blob) return { blob, name: "photo.jpg" };
        } catch (e) {
            console.warn("Client-side resize failed, sending original", e);
        }
        return { blob: file, name: file.name || "photo" };
    }

    // ---- sending ------------------------------------------------------------

    async function send() {
        if (!state.file || state.sending) return;
        if (!navigator.onLine) { toast("Pas de connexion réseau.", true); return; }

        state.sending = true;
        els.send.disabled = els.change.disabled = true;
        els.send.textContent = "Préparation…";

        try {
            const { blob, name } = await prepareUpload(state.file);
            const form = new FormData();
            form.append("image", blob, name);
            form.append("fit", selectedValue("fit"));
            form.append("background", selectedValue("background"));

            els.send.textContent = "Affichage en cours…";
            const response = await fetchWithTimeout("/api/v1/display", { method: "POST", body: form }, SEND_TIMEOUT_MS);
            const data = await response.json().catch(() => ({}));
            if (!response.ok || !data.success) throw new Error(data.error || `Erreur ${response.status}`);

            if (data.status) renderStatus(data.status);
            els.dot.className = "status-dot ok";
            toast("Photo affichée sur le cadre ✓");
            resetPicker();
        } catch (e) {
            const message = e.name === "AbortError"
                ? "Le cadre met trop de temps à répondre. Réessaie dans un instant."
                : e.message || "Envoi impossible.";
            toast(message, true);
        } finally {
            state.sending = false;
            els.send.disabled = els.change.disabled = false;
            els.send.textContent = "Afficher sur le cadre";
        }
    }

    // ---- wiring -------------------------------------------------------------

    els.fileInput.addEventListener("change", onFileChosen);
    els.change.addEventListener("click", () => els.fileInput.click());
    els.send.addEventListener("click", send);
    els.reload.addEventListener("click", loadStatus);
    document.querySelectorAll('input[name="fit"], input[name="background"]')
        .forEach((input) => input.addEventListener("change", updatePreviewStyle));

    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") loadStatus();
    });
    setInterval(() => { if (document.visibilityState === "visible" && !state.sending) loadStatus(); }, POLL_MS);
    window.addEventListener("online", loadStatus);
    window.addEventListener("offline", () => { els.dot.className = "status-dot ko"; });

    setRatio(state.width, state.height);
    loadStatus();

    // Service workers need a secure context (HTTPS, or localhost).
    if ("serviceWorker" in navigator && window.isSecureContext) {
        navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" })
            .catch((e) => console.warn("Service worker registration failed", e));
    }
})();
