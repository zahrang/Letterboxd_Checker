"use strict";

// Caches the app shell so the page opens instantly from the Home Screen, even
// while the free server is still waking up. API calls are never cached here
// (the server has its own cache), so results are always fresh.
//
// Strategy: stale-while-revalidate. The cached copy is shown at once and a fresh
// copy is fetched in the background, so a new deploy appears on the next launch.
// Bump VERSION when the list of files changes.
const VERSION = "v1";
const CACHE = `watchlist-finder-${VERSION}`;
const SHELL = [
  "/",
  "/styles.css",
  "/app.js",
  "/manifest.webmanifest",
  "/icons/icon.svg",
  "/icons/icon-192.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  const isShell = event.request.method === "GET"
    && url.origin === self.location.origin
    && !url.pathname.startsWith("/api/")
    && !url.pathname.startsWith("/docs")
    && !url.pathname.startsWith("/openapi");
  if (!isShell) return; // API, docs and TMDB posters go straight to the network

  const key = event.request.mode === "navigate" ? "/" : event.request;
  event.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const cached = await cache.match(key);
      const fresh = fetch(event.request)
        .then((response) => {
          if (response.ok) cache.put(key, response.clone());
          return response;
        })
        .catch(() => cached);
      if (cached) {
        event.waitUntil(fresh); // keep the worker alive while it refreshes the cache
        return cached;
      }
      return fresh;
    }),
  );
});
