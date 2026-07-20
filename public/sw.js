/* Profile Control service worker — intentionally inert.
   Previous versions cached wrong root paths under /api/plugins/... and
   broke inventory loading. Unregister + clear caches on activate. */
const CACHE_PREFIX = "hpc-shell-";

self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k.startsWith(CACHE_PREFIX) || k.includes("hpc")).map((k) => caches.delete(k)));
      const clients = await self.clients.matchAll({ type: "window" });
      for (const c of clients) {
        try {
          c.postMessage({ type: "pc-sw-cleared" });
        } catch (_) {}
      }
      await self.registration.unregister();
      await self.clients.claim();
    })()
  );
});

// Do not intercept fetches — always hit network.
self.addEventListener("fetch", () => {});
