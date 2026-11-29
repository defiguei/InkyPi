// InkyPi PWA service worker — scope /app/.
// Network first so updates show up immediately; the cache is only an offline fallback
// for the app shell. API calls are never cached.
const VERSION = "__PWA_VERSION__";   // filled in by blueprints/pwa.py
const CACHE = `inkypi-pwa-v${VERSION}`;
const SHELL = [
    "/app/",
    "/app/manifest.webmanifest",
    `/static/pwa/app.css?v=${VERSION}`,
    ...["core", "photos", "playlists", "widgets", "settings"].map((name) => `/static/pwa/${name}.js?v=${VERSION}`),
    "/static/pwa/icons/icon-192.png",
    "/static/pwa/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
    event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
    event.waitUntil(
        caches.keys()
            .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
            .then(() => self.clients.claim())
    );
});

self.addEventListener("fetch", (event) => {
    const request = event.request;
    const url = new URL(request.url);
    if (request.method !== "GET" || url.origin !== self.location.origin) return;
    if (!url.pathname.startsWith("/app/") && !url.pathname.startsWith("/static/pwa/")) return;

    event.respondWith(
        fetch(request)
            .then((response) => {
                if (response.ok) {
                    const copy = response.clone();
                    caches.open(CACHE).then((cache) => cache.put(request, copy));
                }
                return response;
            })
            .catch(() => caches.match(request, { ignoreSearch: request.mode === "navigate" }))
    );
});
