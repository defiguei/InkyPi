// playlists.js: playlists made of photos, folders and widgets, with frequency, period and duration.
(() => {
    "use strict";
    const I = window.Inky;
    const { $, el } = I;

    const DAY_LETTERS = ["L", "M", "M", "J", "V", "S", "D"];
    const DAY_NAMES = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."];
    const STATUS = {
        active: ["En cours", "ok"], forced: ["Lancée à la main", "ok"], scheduled: ["Programmée", ""],
        paused: ["En pause", "warn"], over: ["Terminée", ""], idle: ["Inactive", ""],
        overridden: ["Remplacée", "warn"],
    };
    const ORDER_TEXT = { shuffle: "aléatoire", oldest: "de la plus ancienne à la plus récente", newest: "de la plus récente à la plus ancienne" };

    const data = { playlists: [], frequencies: [5, 15, 30, 60, 120, 180, 360, 720, 1440], widgets: null, folders: [], editing: null, extraPhotos: [] };
    const tab = { stale: true, show, edit, onJobDone() { if (I.state.tab === "playlists") load(); } };
    I.tabs.playlists = tab;

    I.libraryListeners.push((lib) => { data.folders = lib.folders || []; });

    function show() { load(); }

    async function load() {
        try {
            const result = await I.call("/api/v1/playlists");
            data.playlists = result.playlists;
            data.frequencies = result.frequencies;
            tab.stale = false;
            render();
        } catch (e) {
            if (!data.playlists.length) $("playlistList").replaceChildren(el("section", { className: "card" },
                el("p", { className: "empty", textContent: "Impossible de charger les playlists." })));
        }
    }

    // "toutes les 15 min", "toutes les heures", "toutes les 3 h", "une fois par jour"
    function frequencyText(minutes) {
        if (minutes < 60) return `toutes les ${minutes} min`;
        if (minutes === 60) return "toutes les heures";
        if (minutes === 1440) return "une fois par jour";
        return `toutes les ${minutes / 60} h`;
    }

    function daysText(days) {
        if (!days || days.length === 7) return "tous les jours";
        const key = days.join(",");
        if (key === "0,1,2,3,4") return "en semaine";
        if (key === "5,6") return "le week-end";
        return days.map((d) => DAY_NAMES[d]).join(" ");
    }

    const dateFmt = new Intl.DateTimeFormat("fr", { day: "numeric", month: "short", year: "numeric" });
    const fmtDate = (iso) => dateFmt.format(new Date(`${iso}T12:00:00`));

    function scheduleText(p) {
        const parts = [frequencyText(p.frequency), daysText(p.days)];
        if (p.start) parts.push(`${p.start}–${p.end}`);
        if (p.date_from && p.date_to) parts.push(`du ${fmtDate(p.date_from)} au ${fmtDate(p.date_to)}`);
        else if (p.date_from) parts.push(`à partir du ${fmtDate(p.date_from)}`);
        else if (p.date_to) parts.push(`jusqu'au ${fmtDate(p.date_to)}`);
        return parts.join(" · ");
    }

    function contentText(p) {
        const parts = [];
        if (p.photo_count) parts.push(I.plural(p.photo_count, "photo", "photos"));
        if (p.folder_names.length) parts.push(`dossier${p.folder_names.length > 1 ? "s" : ""} ${p.folder_names.map((n) => `« ${n} »`).join(", ")}`);
        if (p.widget_names.length) parts.push(p.widget_names.join(", "));
        return parts.join(" · ") || "vide";
    }

    function render() {
        const cards = data.playlists.map((p) => {
            const [label, cls] = STATUS[p.status] || ["", ""];
            const pill = el("span", { className: `pill ${cls}`, textContent: p.status === "scheduled" && p.next_start ? `Dès ${I.when(p.next_start)}` : label });
            const covers = el("div", { className: "covers" }, p.covers.map((url) => el("img", { src: url, alt: "", loading: "lazy" })));
            const play = el("button", { type: "button", className: "btn small primary", textContent: p.status === "active" || p.status === "forced" ? "Image suivante" : "Lancer", onclick: () => playPlaylist(p) });
            play.dataset.display = "";
            return el("section", { className: "card playlist-card" + (p.status === "active" || p.status === "forced" ? " current" : "") }, [
                el("div", { className: "card-head" }, [el("h2", { textContent: p.name }), pill]),
                p.covers.length ? covers : null,
                el("p", { className: "meta", textContent: contentText(p) }),
                el("p", { className: "meta", textContent: `${scheduleText(p)} · ordre ${ORDER_TEXT[p.order]}` }),
                el("div", { className: "actions" }, [
                    el("button", { type: "button", className: "btn small secondary", textContent: "Modifier", onclick: () => edit(p) }),
                    play,
                ]),
            ]);
        });
        if (!cards.length) {
            cards.push(el("section", { className: "card" }, [
                el("p", { className: "empty", textContent: "Aucune playlist. Crée-en une ici, ou depuis l'onglet Photos : sélectionne des photos (ou ouvre un dossier) puis « Playlist »." }),
            ]));
        }
        $("playlistList").replaceChildren(...cards);
        I.updateButtons();
    }

    function playPlaylist(p) {
        if (p.status === "active" || p.status === "forced") {
            I.startDisplay("/api/v1/frame/next", { method: "POST" });
            return;
        }
        I.askDisplay(`Lancer « ${p.name} »`,
            "La playlist tourne tout de suite, même en dehors de ses horaires, pendant :",
            (pin) => I.startDisplay(`/api/v1/playlists/${p.id}/play`, I.json("POST", { pin })),
            { defaultPin: "1h", allowNone: false });
    }

    // ---- editor -------------------------------------------------------------------

    async function ensureWidgets() {
        if (data.widgets) return;
        try { data.widgets = (await I.call("/api/v1/widgets")).widgets; } catch (e) { data.widgets = []; }
    }

    async function edit(playlist, content = null) {
        await ensureWidgets();
        if (!data.folders.length) await I.loadFolders();
        const p = playlist || { name: "", photos: [], folders: [], widgets: [], frequency: 60, order: "shuffle",
            days: [0, 1, 2, 3, 4, 5, 6], start: null, end: null, date_from: null, date_to: null, enabled: true };
        data.editing = playlist ? p.id : null;
        data.extraPhotos = [...(p.photos || []), ...((content && content.photos) || [])].filter((v, i, a) => a.indexOf(v) === i);
        const folders = new Set([...(p.folders || []), ...((content && content.folders) || [])]);

        $("plTitle").textContent = playlist ? "Modifier la playlist" : "Nouvelle playlist";
        $("plName").value = p.name;
        renderPhotoCount();
        $("plFolders").replaceChildren(...data.folders.map((f) => checkItem("plFolder", f.id, `📁 ${f.name} · ${f.count}`, folders.has(f.id))));
        $("plWidgets").replaceChildren(...data.widgets.map((w) => checkItem("plWidget", w.id, w.name, (p.widgets || []).includes(w.id),
            w.missing && w.missing.length ? "à configurer dans Widgets" : "")));
        $("plFrequency").replaceChildren(...data.frequencies.map((m) => el("option", { value: m, textContent: frequencyText(m) })));
        $("plFrequency").value = p.frequency;
        I.setRadio("plOrder", p.order);
        $("plDays").replaceChildren(...DAY_LETTERS.map((letter, i) => {
            const input = el("input", { type: "checkbox", value: i, checked: p.days.includes(i) });
            return el("label", { className: "day", title: DAY_NAMES[i] }, [input, el("span", { textContent: letter })]);
        }));
        $("plAllDay").checked = !p.start;
        $("plStart").value = p.start || "07:00";
        $("plEnd").value = p.end || "22:00";
        $("plAlways").checked = !p.date_from && !p.date_to;
        $("plFrom").value = p.date_from || new Date().toISOString().slice(0, 10);
        $("plTo").value = p.date_to || "";
        $("plEnabled").checked = p.enabled !== false;
        $("plDelete").hidden = !playlist;
        syncToggles();
        I.goTo("playlists");
        I.openSheet($("playlistSheet"));
    }

    function checkItem(name, value, label, checked, note = "") {
        return el("li", {}, el("label", { className: "choice" }, [
            el("input", { type: "checkbox", name, value, checked }),
            el("span", { textContent: label }),
            note ? el("small", { className: "meta", textContent: ` ${note}` }) : null,
        ]));
    }

    function renderPhotoCount() {
        const n = data.extraPhotos.length;
        const text = $("plPhotos");
        text.replaceChildren(n ? `${I.plural(n, "photo choisie", "photos choisies")}. ` : "Coche des dossiers et des widgets. Pour ajouter des photos une par une : onglet Photos → Sélectionner → Playlist. ");
        if (n) text.append(el("button", { type: "button", className: "link-btn", textContent: "Retirer", onclick: () => { data.extraPhotos = []; renderPhotoCount(); } }));
    }

    function syncToggles() {
        $("plHours").hidden = $("plAllDay").checked;
        $("plDates").hidden = $("plAlways").checked;
    }
    $("plAllDay").addEventListener("change", syncToggles);
    $("plAlways").addEventListener("change", syncToggles);

    function formData() {
        const checked = (name) => [...document.querySelectorAll(`input[name="${name}"]:checked`)].map((i) => i.value);
        const always = $("plAlways").checked, allDay = $("plAllDay").checked;
        return {
            name: $("plName").value,
            photos: data.extraPhotos,
            folders: checked("plFolder"),
            widgets: checked("plWidget"),
            frequency: Number($("plFrequency").value),
            order: I.selectedValue("plOrder"),
            days: [...$("plDays").querySelectorAll("input:checked")].map((i) => Number(i.value)),
            start: allDay ? null : $("plStart").value,
            end: allDay ? null : $("plEnd").value,
            date_from: always ? null : $("plFrom").value || null,
            date_to: always ? null : $("plTo").value || null,
            enabled: $("plEnabled").checked,
        };
    }

    $("plSave").addEventListener("click", async () => {
        const body = formData();
        const url = data.editing ? `/api/v1/playlists/${data.editing}` : "/api/v1/playlists";
        try {
            const result = await I.call(url, I.json(data.editing ? "PUT" : "POST", body));
            data.playlists = result.playlists;
            I.closeSheet($("playlistSheet"));
            render();
            I.toast(data.editing ? "Playlist enregistrée." : `Playlist « ${result.playlist.name} » créée.`);
            I.loadStatus();
        } catch (e) {
            I.toast(e.message, true);
        }
    });

    $("plDelete").addEventListener("click", async () => {
        if (!data.editing || !confirm("Supprimer cette playlist ? Les photos restent dans la photothèque.")) return;
        try {
            const result = await I.call(`/api/v1/playlists/${data.editing}`, { method: "DELETE" });
            data.playlists = result.playlists;
            I.closeSheet($("playlistSheet"));
            render();
            I.loadStatus();
        } catch (e) {
            I.toast(e.message, true);
        }
    });

    $("newPlaylistBtn").addEventListener("click", () => edit(null));
    $("playlistForm").addEventListener("submit", (event) => {
        if (event.submitter && event.submitter.value !== "cancel") event.preventDefault();   // Enter in the name field
    });
    I.playlists = { invalidateWidgets() { data.widgets = null; } };
})();
