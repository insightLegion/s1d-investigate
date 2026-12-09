// Cache for S1D Investigate. Database parts are immutable per build (the ?cb= of config.json), so every byte range the
// reader asks for is kept and served from the browser on the next visit. They are encrypted: the cache holds no plain data.
// The page and its scripts go network-first (a new build shows at once); the wasm and the fonts cache-first.
"use strict";
const STATIC = "static-v1";
let current = null;   // the cb of the newest build seen: other db caches are deleted

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.searchParams.has("warm")) return;   // warm-up reads must reach the CDN every visit
  if (url.origin === location.origin && /\/db\/db\.\d+$/.test(url.pathname)) return e.respondWith(part(req, url));
  if (url.pathname.endsWith(".wasm") || /(^|\.)(gstatic|googleapis)\.com$/.test(url.hostname)) return e.respondWith(cacheFirst(req));
  if (url.origin === location.origin) e.respondWith(networkFirst(req));
});

async function part(req, url) {
  const cb = url.searchParams.get("cb") || "0", name = "db-" + cb;
  if (current !== cb) {
    current = cb;
    for (const k of await caches.keys()) if (k.startsWith("db-") && k !== name) await caches.delete(k);
  }
  const range = req.headers.get("range") || "all";
  const key = `${url.href}&range=${range}`;   // Cache matching ignores fragments and Range headers: put the range in the URL
  const cache = await caches.open(name);
  const hit = await cache.match(key);
  if (hit) return new Response(hit.body, { status: Number(hit.headers.get("x-status") || 200), headers: hit.headers });
  const res = await fetch(req);
  if (!res.ok) return res;
  const body = await res.arrayBuffer(), headers = new Headers(res.headers);
  headers.set("x-status", String(res.status));
  cache.put(key, new Response(body, { status: 200, headers })).catch(() => {});   // the cache can be full: then fetch again next time
  return new Response(body, { status: res.status, headers });
}

async function cacheFirst(req) {
  const cache = await caches.open(STATIC), hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok || res.type === "opaque") cache.put(req, res.clone()).catch(() => {});
  return res;
}

async function networkFirst(req) {
  const cache = await caches.open(STATIC);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone()).catch(() => {});
    return res;
  } catch (err) {
    const hit = await cache.match(req);
    if (hit) return hit;
    throw err;
  }
}
