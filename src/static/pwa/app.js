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
        currentImage: $("currentImage"), pendingImage: $("pendingImage"),
        currentEmpty: $("currentEmpty"), currentMeta: $("currentMeta"),
        jobOverlay: $("jobOverlay"), jobBar: $("jobBar"), jobTime: $("jobTime"), jobLabel: $("jobLabel"),
        pinRow: $("pinRow"), pinText: $("pinText"), unpin: $("unpinBtn"), nextChange: $("nextChange"),
        fileInput: $("fileInput"), picker: $("picker"), editor: $("editor"),
        previewFrame: $("previewFrame"), previewImg: $("previewImg"), previewBg: $("previewBg"),
        bgGroup: $("bgGroup"), change: $("changeBtn"), send: $("sendBtn"), toast: $("toast"),
        photoGrid: $("photoGrid"), photosEmpty: $("photosEmpty"), photosCount: $("photosCount"),
        sheet: $("photoSheet"), sheetFrame: $("sheetFrame"), sheetImg: $("sheetImg"), sheetBg: $("sheetBg"), sheetMeta: $("sheetMeta"),
        sheetShow: $("sheetShow"), sheetDelete: $("sheetDelete"),
        playlistList: $("playlistList"), playlistFooter: $("playlistFooter"),
        versionLine: $("versionLine"),
    };

    const state = {
        width: 800, height: 480,   // replaced by /api/v1/status
        file: null,                // original File
        previewUrl: null,
        pendingUrl: null,          // image shown on the frame while it refreshes
        pendingIsLocal: false,     // pendingUrl is an object URL we must revoke
        sending: false,            // a request that starts a display is in flight
        job: null,                 // last job seen from the server
        jobSyncedAt: 0,            // performance.now() when `job` was received
        watchJobId: null,          // job started (or found running) by this app: notify when it ends
        tab: "cadre",
        sheetPhoto: null,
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

    const hourFmt = new Intl.DateTimeFormat("fr", { hour: "2-digit", minute: "2-digit" });
    const dayFmt = new Intl.DateTimeFormat("fr", { weekday: "long" });
    const dateFmt = new Intl.DateTimeFormat("fr", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

    // "14:30", "demain 07:00", "samedi 07:00"
    function when(iso) {
        const date = new Date(iso);
        const days = Math.round((startOfDay(date) - startOfDay(new Date())) / 86400000);
        if (days === 0) return hourFmt.format(date);
        if (days === 1) return `demain ${hourFmt.format(date)}`;
        return `${dayFmt.format(date)} ${hourFmt.format(date)}`;
    }
    function startOfDay(date) { const d = new Date(date); d.setHours(0, 0, 0, 0); return d; }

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

    async function api(url, options = {}, timeoutMs) {
        const response = await fetchWithTimeout(url, options, timeoutMs);
        const data = await response.json().catch(() => ({}));
        return { response, data };
    }

    function el(tag, props = {}, children = []) {
        const node = Object.assign(document.createElement(tag), props);
        for (const child of [].concat(children)) if (child) node.append(child);
        return node;
    }

    function selectedValue(name) {
        return document.querySelector(`input[name="${name}"]:checked`).value;
    }

    // ---- tabs ---------------------------------------------------------------

    const TABS = ["cadre", "photos", "playlists", "reglages"];
    function showTab(tab) {
        if (!TABS.includes(tab)) tab = "cadre";
        state.tab = tab;
        document.querySelectorAll("[data-panel]").forEach((panel) => { panel.hidden = panel.dataset.panel !== tab; });
        document.querySelectorAll(".tab").forEach((link) => {
            if (link.dataset.tab === tab) link.setAttribute("aria-current", "page");
            else link.removeAttribute("aria-current");
        });
        if (tab === "photos") loadPhotos();
        if (tab === "playlists") loadPlaylists();
        if (tab === "reglages") showSettingsTab();
        window.scrollTo(0, 0);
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

        const pin = status.pin;
        els.pinRow.hidden = !pin;
        if (pin) els.pinText.textContent = pin.until ? `Gardée jusqu'à ${when(pin.until)}` : "Gardée affichée";

        els.nextChange.hidden = !status.next_change;
        if (status.next_change) {
            const next = new Date(status.next_change);
            els.nextChange.textContent = next > Date.now()
                ? `Prochain changement de la playlist vers ${when(status.next_change)}`
                : "La playlist reprend à son prochain passage";
        }
        renderDeploy(status.deploy);
        renderJob(status.job);
    }

    // "Version 613b9d8 · mise à jour auto il y a 5 minutes", or the auto-update problem.
    function renderDeploy(deploy) {
        const line = els.versionLine;
        line.classList.remove("warn");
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

    function jobRunning() {
        return !!(state.job && state.job.state === "processing");
    }

    function renderJob(job) {
        state.job = job || null;
        state.jobSyncedAt = performance.now();

        if (jobRunning()) {
            if (!state.watchJobId) state.watchJobId = job.id;   // e.g. app reopened mid-refresh
            if (!state.pendingUrl && job.preview_url) showPending(job.preview_url, "cover", false);
            els.jobLabel.textContent = job.label && job.label !== "Photo" ? job.label : "";
            els.jobOverlay.hidden = false;
            tickJob();
        } else {
            els.jobOverlay.hidden = true;
            if (job && job.id === state.watchJobId) {
                state.watchJobId = null;
                if (job.state === "done") {
                    // playlist labels are "Plugin · Instance": the instance name is what the user chose
                    const name = job.label && job.label !== "Photo" ? job.label.split(" · ").pop() : null;
                    toast(name ? `« ${name} » affiché sur le cadre ✓` : "Photo affichée sur le cadre ✓");
                    if (state.tab === "playlists") loadPlaylists();   // thumbnails were regenerated
                } else if (job.state === "error") {
                    toast(job.error || "Échec de l'affichage.", true);
                }
            }
            clearPending();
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
            els.jobTime.textContent = `${clock(elapsed)} — un écran couleur peut prendre 1 à 2 min`;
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
        els.sheetShow.disabled = busy;
        els.sheetShow.textContent = jobRunning() ? "Cadre occupé…" : "Afficher sur le cadre";
        document.querySelectorAll("[data-display]").forEach((button) => { button.disabled = busy; });
        document.getElementById("applySettings").disabled = busy;
    }

    let pollTimer;
    function scheduleNextPoll() {
        clearTimeout(pollTimer);
        if (document.visibilityState !== "visible") return;
        pollTimer = setTimeout(loadStatus, jobRunning() ? JOB_POLL_MS : POLL_MS);
    }

    // Common handling for every request that starts a display job (202 / 409 / error).
    async function startDisplay(url, options, { pendingUrl, pendingFit = "cover", pendingIsLocal = false } = {}) {
        if (state.sending || jobRunning()) return false;
        if (!navigator.onLine) { toast("Pas de connexion réseau.", true); return false; }
        state.sending = true;
        updateButtons();
        try {
            const { response, data } = await api(url, options, UPLOAD_TIMEOUT_MS);
            if (response.status === 409) {
                toast(data.error || "Le cadre est occupé.", true);
                if (data.job) renderJob(data.job);
                return false;
            }
            if (!response.ok || !data.success) throw new Error(data.error || `Erreur ${response.status}`);

            els.dot.className = "status-dot ok";
            state.watchJobId = data.job.id;
            clearPending();
            if (pendingUrl) showPending(pendingUrl, pendingFit, pendingIsLocal);
            if (data.status) renderStatus(data.status); else renderJob(data.job);
            goTo("cadre");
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
            const { response, data } = await api("/api/v1/pin", { method: "DELETE" });
            if (!response.ok) throw new Error(data.error || `Erreur ${response.status}`);
            renderStatus(data.status);
            toast("La playlist reprendra à son prochain passage.");
        } catch (e) {
            toast(e.message || "Impossible de libérer le cadre.", true);
        } finally {
            els.unpin.disabled = false;
        }
    }

    // ---- new photo ----------------------------------------------------------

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

    async function sendPhoto() {
        if (!state.file || state.sending || jobRunning()) return;
        els.send.textContent = "Préparation…";
        const fit = selectedValue("fit");
        const { blob, name, decoded } = await prepareUpload(state.file);
        const form = new FormData();
        form.append("image", blob, name);
        form.append("fit", fit);
        form.append("background", selectedValue("background"));
        form.append("pin", selectedValue("pin"));
        els.send.textContent = "Envoi…";

        const started = await startDisplay("/api/v1/display", { method: "POST", body: form }, {
            pendingUrl: decoded ? state.previewUrl : null, pendingFit: fit, pendingIsLocal: true,
        });
        if (started) {
            resetPicker();
            photosStale = true;
        }
    }

    // ---- photo history ------------------------------------------------------

    let photosStale = true;
    async function loadPhotos(force = false) {
        if (!force && !photosStale && els.photoGrid.childElementCount) return;
        try {
            const { response, data } = await api("/api/v1/photos");
            if (!response.ok) throw new Error();
            photosStale = false;
            renderPhotos(data.photos || []);
        } catch (e) {
            if (!els.photoGrid.childElementCount) els.photosEmpty.textContent = "Impossible de charger les photos.";
            els.photosEmpty.hidden = !!els.photoGrid.childElementCount;
        }
    }

    function renderPhotos(photos) {
        els.photoGrid.replaceChildren(...photos.map((photo) => el("button", {
            type: "button",
            title: `Envoyée ${timeAgo(photo.created)}`,
            onclick: () => openSheet(photo),
        }, el("img", { src: photo.thumb_url, alt: `Photo envoyée ${timeAgo(photo.created)}`, loading: "lazy" }))));
        els.photosEmpty.textContent = "Aucune photo envoyée pour l'instant.";
        els.photosEmpty.hidden = photos.length > 0;
        els.photosCount.textContent = photos.length ? `${photos.length} / 20` : "";
    }

    function openSheet(photo) {
        state.sheetPhoto = photo;
        els.sheetImg.src = photo.thumb_url;
        els.sheetBg.src = photo.thumb_url;
        els.sheetBg.hidden = !(photo.fit === "contain" && photo.background === "blur");
        els.sheetFrame.style.setProperty("--fit", photo.fit);
        els.sheetFrame.style.setProperty("--pad", photo.background === "black" ? "#000" : "#fff");
        const fitText = photo.fit === "contain" ? "photo entière" : "remplir";
        els.sheetMeta.textContent = `Envoyée le ${dateFmt.format(new Date(photo.created))} · ${fitText}`;
        document.querySelector('input[name="sheetPin"][value="none"]').checked = true;
        updateButtons();
        if (typeof els.sheet.showModal === "function") els.sheet.showModal();
        else els.sheet.setAttribute("open", "");
    }

    function closeSheet() {
        if (typeof els.sheet.close === "function") els.sheet.close();
        else els.sheet.removeAttribute("open");
    }

    async function showSheetPhoto() {
        const photo = state.sheetPhoto;
        if (!photo) return;
        const started = await startDisplay(`/api/v1/photos/${photo.id}/display`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pin: selectedValue("sheetPin") }),
        }, { pendingUrl: photo.thumb_url, pendingFit: photo.fit });
        if (started) closeSheet();
    }

    async function deleteSheetPhoto() {
        const photo = state.sheetPhoto;
        if (!photo || !confirm("Supprimer cette photo de l'historique ?")) return;
        try {
            const { response, data } = await api(`/api/v1/photos/${photo.id}`, { method: "DELETE" });
            if (!response.ok) throw new Error(data.error || `Erreur ${response.status}`);
            closeSheet();
            toast("Photo supprimée.");
            loadPhotos(true);
        } catch (e) {
            toast(e.message || "Suppression impossible.", true);
        }
    }

    // ---- playlists ----------------------------------------------------------

    async function loadPlaylists() {
        try {
            const { response, data } = await api("/api/v1/playlists");
            if (!response.ok) throw new Error();
            renderPlaylists(data);
        } catch (e) {
            if (!els.playlistList.childElementCount) {
                els.playlistList.replaceChildren(el("section", { className: "card" },
                    el("p", { className: "empty", textContent: "Impossible de charger les playlists." })));
            }
        }
    }

    function renderPlaylists(data) {
        const playlists = data.playlists || [];
        const hasContent = playlists.some((p) => p.plugins.length);

        const cards = playlists
            .filter((p) => p.plugins.length || p.active)
            .sort((a, b) => b.active - a.active)
            .map((playlist) => {
                const head = el("div", { className: "playlist-head" }, [
                    el("h2", { textContent: playlist.name }),
                    playlist.active ? el("span", { className: "badge", textContent: "Active" })
                        : el("small", { textContent: `${playlist.start_time}–${playlist.end_time}` }),
                ]);
                const items = el("ul", { className: "items" }, playlist.plugins.map((item) => {
                    const thumb = el("img", {
                        className: "item-thumb" + (item.image_url ? "" : " icon"),
                        src: item.image_url || item.icon_url, alt: "", loading: "lazy",
                    });
                    thumb.onerror = () => { thumb.onerror = null; thumb.className = "item-thumb icon"; thumb.src = item.icon_url; };
                    const button = el("button", {
                        type: "button", className: "btn small secondary", textContent: "Afficher",
                        onclick: () => startDisplay("/api/v1/playlists/display", {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ playlist: playlist.name, plugin_id: item.plugin_id, instance: item.name }),
                        }),
                    });
                    button.dataset.display = "";
                    button.setAttribute("aria-label", `Afficher ${item.name}`);
                    return el("li", { className: "item" }, [
                        thumb,
                        el("div", { className: "item-text" }, [
                            el("strong", { textContent: item.name }),
                            el("span", { textContent: item.latest_refresh ? `${item.plugin_name} · ${timeAgo(item.latest_refresh)}` : item.plugin_name }),
                        ]),
                        button,
                    ]);
                }));
                const children = [head];
                if (playlist.plugins.length) children.push(items);
                else children.push(el("p", { className: "empty", textContent: "Cette playlist est vide." }));
                if (playlist.active && playlist.plugins.length > 1) {
                    const next = el("button", {
                        type: "button", className: "btn secondary", textContent: "Passer au suivant",
                        onclick: () => startDisplay("/api/v1/playlists/next", { method: "POST" }),
                    });
                    next.dataset.display = "";
                    children.push(next);
                }
                return el("section", { className: "card" }, children);
            });

        if (!hasContent) {
            cards.push(el("section", { className: "card" }, [
                el("p", { className: "empty", textContent: "Ajoute des plugins (météo, calendrier, horloge…) à une playlist depuis l'interface complète, ils apparaîtront ici." }),
                el("a", { className: "btn secondary center", href: data.manage_url || "/playlist", textContent: "Gérer les playlists" }),
            ]));
        }
        els.playlistList.replaceChildren(...cards);

        const minutes = Math.round((data.cycle_interval_seconds || 3600) / 60);
        els.playlistFooter.textContent = hasContent
            ? `La playlist active change d'élément toutes les ${minutes >= 60 && minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`}.`
            : "";
        updateButtons();
    }

    // ---- settings: image rendering, refresh, SD card ------------------------

    const SETTING_DEFAULTS = { color_strength: 0.8, contrast: 1, saturation: 1, brightness: 1, sharpness: 1 };
    const IMAGE_KEYS = ["contrast", "saturation", "brightness", "sharpness"];
    const settings = { loaded: false, values: { ...SETTING_DEFAULTS }, previewUrl: null, previewSeq: 0 };

    function sliderInputs() {
        return [...document.querySelectorAll("#sliders .slider")].map((label) => ({
            key: label.dataset.key, input: label.querySelector("input"), output: label.querySelector("output"),
        }));
    }

    function renderSliders() {
        for (const { key, input, output } of sliderInputs()) {
            input.value = settings.values[key];
            output.textContent = key === "color_strength"
                ? `${Math.round(settings.values[key] * 100)} %`
                : Number(settings.values[key]).toFixed(2);
        }
    }

    function settingsBody(extra = {}) {
        const image = {};
        for (const key of IMAGE_KEYS) image[key] = Number(settings.values[key]);
        return JSON.stringify({ image, color_strength: Number(settings.values.color_strength), ...extra });
    }

    async function loadSettings() {
        try {
            const { response, data } = await api("/api/v1/settings");
            if (!response.ok) throw new Error();
            settings.values = { ...data.image, color_strength: data.color_strength };
            settings.loaded = true;
            $("clearToggle").checked = data.clear_before_display;
            $("panelLabel").textContent = data.panel.label || data.panel.display_type || "";
            $("swatches").replaceChildren(...data.panel.colors.map((color) => {
                const dot = document.createElement("i");
                dot.style.background = color.hex;
                return el("span", { className: "swatch" }, [dot, color.name]);
            }));
            // without a known panel there is no colour simulation: hide the slider that drives it
            document.querySelector('.slider[data-key="color_strength"]').hidden = !data.panel.colors.length;
            renderSliders();
            refreshPreview();
        } catch (e) {
            toast("Impossible de charger les réglages.", true);
        }
    }

    let previewTimer;
    function schedulePreview() {
        clearTimeout(previewTimer);
        previewTimer = setTimeout(refreshPreview, 350);
    }

    async function refreshPreview() {
        const seq = ++settings.previewSeq;
        $("simBadge").hidden = false;
        try {
            const response = await fetchWithTimeout("/api/v1/settings/preview", {
                method: "POST", headers: { "Content-Type": "application/json" }, body: settingsBody(),
            }, 30000);
            if (seq !== settings.previewSeq) return;   // a newer preview is on its way
            if (response.status === 404) {
                $("simImage").hidden = true;
                $("simEmpty").hidden = false;
                $("simEmpty").textContent = "Aucune image affichée pour l'instant";
                return;
            }
            if (!response.ok) throw new Error();
            const url = URL.createObjectURL(await response.blob());
            if (seq !== settings.previewSeq) { URL.revokeObjectURL(url); return; }
            if (settings.previewUrl && settings.previewUrl !== state.pendingUrl) URL.revokeObjectURL(settings.previewUrl);
            settings.previewUrl = url;
            $("simImage").src = url;
            $("simImage").hidden = false;
            $("simEmpty").hidden = true;
        } catch (e) {
            if (seq === settings.previewSeq && $("simImage").hidden) $("simEmpty").textContent = "Aperçu indisponible";
        } finally {
            if (seq === settings.previewSeq) $("simBadge").hidden = true;
        }
    }

    async function saveSettings(redisplay) {
        if (redisplay) {
            await startDisplay("/api/v1/settings", {
                method: "POST", headers: { "Content-Type": "application/json" }, body: settingsBody({ redisplay: true }),
            }, { pendingUrl: settings.previewUrl, pendingFit: "contain" });
            return;
        }
        try {
            const { response, data } = await api("/api/v1/settings", {
                method: "POST", headers: { "Content-Type": "application/json" }, body: settingsBody(),
            });
            if (!response.ok || !data.success) throw new Error(data.error);
            toast("Réglages enregistrés : ils s'appliqueront à la prochaine image.");
        } catch (e) {
            toast(e.message || "Enregistrement impossible.", true);
        }
    }

    async function saveClearToggle() {
        const input = $("clearToggle");
        try {
            const { response, data } = await api("/api/v1/settings", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ clear_before_display: input.checked }),
            });
            if (!response.ok || !data.success) throw new Error(data.error);
            toast(input.checked ? "L'écran sera nettoyé avant chaque image." : "Affichage rapide activé.");
        } catch (e) {
            input.checked = !input.checked;
            toast(e.message || "Enregistrement impossible.", true);
        }
    }

    const sizeFmt = new Intl.NumberFormat("fr", { maximumFractionDigits: 1 });
    function bytes(value) {
        const units = ["octets", "Ko", "Mo", "Go", "To"];
        let i = 0;
        while (value >= 1000 && i < units.length - 1) { value /= 1000; i++; }
        return `${sizeFmt.format(value)} ${units[i]}`;
    }

    async function loadSystem() {
        try {
            const { response, data } = await api("/api/v1/system");
            if (!response.ok) throw new Error();
            const { total, used, free, photos_bytes, photos_count, images_bytes } = data.storage;
            const percent = Math.round((used / total) * 100);
            const bar = $("storageBar");
            bar.style.width = `${percent}%`;
            bar.className = "meter-bar" + (percent >= 95 ? " full" : percent >= 85 ? " warn" : "");
            $("storagePercent").textContent = `${percent} % utilisé`;
            $("storageFree").textContent = `${bytes(free)} libres sur ${bytes(total)}`;
            const facts = [
                ["Photos de l'app", `${photos_count} · ${bytes(photos_bytes)}`],
                ["Images InkyPi (plugins compris)", bytes(images_bytes)],
            ];
            if (data.memory) facts.push(["Mémoire vive libre", `${bytes(data.memory.available)} sur ${bytes(data.memory.total)}`]);
            if (data.model) facts.push(["Appareil", data.model]);
            $("systemFacts").replaceChildren(...facts.map(([label, value]) => el("li", {}, [
                el("span", { textContent: label }), el("span", { textContent: value }),
            ])));
        } catch (e) {
            $("storageFree").textContent = "Espace disque indisponible";
        }
    }

    function showSettingsTab() {
        if (!settings.loaded) loadSettings(); else refreshPreview();   // the image may have changed
        loadAccess();
        loadSystem();
    }

    for (const { key, input } of sliderInputs()) {
        input.addEventListener("input", () => {
            settings.values[key] = Number(input.value);
            renderSliders();
            schedulePreview();
        });
    }
    $("resetSettings").addEventListener("click", () => {
        settings.values = { ...SETTING_DEFAULTS };
        renderSliders();
        refreshPreview();
    });
    $("saveSettings").addEventListener("click", () => saveSettings(false));
    $("applySettings").addEventListener("click", () => saveSettings(true));
    $("clearToggle").addEventListener("change", saveClearToggle);

    // ---- access: home address, Tailscale, frame screens ---------------------

    const REMOTE_STATES = {
        running: ["Connecté", "ok"], needs_login: ["À connecter", "warn"],
        stopped: ["Arrêté", "warn"], error: ["Erreur", "ko"], absent: ["Non installé", ""], off: ["Désactivé", ""],
    };

    function renderAccess(data) {
        const { local, remote } = data;
        const facts = [];
        if (local.wifi) facts.push(["Wi-Fi", local.wifi]);
        facts.push(["À la maison", local.url]);
        if (local.ip_url) facts.push(["ou", local.ip_url]);
        if (remote.state === "running" && remote.url) facts.push(["Partout", remote.url]);
        $("accessFacts").replaceChildren(...facts.map(([label, value]) => el("li", {}, [
            el("span", { textContent: label }), el("span", { className: "mono", textContent: value }),
        ])));

        const [pillText, pillClass] = REMOTE_STATES[remote.state] || ["", ""];
        $("remotePill").hidden = !pillText;
        $("remotePill").textContent = pillText ? `Tailscale · ${pillText}` : "";
        $("remotePill").className = `pill ${pillClass}`;

        const link = $("remoteLink"), connect = $("connectBtn"), hint = $("accessHint");
        link.hidden = connect.hidden = true;
        hint.hidden = false;
        if (remote.state === "running" && remote.https && remote.url) {
            if (data.https) {
                hint.textContent = "Tu utilises l'adresse HTTPS : l'app est installable (Partager → « Sur l'écran d'accueil » sur iPhone, menu ⋮ → « Installer l'application » sur Android).";
            } else {
                hint.textContent = "Pour installer l'app sur ton téléphone et y accéder hors de chez toi, ouvre l'adresse HTTPS (Tailscale doit être actif sur le téléphone).";
                link.textContent = "Ouvrir l'adresse HTTPS";
                link.href = remote.url;
                link.hidden = false;
            }
        } else if (remote.state === "running") {
            hint.textContent = "Tailscale est connecté mais le HTTPS n'est pas encore activé sur ton réseau Tailscale.";
            if (remote.enable_url) {
                link.textContent = "Activer le HTTPS";
                link.href = remote.enable_url;
                link.hidden = false;
            }
        } else if (remote.state === "needs_login" || remote.state === "stopped") {
            hint.textContent = "Relie le cadre à ton compte Tailscale (gratuit) pour y accéder de partout, en HTTPS.";
            if (remote.auth_url) {
                link.textContent = "Ouvrir la page de connexion Tailscale";
                link.href = remote.auth_url;
                link.hidden = false;
            } else {
                connect.hidden = false;
            }
        } else if (remote.state === "absent") {
            hint.textContent = "Accès à distance non installé : relance l'installation et réponds « oui » à l'accès à distance.";
        } else {
            hint.hidden = true;
        }
        $("accessActions").hidden = link.hidden && connect.hidden;
    }

    async function loadAccess() {
        try {
            const { response, data } = await api("/api/v1/access", {}, 30000);
            if (!response.ok) throw new Error();
            renderAccess(data);
        } catch (e) {
            $("accessFacts").replaceChildren(el("li", {}, el("span", { textContent: "Informations réseau indisponibles" })));
        }
    }

    async function connectTailscale() {
        const button = $("connectBtn");
        button.disabled = true;
        button.textContent = "Connexion…";
        try {
            const { response, data } = await api("/api/v1/access/connect", { method: "POST" }, 45000);
            if (data.remote) renderAccess(data);
            if (!response.ok || !data.success) throw new Error(data.error);
            const url = data.remote.auth_url || data.remote.enable_url;
            if (url) window.open(url, "_blank", "noopener");
            else if (data.remote.state === "running") toast("Le cadre est connecté à Tailscale ✓");
        } catch (e) {
            toast(e.message || "Connexion impossible.", true);
        } finally {
            button.disabled = false;
            button.textContent = "Connecter Tailscale";
        }
    }

    $("connectBtn").addEventListener("click", connectTailscale);
    $("welcomeBtn").addEventListener("click", () => startDisplay("/api/v1/screen/welcome", { method: "POST" }));
    $("testBtn").addEventListener("click", () => startDisplay("/api/v1/screen/test", { method: "POST" }));

    // ---- wiring -------------------------------------------------------------

    els.fileInput.addEventListener("change", onFileChosen);
    els.change.addEventListener("click", () => els.fileInput.click());
    els.send.addEventListener("click", sendPhoto);
    els.reload.addEventListener("click", loadStatus);
    els.unpin.addEventListener("click", releasePin);
    els.sheetShow.addEventListener("click", showSheetPhoto);
    els.sheetDelete.addEventListener("click", deleteSheetPhoto);
    els.sheet.addEventListener("click", (event) => { if (event.target === els.sheet) closeSheet(); });   // tap on backdrop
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

    setRatio(state.width, state.height);
    showTab(location.hash.slice(1));
    loadStatus();

    // Service workers need a secure context (HTTPS, or localhost).
    if ("serviceWorker" in navigator && window.isSecureContext) {
        navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" })
            .catch((e) => console.warn("Service worker registration failed", e));
    }
})();
