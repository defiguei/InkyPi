// InkyPi mobile app — vanilla JS, no build step.
(() => {
    "use strict";

    const UPLOAD_TIMEOUT_MS = 60000;  // only the upload: the Pi answers as soon as the file is saved
    const POLL_MS = 60000;            // idle status refresh
    const JOB_POLL_MS = 3000;         // while the e-ink screen is refreshing
    const JPEG_QUALITY = 0.9;

    const $ = (id) => document.getElementById(id);
    const els = {
        dot: $("statusDot"), name: $("frameName"), reload: $("reloadBtn"),
        currentFrame: $("currentFrame"), currentImage: $("currentImage"), pendingImage: $("pendingImage"),
        currentEmpty: $("currentEmpty"), currentMeta: $("currentMeta"),
        jobOverlay: $("jobOverlay"), jobBar: $("jobBar"), jobTime: $("jobTime"),
        fileInput: $("fileInput"), picker: $("picker"), editor: $("editor"),
        previewFrame: $("previewFrame"), previewImg: $("previewImg"), previewBg: $("previewBg"),
        bgGroup: $("bgGroup"), change: $("changeBtn"), send: $("sendBtn"), toast: $("toast"),
    };

    const state = {
        width: 800, height: 480,   // replaced by /api/v1/status
        file: null,                // original File
        previewUrl: null,
        pendingUrl: null,          // object URL shown on the frame while it refreshes
        sending: false,            // upload in flight
        job: null,                 // last job seen from the server
        jobSyncedAt: 0,            // performance.now() when `job` was received
        watchJobId: null,          // job started (or found running) by this app: notify when it ends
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

    function clock(seconds) {
        const s = Math.max(0, Math.round(seconds));
        return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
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
            scheduleNextPoll();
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
        renderJob(status.job);
    }

    // ---- display job (the e-ink refresh runs in the background on the Pi) ---

    function jobRunning() {
        return !!(state.job && state.job.state === "processing");
    }

    function renderJob(job) {
        state.job = job || null;
        state.jobSyncedAt = performance.now();

        if (jobRunning()) {
            if (!state.watchJobId) state.watchJobId = job.id;   // e.g. app reopened mid-refresh
            els.jobOverlay.hidden = false;
            tickJob();
        } else {
            els.jobOverlay.hidden = true;
            if (job && job.id === state.watchJobId) {
                state.watchJobId = null;
                if (job.state === "done") toast("Photo affichée sur le cadre ✓");
                else if (job.state === "error") toast(job.error || "Échec de l'affichage.", true);
            }
            clearPending();
        }
        updateSendButton();
    }

    // Progress between two polls is extrapolated locally, once per second.
    function tickJob() {
        if (!jobRunning()) return;
        const job = state.job;
        const elapsed = job.elapsed_seconds + (performance.now() - state.jobSyncedAt) / 1000;
        const progress = els.jobBar.parentElement;
        if (job.estimate_seconds) {
            progress.classList.remove("indeterminate");
            els.jobBar.style.width = `${Math.min(97, (elapsed / job.estimate_seconds) * 100)}%`;
            els.jobTime.textContent = elapsed < job.estimate_seconds
                ? `${clock(elapsed)} / environ ${clock(job.estimate_seconds)}`
                : `${clock(elapsed)} — presque fini…`;
        } else {
            progress.classList.add("indeterminate");
            els.jobBar.style.width = "";
            els.jobTime.textContent = `${clock(elapsed)} — un écran couleur peut prendre 1 à 2 min`;
        }
    }

    function showPending(url, fit) {
        if (!url) return;
        state.pendingUrl = url;
        els.pendingImage.src = url;
        els.pendingImage.style.setProperty("--fit", fit);
        els.pendingImage.hidden = false;
    }

    function clearPending() {
        if (!state.pendingUrl) return;
        els.pendingImage.hidden = true;
        els.pendingImage.removeAttribute("src");
        if (state.pendingUrl !== state.previewUrl) URL.revokeObjectURL(state.pendingUrl);
        state.pendingUrl = null;
    }

    function updateSendButton() {
        const busy = state.sending || jobRunning();
        els.send.disabled = busy;
        els.change.disabled = state.sending;
        if (!state.sending) els.send.textContent = jobRunning() ? "Cadre occupé…" : "Afficher sur le cadre";
    }

    let pollTimer;
    function scheduleNextPoll() {
        clearTimeout(pollTimer);
        if (document.visibilityState !== "visible") return;
        pollTimer = setTimeout(loadStatus, jobRunning() ? JOB_POLL_MS : POLL_MS);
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
        if (state.previewUrl && state.previewUrl !== state.pendingUrl) URL.revokeObjectURL(state.previewUrl);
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
        state.file = null;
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
            if (blob) return { blob, name: "photo.jpg", decoded: true };
        } catch (e) {
            console.warn("Client-side resize failed, sending original", e);
        }
        return { blob: file, name: file.name || "photo", decoded: false };
    }

    // ---- sending ------------------------------------------------------------

    async function send() {
        if (!state.file || state.sending || jobRunning()) return;
        if (!navigator.onLine) { toast("Pas de connexion réseau.", true); return; }

        state.sending = true;
        els.send.textContent = "Préparation…";
        updateSendButton();

        try {
            const fit = selectedValue("fit");
            const { blob, name, decoded } = await prepareUpload(state.file);
            const form = new FormData();
            form.append("image", blob, name);
            form.append("fit", fit);
            form.append("background", selectedValue("background"));

            els.send.textContent = "Envoi…";
            const response = await fetchWithTimeout("/api/v1/display", { method: "POST", body: form }, UPLOAD_TIMEOUT_MS);
            const data = await response.json().catch(() => ({}));

            if (response.status === 409) {
                toast(data.error || "Le cadre est occupé.", true);
                if (data.job) renderJob(data.job);
                return;
            }
            if (!response.ok || !data.success) throw new Error(data.error || `Erreur ${response.status}`);

            els.dot.className = "status-dot ok";
            state.watchJobId = data.job.id;
            if (decoded) showPending(state.previewUrl, fit);
            if (data.status) renderStatus(data.status); else renderJob(data.job);
            resetPicker();
        } catch (e) {
            const message = e.name === "AbortError"
                ? "L'envoi a pris trop de temps. Vérifie la connexion et réessaie."
                : e.message || "Envoi impossible.";
            toast(message, true);
        } finally {
            state.sending = false;
            updateSendButton();
            scheduleNextPoll();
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
        else clearTimeout(pollTimer);
    });
    window.addEventListener("online", loadStatus);
    window.addEventListener("offline", () => { els.dot.className = "status-dot ko"; });
    setInterval(tickJob, 1000);

    setRatio(state.width, state.height);
    loadStatus();

    // Service workers need a secure context (HTTPS, or localhost).
    if ("serviceWorker" in navigator && window.isSecureContext) {
        navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" })
            .catch((e) => console.warn("Service worker registration failed", e));
    }
})();
