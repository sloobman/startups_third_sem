/**
 * HoldIt service worker: keeps the application shell available without a network.
 *
 * Strategy
 *  - precache: index.html, styles and ES modules are cached on install;
 *  - navigations: network first, then the cached index.html (so app/index.html opens offline);
 *  - GET /api/*: network first with a cached copy as fallback, so the last known library is shown;
 *  - everything else: cache first with a background refresh.
 */

const CACHE_VERSION = "holdit-shell-v3";
const SHELL_ASSETS = [
  "./",
  "./index.html",
  "./app.js",
  "./app.css",
  "./db.js",
  "./cleaner.js"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_VERSION)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE_VERSION).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE_VERSION);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok) cache.put(request, response.clone());
      return response;
    })
    .catch(() => null);
  return cached || (await network) || Response.error();
}

async function networkFirst(request, options = {}) {
  const cache = await caches.open(CACHE_VERSION);
  try {
    // no-store: the HTTP cache must not mask an outage of the API server.
    const response = await fetch(request, options);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (error) {
    const cached = await cache.match(request);
    if (cached) return tagFromCache(cached);
    if (request.mode === "navigate") {
      const shell = await cache.match("./index.html");
      if (shell) return tagFromCache(shell);
    }
    throw error;
  }
}

/** Mark a cached response so the UI can tell the user that data is not live. */
async function tagFromCache(response) {
  const body = await response.blob();
  const headers = new Headers(response.headers);
  headers.set("X-HoldIt-From-Cache", "1");
  return new Response(body, { status: response.status, statusText: response.statusText, headers });
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);

  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request));
    return;
  }

  if (url.pathname.startsWith("/api/")) {
    event.respondWith(networkFirst(request, { cache: "no-store" }));
    return;
  }

  if (url.origin === self.location.origin) {
    event.respondWith(staleWhileRevalidate(request));
  }
});
