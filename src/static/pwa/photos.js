// photos.js: photo library (folders, sorting, multi-selection) and the robust multi-photo import.
(() => {
    "use strict";
    const I = window.Inky;
    const { $, el } = I;

    // ---- EXIF (date and GPS) read on the phone, before the photo is downscaled -------
    // The downscaled JPEG sent to the frame has no EXIF, so the metadata travel as form fields.

    window.InkyExif = {
        async read(file) {
            try {
                if (!/jpe?g$/i.test(file.type || "") && !/\.jpe?g$/i.test(file.name || "")) return {};
                const buffer = await file.slice(0, 256 * 1024).arrayBuffer();
                return parseJpeg(new DataView(buffer));
            } catch (e) {
                return {};
            }
        },
    };

    function parseJpeg(view) {
        if (view.byteLength < 4 || view.getUint16(0) !== 0xFFD8) return {};
        let offset = 2;
        while (offset + 4 <= view.byteLength) {
            if (view.getUint8(offset) !== 0xFF) return {};
            const marker = view.getUint8(offset + 1);
            const length = view.getUint16(offset + 2);
            if (marker === 0xDA) return {};                       // image data: no more metadata
            if (marker === 0xE1 && offset + 10 <= view.byteLength &&
                view.getUint32(offset + 4) === 0x45786966) {      // "Exif"
                return parseTiff(view, offset + 10);
            }
            offset += 2 + length;
        }
        return {};
    }

    function parseTiff(view, tiff) {
        const little = view.getUint16(tiff) === 0x4949;
        const u16 = (o) => view.getUint16(o, little);
        const u32 = (o) => view.getUint32(o, little);
        const result = {};

        function entries(ifd) {
            const map = {};
            if (ifd <= 0 || tiff + ifd + 2 > view.byteLength) return map;
            const count = u16(tiff + ifd);
            for (let i = 0; i < count; i++) {
                const entry = tiff + ifd + 2 + i * 12;
                if (entry + 12 > view.byteLength) break;
                map[u16(entry)] = { type: u16(entry + 2), count: u32(entry + 4), at: entry + 8 };
            }
            return map;
        }
        function ascii(e) {
            if (!e) return null;
            const start = e.count > 4 ? tiff + u32(e.at) : e.at;
            let s = "";
            for (let i = 0; i < e.count - 1 && start + i < view.byteLength; i++) s += String.fromCharCode(view.getUint8(start + i));
            return s;
        }
        function rationals(e) {
            if (!e || e.type !== 5) return null;
            const start = tiff + u32(e.at);
            const values = [];
            for (let i = 0; i < e.count; i++) {
                if (start + i * 8 + 8 > view.byteLength) return null;
                const den = u32(start + i * 8 + 4);
                values.push(den ? u32(start + i * 8) / den : 0);
            }
            return values;
        }

        const ifd0 = entries(u32(tiff + 4));
        const exif = ifd0[0x8769] ? entries(u32(ifd0[0x8769].at)) : {};
        const date = ascii(exif[0x9003]) || ascii(exif[0x9004]) || ascii(ifd0[0x0132]);
        const m = date && date.match(/^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})/);
        if (m && m[1] !== "0000") result.taken = `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}`;

        if (ifd0[0x8825]) {
            const gps = entries(u32(ifd0[0x8825].at));
            const lat = rationals(gps[2]), lon = rationals(gps[4]);
            if (lat && lon && lat.length === 3 && lon.length === 3) {
                let la = lat[0] + lat[1] / 60 + lat[2] / 3600;
                let lo = lon[0] + lon[1] / 60 + lon[2] / 3600;
                if ((ascii(gps[1]) || "N").toUpperCase() === "S") la = -la;
                if ((ascii(gps[3]) || "E").toUpperCase() === "W") lo = -lo;
                if ((la || lo) && Math.abs(la) <= 90 && Math.abs(lo) <= 180) {
                    result.lat = la.toFixed(6);
                    result.lon = lo.toFixed(6);
                }
            }
        }
        return result;
    }

    // ---- library state --------------------------------------------------------

    const lib = {
        photos: [], folders: [], byId: new Map(), loaded: false,
        folder: "all",            // "all", "none" or a folder id
        sort: localStorage.getItem("inky.sort") || "taken",
        desc: localStorage.getItem("inky.desc") !== "0",
        query: "",
        selecting: false, selected: new Set(),
        sheetPhoto: null,
    };
    const tab = { stale: true, show, onJobDone() {} };
    I.tabs.photos = tab;

    I.libraryListeners.push((data) => {
        lib.photos = data.photos || [];
        lib.folders = data.folders || [];
        lib.byId = new Map(lib.photos.map((p) => [p.id, p]));
        lib.loaded = true;
        if (lib.folder !== "all" && lib.folder !== "none" && !lib.folders.some((f) => f.id === lib.folder)) lib.folder = "all";
        for (const id of [...lib.selected]) if (!lib.byId.has(id)) lib.selected.delete(id);
        render();
    });

    async function load() {
        try {
            I.setLibrary(await I.call("/api/v1/library"));
            tab.stale = false;
        } catch (e) {
            if (!lib.loaded) { $("photosEmpty").hidden = false; $("photosEmpty").textContent = "Impossible de charger les photos."; }
        }
    }

    function show() {
        if (tab.stale || !lib.loaded) load(); else render();
    }

    // ---- filtering, sorting, grouping ------------------------------------------

    const monthFmt = new Intl.DateTimeFormat("fr", { month: "long", year: "numeric" });
    const dayFmt = new Intl.DateTimeFormat("fr", { day: "numeric", month: "long", year: "numeric" });
    const fullFmt = new Intl.DateTimeFormat("fr", { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
    const collator = new Intl.Collator("fr", { numeric: true, sensitivity: "base" });
    const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
    const fold = (s) => (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

    function visiblePhotos() {
        const q = fold(lib.query.trim());
        return lib.photos.filter((p) => {
            if (lib.folder === "none" && p.folder) return false;
            if (lib.folder !== "all" && lib.folder !== "none" && p.folder !== lib.folder) return false;
            if (q && !fold(`${p.name || ""} ${p.place || ""}`).includes(q)) return false;
            return true;
        });
    }

    function dateKey(p) { return p.taken || (p.imported || "").slice(0, 19); }

    function groups(photos) {
        const dir = lib.desc ? -1 : 1;
        const byDate = (a, b) => dir * dateKey(a).localeCompare(dateKey(b));
        const buckets = new Map();
        const add = (key, label, photo, order) => {
            if (!buckets.has(key)) buckets.set(key, { key, label, order, photos: [] });
            buckets.get(key).photos.push(photo);
        };
        for (const p of photos) {
            if (lib.sort === "taken") {
                if (p.taken) add(p.taken.slice(0, 7), cap(monthFmt.format(new Date(p.taken))), p, p.taken.slice(0, 7));
                else add("?", "Date de prise inconnue", p, lib.desc ? "0" : "9999");
            } else if (lib.sort === "imported") {
                const d = new Date(p.imported);
                const day = new Date(d); day.setHours(0, 0, 0, 0);
                const today = new Date(); today.setHours(0, 0, 0, 0);
                const diff = Math.round((today - day) / 86400000);
                const label = diff === 0 ? "Aujourd'hui" : diff === 1 ? "Hier" : cap(dayFmt.format(d));
                add(day.toISOString().slice(0, 10), `Importées ${diff <= 1 ? label.toLowerCase() : `le ${label.toLowerCase()}`}`, p, day.toISOString());
            } else if (lib.sort === "place") {
                if (p.place) add(p.place, p.place, p, p.place);
                else add("?", "Lieu inconnu", p, null);
            } else {
                const name = (p.name || "").trim();
                const letter = name ? fold(name.charAt(0)).toUpperCase() : "#";
                add(/[A-Z]/.test(letter) ? letter : "#", /[A-Z]/.test(letter) ? letter : "Autres", p, /[A-Z]/.test(letter) ? letter : "~");
            }
        }
        const list = [...buckets.values()];
        if (lib.sort === "place") {
            list.sort((a, b) => (a.order === null) - (b.order === null) || (lib.desc ? -1 : 1) * collator.compare(a.order || "", b.order || ""));
            list.forEach((g) => g.photos.sort((a, b) => -dateKey(a).localeCompare(dateKey(b))));
        } else if (lib.sort === "name") {
            list.sort((a, b) => (lib.desc ? -1 : 1) * collator.compare(a.order, b.order));
            list.forEach((g) => g.photos.sort((a, b) => (lib.desc ? -1 : 1) * collator.compare(a.name || "", b.name || "")));
        } else {
            list.sort((a, b) => dir * String(a.order).localeCompare(String(b.order)));
            list.forEach((g) => g.photos.sort(byDate));
        }
        return list;
    }

    // ---- rendering ----------------------------------------------------------------

    function folderName(id) {
        const f = lib.folders.find((x) => x.id === id);
        return f ? f.name : null;
    }

    function renderChips() {
        const unfiled = lib.photos.filter((p) => !p.folder).length;
        const chips = [chip("all", `Toutes · ${lib.photos.length}`)];
        if (lib.folders.length) chips.push(chip("none", `Sans dossier · ${unfiled}`));
        for (const f of lib.folders) chips.push(chip(f.id, `${f.name} · ${f.count}`, true));
        chips.push(el("button", { type: "button", className: "chip add", textContent: "+ Dossier", onclick: newFolder }));
        $("folderChips").replaceChildren(...chips);
    }

    function chip(id, label, isFolder = false) {
        const button = el("button", {
            type: "button", className: "chip" + (isFolder ? " folder" : ""), textContent: label,
            onclick: () => { lib.folder = id; render(); window.scrollTo(0, 0); },
        });
        button.setAttribute("role", "tab");
        button.setAttribute("aria-selected", String(lib.folder === id));
        return button;
    }

    function render() {
        renderChips();
        const folder = lib.folders.find((f) => f.id === lib.folder);
        $("folderHead").hidden = !folder;
        if (folder) $("folderTitle").textContent = folder.name;

        const photos = visiblePhotos();
        const fragment = document.createDocumentFragment();
        for (const group of groups(photos)) {
            const head = el("div", { className: "group-head" }, [
                el("h3", { textContent: group.label }),
                el("span", { className: "meta", textContent: String(group.photos.length) }),
            ]);
            if (lib.selecting) {
                const all = group.photos.every((p) => lib.selected.has(p.id));
                head.append(el("button", {
                    type: "button", className: "link-btn", textContent: all ? "Tout désélectionner" : "Tout sélectionner",
                    onclick: () => { group.photos.forEach((p) => all ? lib.selected.delete(p.id) : lib.selected.add(p.id)); render(); },
                }));
            }
            const grid = el("div", { className: "photo-grid" });
            for (const p of group.photos) {
                const button = el("button", { type: "button", className: "thumb" + (lib.selected.has(p.id) ? " selected" : "") },
                    el("img", { src: p.thumb_url, alt: p.name || "Photo", loading: "lazy", decoding: "async" }));
                button.dataset.id = p.id;
                button.setAttribute("aria-pressed", String(lib.selected.has(p.id)));
                grid.append(button);
            }
            fragment.append(el("section", { className: "photo-group" }, [head, grid]));
        }
        $("photoGroups").replaceChildren(fragment);
        $("photoGroups").classList.toggle("selecting", lib.selecting);

        const empty = $("photosEmpty");
        empty.hidden = photos.length > 0;
        empty.textContent = lib.photos.length === 0
            ? "Aucune photo pour l'instant. Touche « Importer des photos » pour en ajouter plusieurs d'un coup."
            : lib.query ? "Aucune photo ne correspond à la recherche." : "Ce dossier est vide. Sélectionne des photos dans « Toutes » puis « Déplacer ».";
        $("photosCount").textContent = photos.length ? I.plural(photos.length, "photo", "photos") : "";
        $("photoSort").value = lib.sort;
        $("sortDir").classList.toggle("asc", !lib.desc);
        renderSelectionBar();
    }

    function renderSelectionBar() {
        const n = lib.selected.size;
        $("selectBtn").textContent = lib.selecting ? "Terminer" : "Sélectionner";
        const bar = $("selectionBar");
        bar.hidden = !lib.selecting || I.state.tab !== "photos";
        document.body.classList.toggle("has-selection", !bar.hidden);
        $("selectionCount").textContent = n ? `${I.plural(n, "sélectionnée", "sélectionnées")}` : "Touche les photos";
        for (const id of ["selMove", "selPlaylist", "selDelete"]) $(id).disabled = n === 0;
        $("selShow").hidden = n !== 1;
    }

    function setSelecting(on) {
        lib.selecting = on;
        if (!on) lib.selected.clear();
        render();
    }

    // ---- interactions on the grid (tap, long press) --------------------------------

    let pressTimer = null, pressStart = null, longPressed = false;
    const groupsEl = $("photoGroups");
    groupsEl.addEventListener("pointerdown", (event) => {
        const button = event.target.closest(".thumb");
        if (!button) return;
        longPressed = false;
        pressStart = [event.clientX, event.clientY];
        clearTimeout(pressTimer);
        pressTimer = setTimeout(() => {
            longPressed = true;
            if (navigator.vibrate) navigator.vibrate(15);
            lib.selecting = true;
            lib.selected.add(button.dataset.id);
            render();
        }, 450);
    });
    groupsEl.addEventListener("pointermove", (event) => {
        if (pressStart && Math.hypot(event.clientX - pressStart[0], event.clientY - pressStart[1]) > 10) clearTimeout(pressTimer);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach((type) => groupsEl.addEventListener(type, () => clearTimeout(pressTimer)));
    groupsEl.addEventListener("contextmenu", (event) => { if (event.target.closest(".thumb")) event.preventDefault(); });
    groupsEl.addEventListener("click", (event) => {
        const button = event.target.closest(".thumb");
        if (!button) return;
        if (longPressed) { longPressed = false; return; }
        const id = button.dataset.id;
        if (lib.selecting) {
            if (lib.selected.has(id)) lib.selected.delete(id); else lib.selected.add(id);
            button.classList.toggle("selected", lib.selected.has(id));
            button.setAttribute("aria-pressed", String(lib.selected.has(id)));
            renderSelectionBar();
        } else {
            openPhoto(lib.byId.get(id));
        }
    });

    $("selectBtn").addEventListener("click", () => setSelecting(!lib.selecting));
    $("selDone").addEventListener("click", () => setSelecting(false));
    $("photoSort").addEventListener("change", (e) => { lib.sort = e.target.value; localStorage.setItem("inky.sort", lib.sort); render(); });
    $("sortDir").addEventListener("click", () => { lib.desc = !lib.desc; localStorage.setItem("inky.desc", lib.desc ? "1" : "0"); render(); });
    let searchTimer;
    $("photoSearch").addEventListener("input", (e) => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => { lib.query = e.target.value; render(); }, 200);
    });

    // ---- photo sheet --------------------------------------------------------------

    function openPhoto(photo) {
        if (!photo) return;
        lib.sheetPhoto = photo;
        $("sheetTitle").textContent = photo.name || "Photo";
        $("sheetImg").src = photo.image_url;
        $("sheetBg").src = photo.thumb_url;
        I.setRadio("sheetFit", photo.fit);
        I.setRadio("sheetBack", photo.background);
        I.setRadio("sheetPin", "none");
        updateSheetPreview();
        const facts = [];
        if (photo.taken) facts.push(["Prise", (photo.taken_approx ? "vers le " : "") + fullFmt.format(new Date(photo.taken))]);
        else facts.push(["Prise", "date inconnue"]);
        if (photo.place) facts.push(["Lieu", photo.place]);
        facts.push(["Dossier", folderName(photo.folder) || "Sans dossier"]);
        facts.push(["Importée", I.timeAgo(photo.imported)]);
        if (photo.width) facts.push(["Taille", `${photo.width} × ${photo.height}`]);
        $("sheetFacts").replaceChildren(...facts.map(([k, v]) => el("li", {}, [el("span", { textContent: k }), el("span", { textContent: v })])));
        I.updateButtons();
        I.openSheet($("photoSheet"));
    }

    function updateSheetPreview() {
        const fit = I.selectedValue("sheetFit"), back = I.selectedValue("sheetBack");
        $("sheetBgGroup").hidden = fit !== "contain";
        $("sheetFrame").style.setProperty("--fit", fit);
        $("sheetFrame").style.setProperty("--pad", back === "black" ? "#000" : "#fff");
        $("sheetBg").hidden = !(fit === "contain" && back === "blur");
    }

    async function saveSheetLook() {
        const photo = lib.sheetPhoto;
        updateSheetPreview();
        const body = { fit: I.selectedValue("sheetFit"), background: I.selectedValue("sheetBack") };
        try {
            const data = await I.call(`/api/v1/library/photos/${photo.id}`, I.json("PATCH", body));
            Object.assign(photo, data.photo);
        } catch (e) {
            I.toast(e.message, true);
        }
    }
    document.querySelectorAll('input[name="sheetFit"], input[name="sheetBack"]').forEach((input) => input.addEventListener("change", saveSheetLook));

    $("sheetShow").addEventListener("click", async () => {
        const photo = lib.sheetPhoto;
        const started = await I.startDisplay(`/api/v1/library/photos/${photo.id}/display`,
            I.json("POST", { pin: I.selectedValue("sheetPin") }), { pendingUrl: photo.thumb_url, pendingFit: photo.fit });
        if (started) I.closeSheet($("photoSheet"));
    });
    $("sheetMove").addEventListener("click", () => { I.closeSheet($("photoSheet")); openMove([lib.sheetPhoto.id]); });
    $("sheetDelete").addEventListener("click", async () => {
        if (await deletePhotos([lib.sheetPhoto.id])) I.closeSheet($("photoSheet"));
    });

    // ---- actions on several photos ---------------------------------------------------

    async function deletePhotos(ids) {
        const text = ids.length === 1 ? "Supprimer cette photo du cadre ?" : `Supprimer ces ${ids.length} photos du cadre ?`;
        if (!confirm(`${text} Elles restent sur ton téléphone.`)) return false;
        try {
            const data = await I.call("/api/v1/library/delete", I.json("POST", { ids }));
            I.toast(`${I.plural(data.deleted, "photo supprimée", "photos supprimées")}.`);
            ids.forEach((id) => lib.selected.delete(id));
            await load();
            return true;
        } catch (e) {
            I.toast(e.message, true);
            return false;
        }
    }

    let moveIds = [];
    function openMove(ids) {
        moveIds = ids;
        $("moveTitle").textContent = ids.length === 1 ? "Déplacer la photo" : `Déplacer ${ids.length} photos`;
        const current = ids.length ? (lib.byId.get(ids[0]) || {}).folder : null;
        const choices = [{ id: "", name: "Sans dossier" }, ...lib.folders];
        $("moveChoices").replaceChildren(...choices.map((f) => el("li", {}, el("label", { className: "choice" }, [
            el("input", { type: "radio", name: "moveTo", value: f.id, checked: (f.id || null) === (current || null) && ids.length === 1 }),
            el("span", { textContent: f.count !== undefined ? `${f.name} · ${f.count}` : f.name }),
        ]))));
        $("moveNew").value = "";
        I.openSheet($("moveSheet"));
    }
    $("moveNew").addEventListener("input", () => {
        if ($("moveNew").value) document.querySelectorAll('input[name="moveTo"]').forEach((i) => { i.checked = false; });
    });
    $("moveConfirm").addEventListener("click", async () => {
        const name = $("moveNew").value.trim();
        const target = I.selectedValue("moveTo");
        if (!name && target === null) { I.toast("Choisis un dossier.", true); return; }
        const body = name ? { ids: moveIds, new_folder: name } : { ids: moveIds, folder: target || null };
        try {
            const data = await I.call("/api/v1/library/move", I.json("POST", body));
            I.closeSheet($("moveSheet"));
            I.toast(`${I.plural(moveIds.length, "photo rangée", "photos rangées")} dans « ${data.folder ? data.folder.name : "Sans dossier"} ».`);
            lib.selecting = false;
            lib.selected.clear();
            await load();
        } catch (e) {
            I.toast(e.message, true);
        }
    });

    $("selMove").addEventListener("click", () => openMove([...lib.selected]));
    $("selDelete").addEventListener("click", () => deletePhotos([...lib.selected]));
    $("selPlaylist").addEventListener("click", () => pickPlaylist({ photos: [...lib.selected] },
        `${I.plural(lib.selected.size, "photo", "photos")}`));
    $("selShow").addEventListener("click", () => {
        const photo = lib.byId.get([...lib.selected][0]);
        if (photo) openPhoto(photo);
    });

    // add photos or a folder to a playlist (new or existing)
    let pickContent = null;
    async function pickPlaylist(content, label) {
        pickContent = content;
        $("pickTitle").textContent = `Ajouter ${label} à une playlist`;
        let playlists = [];
        try { playlists = (await I.call("/api/v1/playlists")).playlists; } catch (e) { /* new one only */ }
        $("pickChoices").replaceChildren(...playlists.map((p) => el("li", {}, el("button", {
            type: "button", className: "choice-btn", textContent: p.name,
            onclick: async () => {
                try {
                    await I.call(`/api/v1/playlists/${p.id}/add`, I.json("POST", pickContent));
                    I.closeSheet($("pickPlaylistSheet"));
                    I.toast(`Ajouté à « ${p.name} ».`);
                    if (I.tabs.playlists) I.tabs.playlists.stale = true;
                    setSelecting(false);
                } catch (e) { I.toast(e.message, true); }
            },
        }))));
        I.openSheet($("pickPlaylistSheet"));
    }
    $("pickNew").addEventListener("click", () => {
        I.closeSheet($("pickPlaylistSheet"));
        I.tabs.playlists.edit(null, pickContent);
        setSelecting(false);
    });

    // ---- folders ------------------------------------------------------------------

    async function newFolder() {
        const name = await I.ask("Nouveau dossier", "Nom du dossier", "", "Créer");
        if (!name) return;
        try {
            const data = await I.call("/api/v1/library/folders", I.json("POST", { name }));
            lib.folder = data.folder.id;
            await load();
            I.toast("Dossier créé. Sélectionne des photos dans « Toutes » puis « Déplacer » pour le remplir.");
        } catch (e) { I.toast(e.message, true); }
    }
    $("folderRename").addEventListener("click", async () => {
        const folder = lib.folders.find((f) => f.id === lib.folder);
        const name = await I.ask("Renommer le dossier", "Nom du dossier", folder.name, "Renommer");
        if (!name) return;
        try {
            await I.call(`/api/v1/library/folders/${folder.id}`, I.json("PATCH", { name }));
            await load();
        } catch (e) { I.toast(e.message, true); }
    });
    $("folderDelete").addEventListener("click", async () => {
        const folder = lib.folders.find((f) => f.id === lib.folder);
        if (!confirm(`Supprimer le dossier « ${folder.name} » ? Ses ${folder.count} photos restent dans la photothèque (Sans dossier).`)) return;
        try {
            await I.call(`/api/v1/library/folders/${folder.id}`, { method: "DELETE" });
            lib.folder = "all";
            await load();
        } catch (e) { I.toast(e.message, true); }
    });
    $("folderPlaylist").addEventListener("click", () => {
        const folder = lib.folders.find((f) => f.id === lib.folder);
        pickPlaylist({ folders: [folder.id] }, `le dossier « ${folder.name} »`);
    });

    // ---- import ---------------------------------------------------------------------
    // Photos are sent one by one (2 at a time), downscaled on the phone, with retries.
    // Each photo carries a key (name|size|date) so a retry never creates a duplicate.

    const CONCURRENCY = 2;
    const RETRIES = 3;
    const imp = { queue: [], running: 0, total: 0, done: 0, duplicates: 0, failed: [], folder: null, stopped: false, wakeLock: null };

    function importBusy() { return imp.running > 0 || imp.queue.length > 0; }

    function startImport(files) {
        if (!files.length) return;
        if (!importBusy()) {
            Object.assign(imp, { total: 0, done: 0, duplicates: 0, failed: [], stopped: false });
            imp.folder = lib.folders.some((f) => f.id === lib.folder) ? lib.folder : null;
        }
        imp.queue.push(...files);
        imp.total += files.length;
        requestWakeLock();
        renderImport();
        pump();
    }

    function pump() {
        while (!imp.stopped && imp.running < CONCURRENCY && imp.queue.length) {
            const file = imp.queue.shift();
            imp.running++;
            uploadOne(file)
                .then((outcome) => {
                    if (outcome.photo) addPhoto(outcome.photo);
                    if (outcome.created) imp.done++;
                    else if (outcome.duplicate) imp.duplicates++;
                })
                .catch((e) => imp.failed.push({ file, error: e.message || "Erreur" }))
                .finally(() => {
                    imp.running--;
                    renderImport();
                    if (importBusy()) pump(); else finishImport();
                });
        }
    }

    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    async function uploadOne(file) {
        const meta = await window.InkyExif.read(file);
        const { blob, decoded } = await I.downscale(file, I.maxSide());
        let lastError = null;
        for (let attempt = 0; attempt < RETRIES; attempt++) {
            if (attempt) await sleep([0, 2000, 6000][attempt]);
            const form = new FormData();
            form.append("image", blob, decoded ? "photo.jpg" : (file.name || "photo"));
            form.append("name", file.name || "");
            form.append("source_key", `${file.name}|${file.size}|${file.lastModified}`);
            form.append("modified", String(file.lastModified || ""));
            if (imp.folder) form.append("folder", imp.folder);
            if (meta.taken) form.append("taken", meta.taken);
            if (meta.lat != null) { form.append("lat", meta.lat); form.append("lon", meta.lon); }
            try {
                const { response, data } = await I.api("/api/v1/library/import", { method: "POST", body: form }, 120000);
                if (response.ok) return { photo: data.photo, created: data.created, duplicate: !data.created };
                lastError = new Error(data.error || `Erreur ${response.status}`);
                if (response.status >= 400 && response.status < 500 && response.status !== 408 && response.status !== 429) throw lastError;
            } catch (e) {
                if (e === lastError) throw e;                   // the frame refused the file: no retry
                lastError = new Error(e.name === "AbortError" ? "Délai dépassé" : "Connexion interrompue");
            }
        }
        throw lastError;
    }

    let renderTimer = null;
    function addPhoto(photo) {
        if (lib.byId.has(photo.id)) return;
        lib.photos.push(photo);
        lib.byId.set(photo.id, photo);
        if (photo.folder) {
            const f = lib.folders.find((x) => x.id === photo.folder);
            if (f) f.count++;
        }
        clearTimeout(renderTimer);
        renderTimer = setTimeout(() => { if (I.state.tab === "photos") render(); }, 700);
    }

    function renderImport() {
        const card = $("importCard");
        const processed = imp.done + imp.duplicates + imp.failed.length;
        card.hidden = imp.total === 0;
        if (card.hidden) return;
        const busy = importBusy();
        $("importTitle").textContent = busy ? `Import ${processed} / ${imp.total}` : "Import terminé";
        $("importBar").style.width = `${imp.total ? Math.round((processed / imp.total) * 100) : 0}%`;
        const parts = [I.plural(imp.done, "photo ajoutée", "photos ajoutées")];
        if (imp.duplicates) parts.push(`${imp.duplicates} déjà présente${imp.duplicates > 1 ? "s" : ""}`);
        if (imp.failed.length) parts.push(`${imp.failed.length} en erreur`);
        if (imp.folder) parts.push(`dans « ${folderName(imp.folder) || "dossier"} »`);
        if (busy) parts.push("garde l'app ouverte");
        $("importText").textContent = parts.join(" · ");
        $("importErrors").replaceChildren(...imp.failed.slice(0, 20).map((f) => el("li", {}, [
            el("span", { textContent: f.file.name || "Photo" }), el("span", { className: "meta", textContent: f.error }),
        ])));
        $("importRetry").hidden = busy || !imp.failed.length;
        $("importStop").textContent = busy ? "Arrêter" : "Fermer";
    }

    function finishImport() {
        releaseWakeLock();
        renderImport();
        const msg = [`${I.plural(imp.done, "photo importée", "photos importées")}`];
        if (imp.duplicates) msg.push(`${imp.duplicates} déjà là`);
        if (imp.failed.length) msg.push(`${imp.failed.length} en erreur`);
        I.toast(msg.join(", ") + ".", imp.failed.length > 0);
        load();
    }

    async function requestWakeLock() {
        try {
            if ("wakeLock" in navigator && !imp.wakeLock) {
                imp.wakeLock = await navigator.wakeLock.request("screen");
                imp.wakeLock.addEventListener("release", () => { imp.wakeLock = null; });
            }
        } catch (e) { /* not supported or refused */ }
    }
    function releaseWakeLock() {
        if (imp.wakeLock) { imp.wakeLock.release().catch(() => {}); imp.wakeLock = null; }
    }
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && importBusy()) requestWakeLock();   // the lock is dropped in the background
    });
    window.addEventListener("beforeunload", (event) => {
        if (importBusy()) { event.preventDefault(); event.returnValue = ""; }
    });

    $("importInput").addEventListener("change", (e) => {
        const files = [...(e.target.files || [])];
        e.target.value = "";
        startImport(files);
    });
    $("importStop").addEventListener("click", () => {
        if (importBusy()) {
            imp.stopped = true;
            imp.total -= imp.queue.length;
            imp.queue = [];
            renderImport();
        } else {
            imp.total = 0;
            renderImport();
        }
    });
    $("importRetry").addEventListener("click", () => {
        const files = imp.failed.map((f) => f.file);
        imp.failed = [];
        imp.total -= files.length;
        imp.stopped = false;
        startImport(files);
    });

    I.photos = { pickPlaylist, folderName: (id) => folderName(id), lib };
})();
