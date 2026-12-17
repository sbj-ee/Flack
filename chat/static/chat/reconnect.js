// reconnect.js - shared WebSocket auto-reconnect for Flack (v0.4.2)
//
// Used by global.js (notifications/presence socket on non-chat pages) and
// chat.js (chat-room socket). Responsibilities:
//   * reconnect with capped exponential backoff + jitter after an unexpected
//     close (e.g. flack-web restarting),
//   * never reconnect after an auth close (4401/4403), an intentional close,
//     or while the page is being unloaded (beforeunload/pagehide) or frozen
//     into the back/forward cache,
//   * retry immediately (resetting the backoff) on window "online" or when the
//     tab becomes visible again,
//   * show a subtle "Reconnecting…" banner only after the socket has been
//     down for a couple of seconds, and clear it once reconnected.
//
// The module is DOM-light and dependency-injected (timers, random, socket
// factory) so it can be unit-tested under Node (chat/js_tests/).
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (root) root.FlackReconnect = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
    'use strict';

    const DEFAULTS = {
        baseDelay: 1000,   // first retry ~1s
        maxDelay: 30000,   // cap at 30s
        factor: 2,         // 1s, 2s, 4s, 8s, 16s, 30s, 30s...
        jitter: 0.3,       // +/- 30% of the nominal delay
        bannerDelay: 2500, // show "Reconnecting…" after this long disconnected
        stableAfter: 10000 // a connection open this long counts as healthy
    };

    // Close codes that mean "do not retry": authentication / authorization
    // failures sent by the server.
    const AUTH_CLOSE_CODES = [4401, 4403];

    function backoffDelay(attempt, opts, random) {
        const o = Object.assign({}, DEFAULTS, opts || {});
        const rnd = typeof random === 'function' ? random : Math.random;
        const n = Math.max(0, attempt | 0);
        const nominal = Math.min(o.maxDelay, o.baseDelay * Math.pow(o.factor, n));
        const spread = nominal * o.jitter;
        let delay = nominal + (rnd() * 2 - 1) * spread;
        // Never exceed the cap (even with positive jitter) and never go below
        // a small floor.
        delay = Math.min(o.maxDelay, Math.max(100, delay));
        return Math.round(delay);
    }

    // Decide whether a close event should trigger a reconnect.
    // info: { code, intentional, unloading }
    function shouldReconnect(info) {
        const i = info || {};
        if (i.unloading || i.intentional) return false;
        if (AUTH_CLOSE_CODES.indexOf(Number(i.code)) !== -1) return false;
        return true;
    }

    // createReconnector(options)
    //   options.connect()  -> returns a new WebSocket-like object (required)
    //   options.onOpen(socket, info)     info.reconnected: true after a drop
    //   options.onMessage(event, socket)
    //   options.onDown(code)             called when an open socket drops
    //   options.onStop(reason)           called when we give up for good
    //   options.checkSession()           optional () => Promise<boolean>; resolves
    //                                    false if the user is logged out. Used
    //                                    when a socket fails before opening
    //                                    (a rejected handshake reports 1006).
    //   options.banner                   optional { show(), hide() }
    //   options.win / options.doc        window / document (for events)
    //   options.setTimeout / clearTimeout / random
    function createReconnector(options) {
        const o = Object.assign({}, DEFAULTS, options || {});
        const win = o.win || (typeof window !== 'undefined' ? window : null);
        const doc = o.doc || (win && win.document) || null;
        const setT = o.setTimeout || function (fn, ms) { return setTimeout(fn, ms); };
        const clearT = o.clearTimeout || function (id) { clearTimeout(id); };
        const random = o.random || Math.random;
        const banner = o.banner || null;

        let socket = null;
        let attempt = 0;
        let retryTimer = null;
        let bannerTimer = null;
        let stableTimer = null;
        let stopped = false;       // gave up (auth failure / intentional close)
        let unloading = false;     // page is being torn down or frozen
        let everOpened = false;    // this page has had at least one open socket
        let openedAt = 0;
        let connecting = false;
        let listenersBound = false;
        let downSince = 0;
        let sessionChecks = 0;

        function now() { return Date.now(); }

        function isOpen() {
            return !!socket && socket.readyState === 1;
        }

        function clearRetry() {
            if (retryTimer !== null) { clearT(retryTimer); retryTimer = null; }
        }

        function clearBannerTimer() {
            if (bannerTimer !== null) { clearT(bannerTimer); bannerTimer = null; }
        }

        function clearStable() {
            if (stableTimer !== null) { clearT(stableTimer); stableTimer = null; }
        }

        function hideBanner() {
            clearBannerTimer();
            if (banner) banner.hide();
        }

        function armBanner() {
            if (!banner || bannerTimer !== null) return;
            bannerTimer = setT(function () {
                bannerTimer = null;
                if (!stopped && !isOpen()) banner.show();
            }, o.bannerDelay);
        }

        function scheduleRetry(delay) {
            if (stopped || unloading) return;
            clearRetry();
            const ms = (typeof delay === 'number') ? delay : backoffDelay(attempt++, o, random);
            retryTimer = setT(function () {
                retryTimer = null;
                open();
            }, ms);
        }

        function detach(sock) {
            if (!sock) return;
            sock.onopen = null;
            sock.onmessage = null;
            sock.onclose = null;
            sock.onerror = null;
        }

        function open() {
            if (stopped || unloading) return;
            if (socket && (socket.readyState === 0 || socket.readyState === 1)) return;
            clearRetry();
            // Drop handlers from any previous socket so a late event from it
            // can't interfere with the new one.
            if (socket) {
                detach(socket);
                try { if (socket.readyState !== 3) socket.close(); } catch (e) { /* ignore */ }
            }
            let sock;
            try {
                sock = o.connect();
            } catch (e) {
                socket = null;
                connecting = false;
                scheduleRetry();
                return;
            }
            socket = sock;
            connecting = true;
            let opened = false;
            let closedHandled = false;

            sock.onopen = function () {
                if (sock !== socket) return;
                opened = true;
                connecting = false;
                openedAt = now();
                const reconnected = everOpened;
                everOpened = true;
                sessionChecks = 0;
                downSince = 0;
                hideBanner();
                // Reset the backoff only once the connection has proven stable,
                // so a server that accepts and immediately drops doesn't cause
                // a tight 1s reconnect loop.
                clearStable();
                stableTimer = setT(function () { stableTimer = null; attempt = 0; }, o.stableAfter);
                if (o.onOpen) o.onOpen(sock, { reconnected: reconnected });
            };
            sock.onmessage = function (e) {
                if (sock !== socket) return;
                if (o.onMessage) o.onMessage(e, sock);
            };
            sock.onerror = function () {
                // onclose follows and drives the reconnect.
            };
            sock.onclose = function (e) {
                if (sock !== socket || closedHandled) return;
                closedHandled = true;
                connecting = false;
                clearStable();
                detach(sock);
                const code = e && typeof e.code === 'number' ? e.code : 1006;
                if (opened && o.onDown) o.onDown(code);
                if (AUTH_CLOSE_CODES.indexOf(code) !== -1) {
                    giveUp('auth');
                    return;
                }
                // Page is being torn down or frozen into the bfcache: don't
                // retry now, but don't give up for good either, so a bfcache
                // restore (pageshow persisted) can reconnect.
                if (unloading) {
                    if (!downSince) downSince = now();
                    return;
                }
                if (stopped) return;
                if (!downSince) downSince = now();
                armBanner();
                if (!opened && typeof o.checkSession === 'function' && sessionChecks < 3) {
                    // Handshake failed: make sure we weren't logged out (an
                    // expired session rejects the handshake, which the browser
                    // reports as 1006 rather than 4401).
                    sessionChecks++;
                    Promise.resolve().then(o.checkSession).then(function (ok) {
                        if (ok === false) giveUp('logged-out');
                        else scheduleRetry();
                    }, function () { scheduleRetry(); });
                    return;
                }
                scheduleRetry();
            };
        }

        function giveUp(reason) {
            stopped = true;
            clearRetry();
            clearStable();
            hideBanner();
            if (o.onStop) o.onStop(reason);
        }

        // Retry right away and reset the backoff (network back / tab visible).
        function retryNow() {
            if (stopped || unloading) return;
            if (isOpen() || connecting) return;
            if (socket && socket.readyState === 0) return;
            attempt = 0;
            clearRetry();
            open();
        }

        function onOnline() { retryNow(); }
        function onVisible() {
            if (doc && doc.visibilityState && doc.visibilityState !== 'visible') return;
            if (unloading) return;
            retryNow();
        }
        function onPageHide() {
            // Covers navigation away, logout, tab close and bfcache freeze.
            unloading = true;
            clearRetry();
            clearBannerTimer();
        }
        function onPageShow(e) {
            // Restored from the back/forward cache: sockets are gone, reconnect.
            if (e && e.persisted) {
                unloading = false;
                if (!stopped && !isOpen()) { attempt = 0; if (!downSince) downSince = now(); armBanner(); retryNow(); }
            }
        }
        function onBeforeUnload() {
            unloading = true;
            clearRetry();
            clearBannerTimer();
        }

        function bindListeners() {
            if (listenersBound || !win) return;
            listenersBound = true;
            win.addEventListener('online', onOnline);
            win.addEventListener('beforeunload', onBeforeUnload);
            win.addEventListener('pagehide', onPageHide);
            win.addEventListener('pageshow', onPageShow);
            if (doc) doc.addEventListener('visibilitychange', onVisible);
        }

        function unbindListeners() {
            if (!listenersBound || !win) return;
            listenersBound = false;
            win.removeEventListener('online', onOnline);
            win.removeEventListener('beforeunload', onBeforeUnload);
            win.removeEventListener('pagehide', onPageHide);
            win.removeEventListener('pageshow', onPageShow);
            if (doc) doc.removeEventListener('visibilitychange', onVisible);
        }

        return {
            start: function () {
                bindListeners();
                open();
            },
            // Stop reconnecting for good (explicit logout / intentional close).
            stop: function (closeSocket) {
                stopped = true;
                clearRetry();
                clearStable();
                hideBanner();
                unbindListeners();
                if (closeSocket && socket) {
                    const s = socket;
                    detach(s);
                    socket = null;
                    try { s.close(1000); } catch (e) { /* ignore */ }
                }
            },
            retryNow: retryNow,
            send: function (data) {
                if (!isOpen()) return false;
                try { socket.send(data); return true; } catch (e) { return false; }
            },
            getSocket: function () { return socket; },
            isOpen: isOpen,
            isStopped: function () { return stopped; },
            isUnloading: function () { return unloading; },
            getAttempt: function () { return attempt; },
            hasPendingRetry: function () { return retryTimer !== null; },
            listenersBound: function () { return listenersBound; },
            _setUnloading: function (v) { unloading = !!v; }
        };
    }

    // Build the "Reconnecting…" banner element (classes only, no inline style,
    // so it is CSP-safe) and return { show, hide, element }.
    function createBanner(doc, text) {
        let el = null;
        function ensure() {
            if (el || !doc || !doc.body) return el;
            el = doc.getElementById('reconnect-banner');
            if (!el) {
                el = doc.createElement('div');
                el.id = 'reconnect-banner';
                el.className = 'reconnect-banner';
                el.setAttribute('role', 'status');
                el.setAttribute('aria-live', 'polite');
                el.textContent = text || 'Reconnecting…';
                el.hidden = true;
                doc.body.appendChild(el);
            }
            return el;
        }
        return {
            show: function () { const b = ensure(); if (b) b.hidden = false; },
            hide: function () { if (el) el.hidden = true; },
            element: function () { return el; }
        };
    }

    // Best-effort "is the session still valid?" probe. A logged-out browser is
    // redirected to the login page; a server that is down/restarting makes the
    // fetch fail, which we treat as "still valid" so reconnecting continues.
    function sessionChecker(win) {
        return function () {
            if (!win || typeof win.fetch !== 'function') return Promise.resolve(true);
            return win.fetch(win.location.href, {
                credentials: 'same-origin', redirect: 'follow', cache: 'no-store',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            }).then(function (res) {
                if (!res) return true;
                if (res.status === 401 || res.status === 403) return false;
                try {
                    const path = new URL(res.url, win.location.href).pathname;
                    if (res.redirected && /\/login\/?$/.test(path)) return false;
                } catch (e) { /* ignore */ }
                return true;
            }, function () { return true; });
        };
    }

    // Mark logout form submissions as intentional so no reconnect races the
    // navigation (pagehide normally covers this too).
    function bindLogoutForms(doc, stopFn) {
        if (!doc) return;
        doc.addEventListener('submit', function (e) {
            const form = e.target;
            if (!form || !form.getAttribute) return;
            const action = form.getAttribute('action') || '';
            if (/\/logout\/?$/.test(action)) stopFn();
        }, true);
    }

    return {
        DEFAULTS: DEFAULTS,
        AUTH_CLOSE_CODES: AUTH_CLOSE_CODES,
        backoffDelay: backoffDelay,
        shouldReconnect: shouldReconnect,
        createReconnector: createReconnector,
        createBanner: createBanner,
        sessionChecker: sessionChecker,
        bindLogoutForms: bindLogoutForms
    };
});
