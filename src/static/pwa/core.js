// InkyPi mobile app — vanilla JS, no build step.
// core.js: shared helpers, status of the frame, display jobs, tabs, sheets, "new photo".
// The other files (photos, playlists, widgets, settings) register their tab in Inky.tabs.
(() => {
    "use strict";

    const UPLOAD_TIMEOUT_MS = 90000;
    const POLL_MS = 60000;            // idle status refresh
    const JOB_POLL_MS = 3000;         // while the e-ink screen is refreshing
    const JPEG_QUALITY = 0.88;

    const $ = (id) => document.getElementById(id);
    const els = {
        dot: $("statusDot"), name: $("frameName"), reload: $("reloadBtn"),
        currentImage: $("currentImage"), pendingImage: $("pendingImage"),
        currentEmpty: $("currentEmpty"), currentMeta: $("currentMeta"),
        jobOverlay: $("jobOverlay"), jobBar: $("jobBar"), jobTime: $("jobTime"), jobLabel: $("jobLabel"),
        pinRow: $("pinRow"), pinText: $("pinText"), unpin: $("unpinBtn"),
        playlistRow: $("playlistRow"), playlistText: $("playlistText"), next: $("nextBtn"),
        fileInput: $("fileInput"), picker: $("picker"), editor: $("editor"),
        previewFrame: $("previewFrame"), previewImg: $("previewImg"), previewBg: $("previewBg"),
        bgGroup: $("bgGroup"), change: $("changeBtn"), send: $("sendBtn"), sendFolder: $("sendFolder"),
        toast: $("toast"), versionLine: $("versionLine"),
    };

    const state = {
        width: 800, height: 480,   // replaced by /api/v1/status
        status: null,
        file: null, previewUrl: null,
        pendingUrl: null, pendingIsLocal: false,
        sending: false,            // a request that starts a display is in flight
        job: null, jobSyncedAt: 0,
        watchJobId: null,          // job started (or found running) by this app: notify when it ends
        tab: "cadre",
        folders: [],               // [{id, name, count}] from the library, for selects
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
        for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
            if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit);
        }
        return "à l'instant";
    }

    const hourFmt = new Intl.DateTimeFormat("fr", { hour: "2-digit", minute: "2-digit" });
    const dayFmt = new Intl.DateTimeFormat("fr", { weekday: "long" });
    const shortDateFmt = new Intl.DateTimeFormat("fr", { day: "numeric", month: "short" });
    function startOfDay(date) { const d = new Date(date); d.setHours(0, 0, 0, 0); return d; }

    // "14:30", "demain 07:00", "samedi 07:00", "12 déc. 07:00"
    function when(iso) {
        const date = new Date(iso);
        const days = Math.round((startOfDay(date) - startOfDay(new Date())) / 86400000);
        if (days === 0) return hourFmt.format(date);
        if (days === 1) return `demain ${hourFmt.format(date)}`;
        if (days > 1 && days < 7) return `${dayFmt.format(date)} ${hourFmt.format(date)}`;
        return `${shortDateFmt.format(date)} ${hourFmt.format(date)}`;
    }

    function clock(seconds) {
        const s = Math.max(0, Math.round(seconds));
        return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }

    function plural(n, one, many) { return `${n} ${n > 1 ? many : one}`; }

    function setRatio(width, height) {
        document.documentElement.style.setProperty("--ratio", `${width} / ${height}`);
    }

    async function fetchWithTimeout(url, options = {}, timeoutMs = 15000) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            return await fetch(url, { ...options, signal: controller.signal, cache: "no-store" });
        } finally {
            clearTimeout(timer);
        }
    }

    async function api(url, options = {}, timeoutMs) {
        const response = await fetchWithTimeout(url, options, timeoutMs);
        const data = await response.json().catch(() => ({}));
        return { response, data };
    }

    function json(method, body) {
        return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) };
    }

    // api() that throws the server's message on failure
    async function call(url, options = {}, timeoutMs) {
        const { response, data } = await api(url, options, timeoutMs);
        if (!response.ok || data.success === false) {
            const err = new Error(data.error || `Erreur ${response.status}`);
            err.status = response.status;
            err.data = data;
            throw err;
        }
        return data;
    }

    function el(tag, props = {}, children = []) {
        const node = Object.assign(document.createElement(tag), props);
        for (const child of [].concat(children)) if (child !== null && child !== undefined && child !== false) node.append(child);
        return node;
    }

    function selectedValue(name) {
        const input = document.querySelector(`input[name="${name}"]:checked`);
        return input ? input.value : null;
    }
    function setRadio(name, value) {
        const input = document.querySelector(`input[name="${name}"][value="${value}"]`);
        if (input) input.checked = true;
    }

    function openSheet(dialog) {
        if (typeof dialog.showModal === "function") { if (!dialog.open) dialog.showModal(); }
        else dialog.setAttribute("open", "");
    }
    function closeSheet(dialog) {
        if (typeof dialog.close === "function") { if (dialog.open) dialog.close(); }
        else dialog.removeAttribute("open");
    }
    document.querySelectorAll("dialog.sheet").forEach((dialog) => {
        dialog.addEventListener("click", (event) => { if (event.target === dialog) closeSheet(dialog); });   // backdrop
    });

    // Text prompt in a sheet; resolves to the text, or null when cancelled.
    function ask(title, label, value = "", okLabel = "OK") {
        const dialog = $("askSheet");
        $("askTitle").textContent = title;
        $("askLabel").textContent = label;
        $("askOk").textContent = okLabel;
        const input = $("askInput");
        input.value = value;
        return new Promise((resolve) => {
            dialog.addEventListener("close", () => {
                resolve(dialog.returnValue === "ok" && input.value.trim() ? input.value.trim() : null);
            }, { once: true });
            dialog.returnValue = "";
            openSheet(dialog);
            setTimeout(() => input.focus(), 50);
        });
    }

    // "Afficher" sheet with the keep choice; onGo(pin) must call startDisplay.
    let displayAction = null;
    function askDisplay(title, text, onGo, { pins = true, defaultPin = "none", allowNone = true } = {}) {
        $("displayTitle").textContent = title;
        $("displayText").textContent = text || "";
        $("displayText").hidden = !text;
        $("displayPins").hidden = !pins;
        document.querySelector('input[name="displayPin"][value="none"]').parentElement.hidden = !allowNone;
        setRadio("displayPin", defaultPin);
        displayAction = onGo;
        updateButtons();
        openSheet($("displaySheet"));
    }
    $("displayGo").addEventListener("click", async () => {
        if (!displayAction) return;
        const started = await displayAction(selectedValue("displayPin"));
        if (started) closeSheet($("displaySheet"));
    });

    // ---- tabs ---------------------------------------------------------------

    const tabs = {};   // name -> { show() }
    const TABS = ["cadre", "photos", "playlists", "widgets", "reglages"];
    function showTab(tab) {
        if (!TABS.includes(tab)) tab = "cadre";
        const changed = state.tab !== tab;
        state.tab = tab;
        document.querySelectorAll("[data-panel]").forEach((panel) => { panel.hidden = panel.dataset.panel !== tab; });
        document.querySelectorAll(".tab").forEach((link) => {
            if (link.dataset.tab === tab) link.setAttribute("aria-current", "page");
            else link.removeAttribute("aria-current");
        });
        document.body.dataset.tab = tab;
        if (tabs[tab] && tabs[tab].show) tabs[tab].show();
        if (tab === "cadre") loadFolders();
        if (changed) window.scrollTo(0, 0);
    }
    function goTo(tab) {
        if (location.hash !== `#${tab}`) location.hash = tab;   // keeps the back button useful
        else showTab(tab);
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

    const KIND_LABEL = { photo: "Photo", widget: "Widget", screen: "Écran" };
    function describeCurrent(current) {
        if (!current || !current.since) return "Aucun affichage enregistré";
        let what = current.label || KIND_LABEL[current.kind] || "Image";
        if (current.kind === "photo" && current.label && current.label !== "Photo") what = `Photo « ${current.label} »`;
        return `${what} — ${timeAgo(current.since)}`;
    }

    function renderStatus(status) {
        state.status = status;
        state.width = status.width;
        state.height = status.height;
        setRatio(status.width, status.height);
        els.name.textContent = status.name || "InkyPi";
        document.title = status.name || "InkyPi";
        els.currentMeta.textContent = describeCurrent(status.current);

        if (status.current_image) {
            if (els.currentImage.getAttribute("src") !== status.current_image) els.currentImage.src = status.current_image;
            els.currentImage.hidden = false;
            els.currentEmpty.hidden = true;
        } else {
            els.currentImage.hidden = true;
            els.currentEmpty.hidden = false;
            els.currentEmpty.textContent = "Aucune image";
        }

        const pin = status.pin;
        els.pinRow.hidden = !pin || !!pin.playlist;
        if (pin && !pin.playlist) els.pinText.textContent = pin.until ? `Gardée jusqu'à ${when(pin.until)}` : "Gardée affichée";

        const playlist = status.playlist;
        let text = "";
        if (playlist) {
            text = `Playlist « ${playlist.name} »`;
            if (playlist.forced) text += pin && pin.until ? ` jusqu'à ${when(pin.until)}` : " (lancée à la main)";
            if (status.next_change) {
                const next = new Date(status.next_change);
                text += next > Date.now() ? ` · prochaine image vers ${when(status.next_change)}` : " · image suivante bientôt";
            }
        } else if (!pin && status.upcoming) {
            text = `Pas de playlist en cours · « ${status.upcoming.name} » commence ${when(status.upcoming.start)}`;
        } else if (!pin) {
            text = "Pas de playlist en cours : l'image reste affichée.";
        }
        els.playlistRow.hidden = !text;
        els.playlistText.textContent = text;
        els.next.hidden = !playlist;
        if (playlist && playlist.forced) {
            els.pinRow.hidden = false;
            els.pinText.textContent = "Playlist lancée à la main";
        }
        renderDeploy(status.deploy, status.pwa_version);
        renderJob(status.job);
    }

    // "Version 613b9d8 · mise à jour auto il y a 5 minutes", or the auto-update problem.
    const APP_VERSION = document.querySelector('script[src*="core.js"]').src.split("v=")[1];
    function renderDeploy(deploy, serverVersion) {
        const line = els.versionLine;
        line.classList.remove("warn");
        if (serverVersion && APP_VERSION && serverVersion !== APP_VERSION) {
            line.textContent = "Nouvelle version de l'app : ferme-la et rouvre-la.";
            line.classList.add("warn");
            return;
        }
        if (!deploy || !deploy.commit) { line.textContent = ""; return; }
        const update = deploy.autoupdate;
        if (update && ["rolled_back", "failed", "blocked"].includes(update.result)) {
            line.textContent = `⚠ ${update.message} (${timeAgo(update.time)})`;
            line.classList.add("warn");
            return;
        }
        line.textContent = update && update.result === "ok"
            ? `Version ${deploy.commit} · mise à jour auto ${timeAgo(update.time)}`
            : `Version ${deploy.commit}`;
    }

    // ---- display job (the e-ink refresh runs in the background on the Pi) ---

    function jobRunning() { return !!(state.job && state.job.state === "processing"); }

    function renderJob(job) {
        const wasRunning = jobRunning();
        state.job = job || null;
        state.jobSyncedAt = performance.now();

        if (jobRunning()) {
            if (!state.watchJobId && job.source !== "playlist") state.watchJobId = job.id;   // e.g. app reopened mid-refresh
            if (!state.pendingUrl && job.preview_url) showPending(job.preview_url, "cover", false);
            els.jobLabel.textContent = job.label && job.label !== "Photo" ? job.label : "";
            els.jobOverlay.hidden = false;
            tickJob();
        } else {
            els.jobOverlay.hidden = true;
            if (job && job.id === state.watchJobId) {
                state.watchJobId = null;
                if (job.state === "done") {
                    toast(job.label && job.label !== "Photo" ? `« ${job.label} » affiché sur le cadre ✓` : "Photo affichée sur le cadre ✓");
                } else if (job.state === "error") {
                    toast(job.error || "Échec de l'affichage.", true);
                }
            }
            clearPending();
            if (wasRunning) Object.values(tabs).forEach((t) => t.onJobDone && t.onJobDone());
        }
        updateButtons();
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
            els.jobTime.textContent = `${clock(elapsed)} — un écran couleur peut prendre 1 min`;
        }
    }

    function showPending(url, fit, isLocal) {
        if (!url) return;
        state.pendingUrl = url;
        state.pendingIsLocal = isLocal;
        els.pendingImage.src = url;
        els.pendingImage.style.setProperty("--fit", fit);
        els.pendingImage.hidden = false;
    }

    function clearPending() {
        if (!state.pendingUrl) return;
        els.pendingImage.hidden = true;
        els.pendingImage.removeAttribute("src");
        if (state.pendingIsLocal && state.pendingUrl !== state.previewUrl) URL.revokeObjectURL(state.pendingUrl);
        state.pendingUrl = null;
        state.pendingIsLocal = false;
    }

    function updateButtons() {
        const busy = state.sending || jobRunning();
        els.send.disabled = busy;
        els.change.disabled = state.sending;
        if (!state.sending) els.send.textContent = jobRunning() ? "Cadre occupé…" : "Afficher sur le cadre";
        document.querySelectorAll("[data-display]").forEach((button) => {
            button.disabled = busy;
            button.classList.toggle("is-busy", jobRunning());
        });
    }

    let pollTimer;
    function scheduleNextPoll() {
        clearTimeout(pollTimer);
        if (document.visibilityState !== "visible") return;
        pollTimer = setTimeout(loadStatus, jobRunning() ? JOB_POLL_MS : POLL_MS);
    }

    // Common handling for every request that starts a display job (202 / 409 / error).
    async function startDisplay(url, options, { pendingUrl, pendingFit = "cover", pendingIsLocal = false, stay = false } = {}) {
        if (state.sending || jobRunning()) {
            toast("Le cadre est occupé, réessaie quand l'image est affichée.", true);
            return false;
        }
        if (!navigator.onLine) { toast("Pas de connexion réseau.", true); return false; }
        state.sending = true;
        updateButtons();
        try {
            const { response, data } = await api(url, options, UPLOAD_TIMEOUT_MS);
            if (response.status === 409 && data.job) {
                toast(data.error || "Le cadre est occupé.", true);
                renderJob(data.job);
                return false;
            }
            if (!response.ok || !data.success) throw new Error(data.error || `Erreur ${response.status}`);

            els.dot.className = "status-dot ok";
            state.watchJobId = data.job.id;
            clearPending();
            if (pendingUrl) showPending(pendingUrl, pendingFit, pendingIsLocal);
            if (data.status) renderStatus(data.status); else renderJob(data.job);
            if (!stay) goTo("cadre");
            return true;
        } catch (e) {
            const message = e.name === "AbortError"
                ? "L'envoi a pris trop de temps. Vérifie la connexion et réessaie."
                : e.message || "Envoi impossible.";
            toast(message, true);
            return false;
        } finally {
            state.sending = false;
            updateButtons();
            scheduleNextPoll();
        }
    }

    async function releasePin() {
        els.unpin.disabled = true;
        try {
            const data = await call("/api/v1/pin", { method: "DELETE" });
            renderStatus(data.status);
            toast(data.status.playlist ? "Les playlists reprennent." : "Libérée : la prochaine playlist reprendra la main.");
        } catch (e) {
            toast(e.message || "Impossible de libérer le cadre.", true);
        } finally {
            els.unpin.disabled = false;
        }
    }

    // ---- folders (shared by Photos and the "new photo" card) -----------------

    async function loadFolders() {
        try {
            const data = await call("/api/v1/library");
            setLibrary(data);
        } catch (e) { /* keep the previous list */ }
    }
    const libraryListeners = [];
    function setLibrary(data) {
        state.folders = data.folders || [];
        renderFolderSelect();
        libraryListeners.forEach((fn) => fn(data));
    }
    function renderFolderSelect() {
        const current = els.sendFolder.value;
        els.sendFolder.replaceChildren(el("option", { value: "", textContent: "Sans dossier" }),
            ...state.folders.map((f) => el("option", { value: f.id, textContent: f.name })));
        els.sendFolder.value = state.folders.some((f) => f.id === current) ? current : "";
    }

    // ---- image preparation (shared with the photo import) --------------------

    // Downscale on the phone so the Pi receives a small JPEG instead of a 12 MP photo.
    // maxSide covers the frame twice, so "Remplir" and "Photo entière" both stay sharp.
    async function downscale(file, maxSide) {
        let source = null;
        try {
            if (window.createImageBitmap) {
                source = await createImageBitmap(file, { imageOrientation: "from-image" });
            } else {
                source = new Image();
                source.src = URL.createObjectURL(file);
                await source.decode();
            }
            const w = source.width || source.naturalWidth, h = source.height || source.naturalHeight;
            const scale = Math.min(1, maxSide / Math.max(w, h));
            const canvas = document.createElement("canvas");
            canvas.width = Math.round(w * scale);
            canvas.height = Math.round(h * scale);
            const ctx = canvas.getContext("2d");
            ctx.imageSmoothingQuality = "high";
            ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
            canvas.width = canvas.height = 0;   // free the memory now (iOS keeps canvases around)
            if (blob) return { blob, decoded: true };
        } catch (e) {
            console.warn("Client-side resize failed, sending original", e);
        } finally {
            if (source && source.close) source.close();
            if (source && source.src) URL.revokeObjectURL(source.src);
        }
        return { blob: file, decoded: false };
    }

    function maxSide() { return 2 * Math.max(state.width, state.height); }

    // ---- new photo (Cadre tab) ----------------------------------------------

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

    async function sendPhoto() {
        if (!state.file || state.sending || jobRunning()) return;
        els.send.textContent = "Préparation…";
        const file = state.file;
        const fit = selectedValue("fit");
        const meta = window.InkyExif ? await window.InkyExif.read(file) : {};
        const { blob, decoded } = await downscale(file, maxSide());
        const form = new FormData();
        form.append("image", blob, decoded ? "photo.jpg" : (file.name || "photo"));
        form.append("name", file.name || "");
        form.append("fit", fit);
        form.append("background", selectedValue("background"));
        form.append("pin", selectedValue("pin"));
        form.append("folder", els.sendFolder.value);
        form.append("modified", String(file.lastModified || ""));
        form.append("source_key", `${file.name}|${file.size}|${file.lastModified}`);
        if (meta.taken) form.append("taken", meta.taken);
        if (meta.lat != null) { form.append("lat", meta.lat); form.append("lon", meta.lon); }
        els.send.textContent = "Envoi…";

        const started = await startDisplay("/api/v1/display", { method: "POST", body: form }, {
            pendingUrl: decoded ? state.previewUrl : null, pendingFit: fit, pendingIsLocal: true,
        });
        if (started) {
            resetPicker();
            if (tabs.photos) tabs.photos.stale = true;
        }
    }

    // ---- wiring -------------------------------------------------------------

    els.fileInput.addEventListener("change", onFileChosen);
    els.change.addEventListener("click", () => els.fileInput.click());
    els.send.addEventListener("click", sendPhoto);
    els.reload.addEventListener("click", loadStatus);
    els.unpin.addEventListener("click", releasePin);
    els.next.addEventListener("click", () => startDisplay("/api/v1/frame/next", { method: "POST" }));
    document.querySelectorAll('input[name="fit"], input[name="background"]')
        .forEach((input) => input.addEventListener("change", updatePreviewStyle));

    window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") loadStatus();
        else clearTimeout(pollTimer);
    });
    window.addEventListener("online", loadStatus);
    window.addEventListener("offline", () => { els.dot.className = "status-dot ko"; });
    setInterval(tickJob, 1000);

    window.Inky = {
        $, el, state, tabs, toast, timeAgo, when, plural, api, call, json, selectedValue, setRadio,
        openSheet, closeSheet, ask, askDisplay, startDisplay, jobRunning, updateButtons, goTo, loadStatus,
        downscale, maxSide, setLibrary, loadFolders, libraryListeners, fetchWithTimeout,
        fmt: { hour: hourFmt, shortDate: shortDateFmt },
    };

    document.addEventListener("DOMContentLoaded", () => {
        setRatio(state.width, state.height);
        showTab(location.hash.slice(1));
        loadStatus();
        // Service workers need a secure context (HTTPS, or localhost).
        if ("serviceWorker" in navigator && window.isSecureContext) {
            navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" })
                .catch((e) => console.warn("Service worker registration failed", e));
        }
    });
})();
