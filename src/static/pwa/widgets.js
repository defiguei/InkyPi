// widgets.js: clock, weather, calendar, today, memories — sources, settings, preview, display.
(() => {
    "use strict";
    const I = window.Inky;
    const { $, el } = I;

    const COLOR_NAMES = { red: "Rouge", blue: "Bleu", green: "Vert", yellow: "Jaune", black: "Noir" };
    const NEEDS_TEXT = {
        location: "Choisis un lieu ci-dessus.",
        calendars: "Ajoute un calendrier ci-dessus.",
        photos: "Importe des photos (avec leur date de prise).",
    };
    const data = { widgets: [], location: null, calendars: [], colors: [], loaded: false };
    const tab = { show, onJobDone() {} };
    I.tabs.widgets = tab;

    function show() { load(); }

    async function load() {
        try {
            apply(await I.call("/api/v1/widgets"));
        } catch (e) {
            if (!data.loaded) $("widgetList").replaceChildren(el("p", { className: "empty", textContent: "Impossible de charger les widgets." }));
        }
    }

    function apply(result) {
        Object.assign(data, { widgets: result.widgets, location: result.location, calendars: result.calendars, colors: result.colors, loaded: true });
        if (I.playlists) I.playlists.invalidateWidgets();
        renderSources();
        renderWidgets();
    }

    // ---- sources ------------------------------------------------------------------

    function renderSources() {
        const loc = data.location;
        $("locationText").textContent = loc ? [loc.name, loc.country].filter(Boolean).join(", ") : "Aucun";
        $("calendarsText").textContent = data.calendars.length ? "" : "Aucun";
        $("calendarList").replaceChildren(...data.calendars.map((cal, index) => el("li", { className: "row" }, [
            el("span", { className: `dot ${cal.color}` }),
            el("span", { className: "row-main" }, [el("strong", { textContent: cal.name }), el("small", { className: "meta mono", textContent: cal.url })]),
            el("button", { type: "button", className: "btn small danger", textContent: "Retirer", onclick: () => removeCalendar(index) }),
        ])));
        if (!$("calColor").options.length) {
            $("calColor").replaceChildren(...data.colors.map((c) => el("option", { value: c, textContent: COLOR_NAMES[c] || c })));
            $("calColor").value = "blue";
        }
    }

    let placeTimer, placeSeq = 0;
    $("placeInput").addEventListener("input", () => {
        clearTimeout(placeTimer);
        placeTimer = setTimeout(searchPlaces, 250);
    });
    async function searchPlaces() {
        const q = $("placeInput").value.trim();
        const seq = ++placeSeq;
        if (q.length < 2) { $("placeResults").replaceChildren(); return; }
        try {
            const result = await I.call(`/api/v1/places?q=${encodeURIComponent(q)}`);
            if (seq !== placeSeq) return;
            $("placeResults").replaceChildren(...result.places.map((p) => el("li", {}, el("button", {
                type: "button", className: "choice-btn",
                textContent: `${p.name}, ${p.country}`,
                onclick: () => saveLocation(p),
            }))));
            if (!result.places.length) $("placeResults").replaceChildren(el("li", { className: "meta", textContent: "Aucune ville trouvée." }));
        } catch (e) { /* ignore */ }
    }
    async function saveLocation(place) {
        try {
            apply(await I.call("/api/v1/widgets/sources", I.json("PUT", { location: { name: place.name, country: place.country, lat: place.lat, lon: place.lon } })));
            $("placeInput").value = "";
            $("placeResults").replaceChildren();
            I.toast(`Lieu : ${place.name}.`);
        } catch (e) { I.toast(e.message, true); }
    }

    async function saveCalendars(calendars, button) {
        if (button) { button.disabled = true; button.textContent = "Vérification…"; }
        try {
            apply(await I.call("/api/v1/widgets/sources", I.json("PUT", { calendars }), 45000));
            return true;
        } catch (e) {
            I.toast(e.message, true);
            return false;
        } finally {
            if (button) { button.disabled = false; button.textContent = "Ajouter"; }
        }
    }
    function removeCalendar(index) {
        if (!confirm(`Retirer le calendrier « ${data.calendars[index].name} » ?`)) return;
        saveCalendars(data.calendars.filter((_, i) => i !== index));
    }
    $("calAdd").addEventListener("click", async () => {
        const url = $("calUrl").value.trim();
        if (!url) { I.toast("Colle le lien iCal du calendrier.", true); return; }
        const calendar = { name: $("calName").value.trim() || "Calendrier", color: $("calColor").value, url };
        if (await saveCalendars([...data.calendars, calendar], $("calAdd"))) {
            $("calUrl").value = "";
            $("calName").value = "";
            $("addCalendar").open = false;
            I.toast("Calendrier ajouté.");
        }
    });

    // ---- widget cards -----------------------------------------------------------------

    function renderWidgets() {
        $("widgetList").replaceChildren(...data.widgets.map(widgetCard));
        I.updateButtons();
    }

    function widgetCard(w) {
        const img = el("img", { alt: `Aperçu : ${w.name}`, hidden: !w.preview_url });
        if (w.preview_url) img.src = w.preview_url;
        const empty = el("p", { className: "frame-empty", textContent: w.missing.length ? "À configurer" : "Pas encore d'aperçu", hidden: !!w.preview_url });
        const badge = el("span", { className: "sim-badge", textContent: "Dessin…", hidden: true });
        const frame = el("div", { className: "frame widget-preview" }, [img, empty, badge]);

        const fields = w.fields.map((f) => {
            const select = el("select", {}, f.options.map(([value, label]) => el("option", { value: String(value), textContent: label })));
            select.value = String(w.settings[f.key]);
            select.addEventListener("change", async () => {
                const option = f.options.find(([value]) => String(value) === select.value);
                try {
                    const result = await I.call(`/api/v1/widgets/${w.id}`, I.json("PUT", { [f.key]: option[0] }));
                    Object.assign(w.settings, result.widgets.find((x) => x.id === w.id).settings);
                    if (f.key !== "refresh") preview(w, img, empty, badge);
                } catch (e) { I.toast(e.message, true); }
            });
            return el("label", { className: "field inline" }, [el("span", { textContent: f.label }), select]);
        });

        const previewBtn = el("button", { type: "button", className: "btn small secondary", textContent: "Actualiser l'aperçu", onclick: () => preview(w, img, empty, badge) });
        const showBtn = el("button", {
            type: "button", className: "btn small primary", textContent: "Afficher…",
            onclick: () => I.askDisplay(`Afficher « ${w.name} »`, "Un widget gardé à l'écran se redessine tout seul (réglage « Mise à jour »).",
                (pin) => I.startDisplay(`/api/v1/widgets/${w.id}/display`, I.json("POST", { pin }), { pendingUrl: w.preview_url, pendingFit: "contain" })),
        });
        showBtn.dataset.display = "";
        const missing = w.id === "today" && w.missing.length
            ? ["Choisis un lieu ou ajoute un calendrier ci-dessus."]
            : w.missing.map((m) => NEEDS_TEXT[m]).filter(Boolean);

        const card = el("section", { className: "card widget-card" }, [
            el("div", { className: "card-head" }, [el("h2", { textContent: w.name })]),
            el("p", { className: "meta", textContent: w.description }),
            missing.length ? el("p", { className: "hint warn", textContent: missing.join(" ") }) : null,
            frame,
            el("details", {}, [el("summary", { textContent: "Réglages" }), el("div", { className: "stack small" }, fields)]),
            el("div", { className: "actions" }, [previewBtn, showBtn]),
        ]);
        if (!w.preview_url && !w.missing.length) preview(w, img, empty, badge, true);
        return card;
    }

    async function preview(w, img, empty, badge, quiet = false) {
        badge.hidden = false;
        try {
            const result = await I.call(`/api/v1/widgets/${w.id}/preview`, { method: "POST" }, 60000);
            w.preview_url = result.preview_url;
            img.src = result.preview_url;
            img.hidden = false;
            empty.hidden = true;
        } catch (e) {
            if (!quiet) I.toast(e.message, true);
            if (img.hidden) { empty.hidden = false; empty.textContent = e.message; }
        } finally {
            badge.hidden = true;
        }
    }
})();
