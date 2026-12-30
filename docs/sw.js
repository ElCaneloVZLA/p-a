const CACHE_NAME = "poker-advisor-pwa-v25";
const ASSETS = [
  "./",
  "./index.html",
  "./engine.js?v=24",
  "./ranges.js?v=24",
  "./manifest.webmanifest",
  "./icons/apple-touch-icon.png",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  // Network-first for HTML & JS so updates arrive immediately when online,
  // with instant offline cache fallback in Airplane Mode.
  const url = event.request.url;
  const isAppCode =
    event.request.mode === "navigate" ||
    url.endsWith("/") ||
    url.includes(".html") ||
    url.includes(".js");

  if (isAppCode) {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          if (response && response.status === 200) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }
          return response;
        })
        .catch(() => caches.match(event.request).then((c) => c || caches.match("./index.html")))
    );
    return;
  }

  event.respondWith(
    caches.match(event.request).then((cached) => {
      if (cached) return cached;
      return fetch(event.request)
        .then((response) => {
          const isFontAsset = url.includes("fontshare.com");
          if (response && (response.status === 200 || (isFontAsset && response.type === "opaque"))) {
            if (response.type === "basic" || isFontAsset) {
              const copy = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
            }
          }
          return response;
        })
        .catch(() => caches.match("./index.html"));
    })
  );
});
