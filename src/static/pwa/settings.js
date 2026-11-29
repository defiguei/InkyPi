// settings.js: frame (name, orientation, timezone), Wi-Fi, image rendering, access, refresh, SD card.
(() => {
    "use strict";
    const I = window.Inky;
    const { $, el } = I;

    const tab = { show, onJobDone() { if (I.state.tab === "reglages") refreshPreview(); } };
    I.tabs.reglages = tab;

    function show() {
        if (!settings.loaded) loadSettings(); else refreshPreview();   // the image may have changed
        loadWifi();
        loadAccess();
        loadSystem();
    }

    // ---- frame & image settings ------------------------------------------------------

    const SETTING_DEFAULTS = { color_strength: 0.8, contrast: 1, saturation: 1, brightness: 1, sharpness: 1 };
    const IMAGE_KEYS = ["contrast", "saturation", "brightness", "sharpness"];
    const settings = { loaded: false, values: { ...SETTING_DEFAULTS }, frame: null, previewUrl: null, previewSeq: 0 };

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

    function renderFrame(frame, timezones) {
        settings.frame = frame;
        $("setName").value = frame.name;
        I.setRadio("orientation", frame.orientation);
        $("setInverted").checked = frame.inverted;
        if (timezones && $("setTimezone").options.length !== timezones.length) {
            $("setTimezone").replaceChildren(...timezones.map((tz) => el("option", { value: tz, textContent: tz.replace(/_/g, " ") })));
        }
        $("setTimezone").value = frame.timezone;
    }

    async function loadSettings() {
        try {
            const data = await I.call("/api/v1/settings");
            settings.values = { ...data.image, color_strength: data.color_strength };
            settings.loaded = true;
            renderFrame(data.frame, data.timezones);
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
            I.toast("Impossible de charger les réglages.", true);
        }
    }

    $("saveFrame").addEventListener("click", async () => {
        const body = {
            name: $("setName").value, orientation: I.selectedValue("orientation"),
            inverted: $("setInverted").checked, timezone: $("setTimezone").value,
        };
        const turned = settings.frame && (body.orientation !== settings.frame.orientation || body.inverted !== settings.frame.inverted);
        if (turned && I.state.status && I.state.status.current_image) body.redisplay = true;
        try {
            const { response, data } = await I.api("/api/v1/settings", I.json("POST", body), 30000);
            if (response.status === 409) { I.toast(data.error, true); return; }
            if (!response.ok || !data.success) throw new Error(data.error || "Enregistrement impossible.");
            renderFrame(data.settings.frame, null);
            I.toast(turned ? "Enregistré : l'image est redessinée dans le nouveau sens." : "Réglages du cadre enregistrés.");
            if (data.job) I.state.watchJobId = data.job.id;
            I.loadStatus();
        } catch (e) {
            I.toast(e.message, true);
        }
    });

    let previewTimer;
    function schedulePreview() {
        clearTimeout(previewTimer);
        previewTimer = setTimeout(refreshPreview, 350);
    }

    async function refreshPreview() {
        if (!settings.loaded) return;
        const seq = ++settings.previewSeq;
        $("simBadge").hidden = false;
        try {
            const response = await I.fetchWithTimeout("/api/v1/settings/preview", {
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
            if (settings.previewUrl) URL.revokeObjectURL(settings.previewUrl);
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
            await I.startDisplay("/api/v1/settings", {
                method: "POST", headers: { "Content-Type": "application/json" }, body: settingsBody({ redisplay: true }),
            });
            return;
        }
        try {
            await I.call("/api/v1/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: settingsBody() });
            I.toast("Réglages enregistrés : ils s'appliqueront à la prochaine image.");
        } catch (e) {
            I.toast(e.message || "Enregistrement impossible.", true);
        }
    }

    async function saveClearToggle() {
        const input = $("clearToggle");
        try {
            await I.call("/api/v1/settings", I.json("POST", { clear_before_display: input.checked }));
            I.toast(input.checked ? "L'écran sera nettoyé avant chaque image." : "Affichage rapide activé.");
        } catch (e) {
            input.checked = !input.checked;
            I.toast(e.message || "Enregistrement impossible.", true);
        }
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

    // ---- Wi-Fi --------------------------------------------------------------------

    let wifiPoll = null;
    function bars(signal) {
        if (signal == null) return "";
        return signal >= 70 ? "▂▄▆█" : signal >= 50 ? "▂▄▆" : signal >= 30 ? "▂▄" : "▂";
    }

    function renderWifi(data) {
        const pill = $("wifiPill");
        pill.hidden = !data.available;
        if (!data.available) {
            $("wifiHint").textContent = "La gestion du Wi-Fi n'est pas disponible ici (NetworkManager absent).";
            $("wifiSaved").replaceChildren();
            $("wifiAdd").hidden = true;
            return;
        }
        $("wifiAdd").hidden = false;
        pill.textContent = data.current ? `${data.current} ${bars(data.signal)}` : "Non connecté";
        pill.className = `pill ${data.current ? "ok" : "warn"}`;
        const rows = (data.saved || []).map((net) => {
            const actions = [];
            if (!net.active) {
                actions.push(el("button", { type: "button", className: "btn small secondary", textContent: "Se connecter", onclick: () => connectWifi(net) }));
                actions.push(el("button", { type: "button", className: "btn small danger", textContent: "Oublier", onclick: () => forgetWifi(net) }));
            }
            return el("li", { className: "row" }, [
                el("span", { className: "row-main" }, [el("strong", { textContent: net.ssid }), el("small", { className: "meta", textContent: net.active ? "connecté en ce moment" : "enregistré" })]),
                ...actions,
            ]);
        });
        $("wifiSaved").replaceChildren(...rows);
        const sw = data.last_switch;
        if (sw && sw.state === "switching") {
            $("wifiHint").textContent = `Connexion à « ${sw.ssid} » en cours…`;
            clearTimeout(wifiPoll);
            wifiPoll = setTimeout(loadWifi, 4000);
        } else if (sw && sw.message && Date.now() / 1000 - sw.time < 600) {
            $("wifiHint").textContent = sw.message;
        } else {
            $("wifiHint").textContent = "Pour emmener le cadre ailleurs, ajoute ici le Wi-Fi de destination avant de partir : il s'y connectera tout seul en arrivant.";
        }
        if (data.networks) {
            $("wifiNetworks").replaceChildren(...data.networks.map((n) => el("option", { value: n.ssid, label: `${bars(n.signal)} ${n.secure ? "🔒" : ""}` })));
        }
    }

    async function loadWifi(scan = false) {
        try {
            renderWifi(await I.call(`/api/v1/wifi${scan ? "?scan=1" : ""}`, {}, scan ? 45000 : 20000));
            return true;
        } catch (e) {
            $("wifiHint").textContent = "Informations Wi-Fi indisponibles.";
            return false;
        }
    }

    $("wifiScan").addEventListener("click", async () => {
        const button = $("wifiScan");
        button.disabled = true;
        button.textContent = "…";
        if (await loadWifi(true)) {
            I.toast("Réseaux trouvés : touche le champ « Réseau » pour les voir.");
            $("wifiSsid").focus();
        }
        button.disabled = false;
        button.textContent = "Rechercher";
    });

    async function addWifi(connect) {
        const ssid = $("wifiSsid").value.trim();
        if (!ssid) { I.toast("Indique le nom du réseau.", true); return; }
        if (connect && !confirm(`Connecter le cadre à « ${ssid} » maintenant ?\n\nSi ton téléphone n'est pas sur ce réseau, tu perdras le contact avec le cadre (sauf via Tailscale). En cas d'échec, le cadre revient tout seul sur le réseau actuel.`)) return;
        try {
            const data = await I.call("/api/v1/wifi", I.json("POST", { ssid, password: $("wifiPassword").value, hidden: $("wifiHidden").checked, connect }), 30000);
            $("wifiPassword").value = "";
            $("wifiSsid").value = "";
            $("wifiAdd").open = false;
            renderWifi(data);
            I.toast(connect ? `Connexion à « ${ssid} »…` : `« ${ssid} » enregistré : le cadre s'y connectera quand il sera à portée.`);
            if (connect) setTimeout(loadWifi, 4000);
        } catch (e) {
            I.toast(e.message, true);
        }
    }
    $("wifiSave").addEventListener("click", () => addWifi(false));
    $("wifiConnect").addEventListener("click", () => addWifi(true));

    async function connectWifi(net) {
        if (!confirm(`Connecter le cadre à « ${net.ssid} » maintenant ?\n\nSi ton téléphone n'est pas sur ce réseau, tu perdras le contact avec le cadre (sauf via Tailscale). En cas d'échec, le cadre revient tout seul sur le réseau actuel.`)) return;
        try {
            await I.call("/api/v1/wifi/connect", I.json("POST", { name: net.name }));
            I.toast(`Connexion à « ${net.ssid} »…`);
            setTimeout(loadWifi, 4000);
        } catch (e) { I.toast(e.message, true); }
    }
    async function forgetWifi(net) {
        if (!confirm(`Oublier le réseau « ${net.ssid} » ?`)) return;
        try {
            renderWifi(await I.call(`/api/v1/wifi/${encodeURIComponent(net.name)}`, { method: "DELETE" }));
        } catch (e) { I.toast(e.message, true); }
    }

    // ---- SD card, power -------------------------------------------------------------

    const sizeFmt = new Intl.NumberFormat("fr", { maximumFractionDigits: 1 });
    function bytes(value) {
        const units = ["octets", "Ko", "Mo", "Go", "To"];
        let i = 0;
        while (value >= 1000 && i < units.length - 1) { value /= 1000; i++; }
        return `${sizeFmt.format(value)} ${units[i]}`;
    }

    async function loadSystem() {
        try {
            const data = await I.call("/api/v1/system");
            const { total, used, free, photos_bytes, photos_count } = data.storage;
            const percent = Math.round((used / total) * 100);
            const bar = $("storageBar");
            bar.style.width = `${percent}%`;
            bar.className = "meter-bar" + (percent >= 95 ? " full" : percent >= 85 ? " warn" : "");
            $("storagePercent").textContent = `${percent} % utilisé`;
            const average = photos_count ? photos_bytes / photos_count : 400000;
            $("storageFree").textContent = `${bytes(free)} libres sur ${bytes(total)}`;
            const facts = [
                ["Photos", `${photos_count} · ${bytes(photos_bytes)}`],
                ["Place pour encore", `≈ ${new Intl.NumberFormat("fr").format(Math.floor(Math.max(0, free - 500e6) / average))} photos`],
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

    async function power(action) {
        const text = action === "reboot"
            ? "Redémarrer le cadre ? Il sera injoignable pendant une à deux minutes."
            : "Éteindre le cadre ? L'image reste affichée. Pour le rallumer, débranche et rebranche l'alimentation.";
        if (!confirm(text)) return;
        try {
            await I.call("/api/v1/system/power", I.json("POST", { action }));
            I.toast(action === "reboot" ? "Redémarrage…" : "Extinction…");
        } catch (e) { I.toast(e.message, true); }
    }
    $("rebootBtn").addEventListener("click", () => power("reboot"));
    $("poweroffBtn").addEventListener("click", () => power("poweroff"));

    // ---- access: home address, Tailscale, frame screens ------------------------------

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
            renderAccess(await I.call("/api/v1/access", {}, 30000));
        } catch (e) {
            $("accessFacts").replaceChildren(el("li", {}, el("span", { textContent: "Informations réseau indisponibles" })));
        }
    }

    async function connectTailscale() {
        const button = $("connectBtn");
        button.disabled = true;
        button.textContent = "Connexion…";
        try {
            const { response, data } = await I.api("/api/v1/access/connect", { method: "POST" }, 45000);
            if (data.remote) renderAccess(data);
            if (!response.ok || !data.success) throw new Error(data.error);
            const url = data.remote.auth_url || data.remote.enable_url;
            if (url) window.open(url, "_blank", "noopener");
            else if (data.remote.state === "running") I.toast("Le cadre est connecté à Tailscale ✓");
        } catch (e) {
            I.toast(e.message || "Connexion impossible.", true);
        } finally {
            button.disabled = false;
            button.textContent = "Connecter Tailscale";
        }
    }

    $("connectBtn").addEventListener("click", connectTailscale);
    $("welcomeBtn").addEventListener("click", () => I.startDisplay("/api/v1/screen/welcome", { method: "POST" }));
    $("testBtn").addEventListener("click", () => I.startDisplay("/api/v1/screen/test", { method: "POST" }));
})();
