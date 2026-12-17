/* Flack service worker (served at /sw.js, scope /).
 *
 * - push: shows a notification from the server's JSON payload.
 * - notificationclick: focuses an open Flack window (navigating it to the
 *   message's channel) or opens a new one.
 * - Offline fallback: if a page navigation fails because the network is down,
 *   show the cached /offline/ page (plus its stylesheet and icon).
 *
 * Security: this worker caches ONLY the public offline page and app icon,
 * precached at install time. It never stores any other response, so
 * authenticated pages, /media/ uploads and /api/ data never land in the
 * service-worker cache.
 */
'use strict';

const VERSION = '__FLACK_VERSION__';
const CACHE_NAME = 'flack-shell-' + VERSION;
const DEFAULT_ICON = '__FLACK_ICON__';
const OFFLINE_STYLE = '__FLACK_STYLE__';
const OFFLINE_URL = '/offline/';
const PRECACHE_URLS = [OFFLINE_URL, DEFAULT_ICON, OFFLINE_STYLE];

// Paths that must never be cached (checked before any cache write).
const NEVER_CACHE = ['/media/', '/api/', '/chat/', '/admin/', '/custom_admin/',
    '/profile/', '/search/', '/bookmarks/', '/dm/', '/message/', '/user/'];

function isCacheable(url) {
    const u = new URL(url, self.location.origin);
    if (u.origin !== self.location.origin) return false;
    if (NEVER_CACHE.some(function (p) { return u.pathname.startsWith(p); })) return false;
    return PRECACHE_URLS.indexOf(u.pathname + u.search) !== -1;
}

self.addEventListener('install', function (event) {
    event.waitUntil(
        caches.open(CACHE_NAME).then(function (cache) {
            return Promise.all(PRECACHE_URLS.filter(isCacheable).map(function (url) {
                return fetch(url, { credentials: 'omit', redirect: 'error' }).then(function (resp) {
                    if (resp.ok) return cache.put(url, resp);
                    return undefined;
                }).catch(function () { /* offline page is best-effort */ });
            }));
        }).then(function () { return self.skipWaiting(); })
    );
});

self.addEventListener('activate', function (event) {
    event.waitUntil(
        caches.keys().then(function (keys) {
            return Promise.all(keys.map(function (key) {
                if (key.startsWith('flack-') && key !== CACHE_NAME) return caches.delete(key);
                return undefined;
            }));
        }).then(function () { return self.clients.claim(); })
    );
});

// Network only. On a failed top-level navigation, fall back to the offline
// page; the offline page's own public assets fall back to their precached copy.
self.addEventListener('fetch', function (event) {
    const req = event.request;
    if (req.method !== 'GET') return;
    if (req.mode !== 'navigate') {
        if (!isCacheable(req.url)) return;
        event.respondWith(fetch(req).catch(function () {
            return caches.match(req).then(function (cached) {
                return cached || Response.error();
            });
        }));
        return;
    }
    event.respondWith(
        fetch(req).catch(function () {
            return caches.match(OFFLINE_URL).then(function (cached) {
                return cached || new Response('You are offline.', {
                    status: 503,
                    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
                });
            });
        })
    );
});

function safeUrl(url) {
    try {
        const u = new URL(url || '/', self.location.origin);
        if (u.origin !== self.location.origin) return '/';
        return u.pathname + u.search + u.hash;
    } catch (e) {
        return '/';
    }
}

self.addEventListener('push', function (event) {
    let data = {};
    if (event.data) {
        try {
            data = event.data.json();
        } catch (e) {
            data = { body: event.data.text() };
        }
    }
    const title = data.title || 'Flack';
    const options = {
        body: data.body || '',
        icon: data.icon || DEFAULT_ICON,
        badge: DEFAULT_ICON,
        tag: data.tag || undefined,
        renotify: Boolean(data.tag),
        data: { url: safeUrl(data.url) },
    };
    event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', function (event) {
    event.notification.close();
    const target = safeUrl(event.notification.data && event.notification.data.url);
    event.waitUntil(
        self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (windows) {
            for (const client of windows) {
                const u = new URL(client.url);
                if (u.origin === self.location.origin && 'focus' in client) {
                    return client.focus().then(function (c) {
                        const w = c || client;
                        if ('navigate' in w) return w.navigate(target).catch(function () { return w; });
                        return w;
                    });
                }
            }
            return self.clients.openWindow(target);
        })
    );
});
