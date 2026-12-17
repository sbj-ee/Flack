/* Flack PWA + Web Push client.
 *
 * - Registers the root-scope service worker (/sw.js) on every page.
 * - On the Profile page (#push-settings), wires the "Push Notifications on
 *   this device" button: asks for notification permission, subscribes with
 *   the server's VAPID public key, and stores the subscription via the
 *   CSRF-protected /api/push/ endpoints.
 * CSP-safe: no inline handlers, no eval, no external requests.
 */
(function () {
    'use strict';

    var swSupported = 'serviceWorker' in navigator;
    var registrationPromise = null;

    function registerServiceWorker() {
        if (!swSupported) return Promise.resolve(null);
        if (!registrationPromise) {
            registrationPromise = navigator.serviceWorker.register('/sw.js', { scope: '/' })
                .then(function () { return navigator.serviceWorker.ready; })
                .catch(function () { return null; });
        }
        return registrationPromise;
    }

    function urlBase64ToUint8Array(base64String) {
        var padding = '='.repeat((4 - (base64String.length % 4)) % 4);
        var base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
        var raw = window.atob(base64);
        var out = new Uint8Array(raw.length);
        for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
        return out;
    }

    function isIOS() {
        var ua = navigator.userAgent || '';
        return /iPad|iPhone|iPod/.test(ua) ||
            (ua.indexOf('Macintosh') !== -1 && navigator.maxTouchPoints > 1);
    }

    function isStandalone() {
        return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
            window.navigator.standalone === true;
    }

    function pushSupported() {
        return swSupported && 'PushManager' in window && 'Notification' in window;
    }

    function initSettings(section) {
        var button = document.getElementById('push-toggle');
        var statusEl = document.getElementById('push-status');
        var countEl = document.getElementById('push-device-count');
        var iosNote = document.getElementById('push-ios-note');
        var csrf = section.dataset.csrf || '';
        var publicKey = '';
        var currentSub = null;
        var busy = false;

        function setStatus(text, state) {
            if (!statusEl) return;
            statusEl.textContent = text;
            statusEl.dataset.state = state || '';
        }

        function setCount(n) {
            if (countEl && typeof n === 'number') countEl.textContent = String(n);
        }

        function post(url, body) {
            return fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                body: JSON.stringify(body),
            }).then(function (resp) {
                return resp.json().catch(function () { return {}; }).then(function (data) {
                    if (!resp.ok) throw new Error(data.error || ('HTTP ' + resp.status));
                    return data;
                });
            });
        }

        function render() {
            if (!button) return;
            button.disabled = busy;
            if (currentSub) {
                button.textContent = 'Disable Push Notifications on this device';
                button.dataset.action = 'disable';
                setStatus('Push notifications are on for this device.', 'on');
            } else {
                button.textContent = 'Enable Push Notifications on this device';
                button.dataset.action = 'enable';
                if (window.Notification && Notification.permission === 'denied') {
                    setStatus('Notifications are blocked for Flack in this browser. Allow them in your browser\'s site settings, then try again.', 'blocked');
                } else {
                    setStatus('Push notifications are off for this device.', 'off');
                }
            }
        }

        function syncWithServer(sub) {
            var json = sub.toJSON();
            return post(section.dataset.subscribeUrl, { endpoint: json.endpoint, keys: json.keys })
                .then(function (data) { setCount(data.subscriptions); });
        }

        function subscribe(reg) {
            var options = { userVisibleOnly: true, applicationServerKey: urlBase64ToUint8Array(publicKey) };
            return reg.pushManager.subscribe(options).catch(function (err) {
                // An old subscription made with a different key blocks a new one.
                return reg.pushManager.getSubscription().then(function (old) {
                    if (!old) throw err;
                    return old.unsubscribe().then(function () { return reg.pushManager.subscribe(options); });
                });
            });
        }

        function enable() {
            busy = true;
            render();
            setStatus('Asking for permission\u2026', 'busy');
            Notification.requestPermission().then(function (permission) {
                if (permission !== 'granted') throw new Error('permission');
                return registerServiceWorker();
            }).then(function (reg) {
                if (!reg) throw new Error('Service worker unavailable');
                return subscribe(reg);
            }).then(function (sub) {
                currentSub = sub;
                return syncWithServer(sub);
            }).then(function () {
                busy = false;
                render();
            }).catch(function (err) {
                busy = false;
                render();
                if (err && err.message !== 'permission') {
                    setStatus('Could not enable push notifications: ' + err.message, 'error');
                }
            });
        }

        function disable() {
            if (!currentSub) return;
            busy = true;
            render();
            var endpoint = currentSub.endpoint;
            currentSub.unsubscribe().catch(function () { return false; }).then(function () {
                return post(section.dataset.unsubscribeUrl, { endpoint: endpoint });
            }).then(function (data) {
                currentSub = null;
                setCount(data.subscriptions);
                busy = false;
                render();
            }).catch(function (err) {
                currentSub = null;
                busy = false;
                render();
                setStatus('Push was turned off here, but the server could not be updated: ' + err.message, 'error');
            });
        }

        if (section.dataset.configured !== '1' || !button) return;

        if (isIOS() && !isStandalone()) {
            if (iosNote) iosNote.classList.add('push-ios-note-highlight');
            setStatus('On iPhone and iPad, add Flack to your Home Screen first, then open it from there to enable push.', 'ios');
            button.disabled = true;
            return;
        }
        if (!pushSupported()) {
            setStatus('This browser does not support push notifications.', 'unsupported');
            button.disabled = true;
            return;
        }

        button.addEventListener('click', function () {
            if (busy) return;
            if (button.dataset.action === 'disable') disable();
            else enable();
        });

        fetch(section.dataset.configUrl, { credentials: 'same-origin' })
            .then(function (resp) { return resp.json(); })
            .then(function (cfg) {
                setCount(cfg.subscriptions);
                if (!cfg.configured || !cfg.public_key) {
                    setStatus('Push notifications have not been configured by the server admin.', 'unconfigured');
                    button.disabled = true;
                    return null;
                }
                publicKey = cfg.public_key;
                return registerServiceWorker();
            })
            .then(function (reg) {
                if (!reg) return null;
                return reg.pushManager.getSubscription();
            })
            .then(function (sub) {
                if (!publicKey) return;
                currentSub = sub || null;
                render();
                // Keep the server's copy current (e.g. after signing in as a
                // different user on this device).
                if (currentSub && Notification.permission === 'granted') {
                    syncWithServer(currentSub).catch(function () { /* shown on next toggle */ });
                }
            })
            .catch(function () {
                setStatus('Could not load push notification settings.', 'error');
            });
    }

    function init() {
        registerServiceWorker();
        var section = document.getElementById('push-settings');
        if (section) initSettings(section);
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
