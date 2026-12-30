
// global.js - Global Presence and Notifications

// Shared notification helpers used by both global.js (non-chat pages) and
// chat.js (chat rooms): an unread badge in the browser tab title and an
// optional notification sound. The server only sends a 'notification' when a
// mention/DM survives the mute/DND filter, so anything that reaches here is
// already something the user opted to hear about.
window.flackNotify = (function () {
    // Strip any pre-existing "(N) " prefix so reloads don't compound it.
    const baseTitle = document.title.replace(/^\(\d+\)\s*/, '');
    let unread = 0;

    // Favicon dot: draw the normal favicon onto a canvas with a small red dot
    // in the corner while there's unread activity, and restore it when cleared.
    const faviconEl = document.querySelector('link[rel="icon"]');
    const originalFavicon = faviconEl ? faviconEl.href : null;
    let faviconImg = null;

    function withFaviconImage(cb) {
        if (faviconImg || !originalFavicon) { cb(); return; }
        const img = new Image();
        img.onload = function () { faviconImg = img; cb(); };
        img.onerror = function () { cb(); };
        img.src = originalFavicon;
    }

    function drawFaviconDot() {
        if (!faviconEl) return;
        withFaviconImage(function () {
            try {
                const size = 64;
                const canvas = document.createElement('canvas');
                canvas.width = size;
                canvas.height = size;
                const ctx = canvas.getContext('2d');
                if (faviconImg) ctx.drawImage(faviconImg, 0, 0, size, size);
                const r = size * 0.26;
                const cx = size - r - 3;
                const cy = r + 3;
                ctx.beginPath();
                ctx.arc(cx, cy, r, 0, 2 * Math.PI);
                ctx.fillStyle = '#e53935';
                ctx.fill();
                ctx.lineWidth = size * 0.06;
                ctx.strokeStyle = '#fff';
                ctx.stroke();
                faviconEl.href = canvas.toDataURL('image/png');
            } catch (e) { /* tainted/unsupported canvas — leave favicon as-is */ }
        });
    }

    function restoreFavicon() {
        if (faviconEl && originalFavicon) faviconEl.href = originalFavicon;
    }

    function render() {
        document.title = unread > 0 ? `(${unread}) ${baseTitle}` : baseTitle;
        if (unread > 0) drawFaviconDot();
        else restoreFavicon();
    }

    // Count toward the tab badge only while the tab is backgrounded; if the
    // user is looking at the app they'll see the toast/message directly.
    function bump() {
        if (!document.hidden) return;
        unread += 1;
        render();
    }

    function clear() {
        if (unread === 0) return;
        unread = 0;
        render();
    }

    // Sound is a per-device preference (localStorage), on by default.
    function soundEnabled() { return localStorage.getItem('flackSound') !== 'off'; }
    function setSound(on) { localStorage.setItem('flackSound', on ? 'on' : 'off'); }

    let audio = null;
    function play() {
        if (!soundEnabled()) return;
        try {
            if (!audio) audio = new Audio('/static/chat/sounds/notify.wav');
            audio.currentTime = 0;
            // Autoplay can be blocked until the user has interacted with the
            // page; swallow that rejection rather than throwing.
            audio.play().catch(() => { });
        } catch (e) { /* ignore */ }
    }

    // A new mention both pings and bumps the tab badge.
    function notify() { play(); bump(); }

    // Clear the badge as soon as the user returns to the tab.
    window.addEventListener('focus', clear);
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) clear();
    });

    // Ask for desktop-notification permission once, on the user's first click
    // (browsers require a user gesture). global.js loads on every page, so this
    // covers the whole app — not just chat rooms.
    document.addEventListener('click', function () {
        if ('Notification' in window && Notification.permission === 'default') {
            const p = Notification.requestPermission();
            if (p && p.catch) p.catch(function () { });
        }
    }, { once: true });

    return { bump, clear, play, notify, soundEnabled, setSound };
})();

document.addEventListener('DOMContentLoaded', function () {
    // Determine if we already have a specialized socket (chat room)
    // If NOT, we connect to the global socket.
    // Actually, we can ALWAYS connect to global socket for presence tracking on all pages.
    // But ChatConsumer handles presence too.
    // If we have TWO sockets (Chat + Global), we rely on our refactored backend logic (set of connections)
    // so duplicate 'online' signals are safely handled.

    // However, ChatConsumer ALREADY subscribes to 'global_presence' and handles 'user_status'.
    // So if we are in a Chat Room, we duplicate the RECEIVING of user status (both sockets receive it).
    // And duplicate SENDING of online status.

    // To minimize overhead:
    // If window.chatSocket is expected (we are in a room), maybe we DON'T need GlobalSocket?
    // BUT we need GlobalSocket for:
    // 1. Presence tracking when NOT in a room (this is the main fix).
    // 2. Notifications when NOT in a room.

    // So we should connect GlobalSocket if we are NOT in a room.

    const isChatRoom = !!document.getElementById('chat-log'); // Naive check
    // Actually, check if 'window.channelId' is defined?
    // chat.js is loaded in 'extra_head' of chat_room.

    // Wait, chat.js calls connectWebSocket() on DOMContentLoaded.
    // If we run this script also on DOMContentLoaded, we can check.

    // Safer: Always connect Global Socket on pages that DON'T have a chat room.
    // On Chat Room pages, the Chat Socket handles everything (Presence + Notifs).
    // So we ONLY need this on pages like Channel List, Admin, etc.

    // How to detect?
    // Check for a specific marker or variable.

    // Check if we are in a chat room.
    // The chat room template sets window.channelId exactly in a <script> block.
    // However, that script block executes synchronously.
    // If global.js runs BEFORE that script block, window.channelId will be undefined.
    // If global.js runs AFTER, it will be defined.
    // 'base.html' loads global.js in the <head> usually, or at end of body?
    // In our base.html setup:
    // <script src="{% static 'chat/global.js' %}"></script> is BEFORE {% block extra_head %}
    // in extra_head of chat_room, we set window.channelId.
    // So global.js runs FIRST, sees no channelId, and connects.
    // THEN chat_room loads, sets channelId, and connects chat.js too.
    // Result: TWO connections.

    // Fix: We should check for the PRESENCE of the chat UI element which implies we ARE on a chat page,
    // even if the variable isn't set yet.
    // OR, we defer the connection in global.js until window load, by which time inline scripts have run.

    // Improve Chat Page detection:
    // If global.js runs in <head>, body elements like #chat-log exist yet? NO.
    // So document.getElementById('chat-log') returns null.
    // Then wait, global.js connects.
    // THEN chat_room renders.
    // THEN chat.js connects.
    // Result: Double connection.

    // Fix: Rely on URL pattern OR wait for load.
    // URL pattern is safest for now.
    const isChatPage = window.location.pathname.match(/^\/chat\/\d+\/$/);

    if (isChatPage) {
        console.log("GlobalJS: Chat page detected via URL. Skipping Global Socket connection.");
        return;
    }

    // We are NOT in a chat room (e.g. Channel List). Connect (with auto-reconnect)
    // so presence and notifications keep working on this page.
    connectGlobalSocket();
});

// Quick channel switcher (Ctrl/Cmd-K): a fuzzy "jump to a channel or DM"
// palette available on every page. Channels are fetched once (then cached) the
// first time it opens.
(function () {
    let overlay, input, list;
    let filtered = [];
    let active = 0;
    let cache = null;

    // Subsequence fuzzy match: every char of the query appears in order.
    function fuzzy(q, text) {
        q = q.toLowerCase();
        text = text.toLowerCase();
        if (!q) return true;
        let i = 0;
        for (const ch of text) {
            if (ch === q[i]) i++;
            if (i === q.length) return true;
        }
        return false;
    }

    async function getChannels() {
        if (cache) return cache;
        try {
            const res = await fetch('/channels/quick/');
            cache = res.ok ? ((await res.json()).channels || []) : [];
        } catch (e) {
            cache = [];
        }
        return cache;
    }

    function ensureDom() {
        if (overlay) return;
        overlay = document.createElement('div');
        overlay.className = 'qs-overlay';
        overlay.innerHTML = `
            <div class="qs-modal" role="dialog" aria-label="Quick switch">
                <input class="qs-input" type="text" placeholder="Jump to a channel or DM…" autocomplete="off" spellcheck="false">
                <ul class="qs-list"></ul>
                <div class="qs-hint">↑↓ to navigate · ↵ to open · esc to close</div>
            </div>`;
        document.body.appendChild(overlay);
        input = overlay.querySelector('.qs-input');
        list = overlay.querySelector('.qs-list');
        overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(); });
        input.addEventListener('input', () => render(input.value));
        input.addEventListener('keydown', onKey);
    }

    function render(q) {
        filtered = (cache || []).filter((it) => fuzzy(q, it.name));
        active = 0;
        if (!filtered.length) {
            list.innerHTML = '<li class="qs-empty">No matches</li>';
            return;
        }
        list.innerHTML = filtered.map((it, i) =>
            `<li class="qs-item${i === 0 ? ' qs-active' : ''}" data-i="${i}">` +
            `<span class="qs-prefix">${it.type === 'dm' ? '@' : '#'}</span>${escapeHtml(it.name)}</li>`
        ).join('');
        Array.from(list.querySelectorAll('.qs-item')).forEach((li) => {
            const i = parseInt(li.dataset.i, 10);
            li.addEventListener('mouseenter', () => setActive(i));
            li.addEventListener('click', () => go(filtered[i]));
        });
    }

    function setActive(i) {
        active = i;
        list.querySelectorAll('.qs-item').forEach((li, idx) =>
            li.classList.toggle('qs-active', idx === i));
    }

    function scrollActive() {
        const el = list.querySelector('.qs-active');
        if (el) el.scrollIntoView({ block: 'nearest' });
    }

    function onKey(e) {
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            if (filtered.length) { setActive((active + 1) % filtered.length); scrollActive(); }
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            if (filtered.length) { setActive((active - 1 + filtered.length) % filtered.length); scrollActive(); }
        } else if (e.key === 'Enter') {
            e.preventDefault();
            go(filtered[active]);
        } else if (e.key === 'Escape') {
            e.preventDefault();
            close();
        }
    }

    function go(it) {
        if (it) window.location.href = it.url;
    }

    async function open() {
        ensureDom();
        overlay.classList.add('qs-open');
        input.value = '';
        list.innerHTML = '';
        input.focus();
        await getChannels();      // populate cache
        render('');               // then show full list
    }

    function close() {
        if (overlay) overlay.classList.remove('qs-open');
    }

    document.addEventListener('keydown', function (e) {
        if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
            e.preventDefault();
            if (overlay && overlay.classList.contains('qs-open')) close();
            else open();
        }
    });
})();

// Only navigate to notification links on this site.
function flackNotificationLink(data) {
    function sameOrigin(value) {
        if (typeof value !== 'string' || !value) return null;
        try {
            const url = new URL(value, window.location.href);
            if ((url.protocol === 'http:' || url.protocol === 'https:') &&
                url.origin === window.location.origin && !url.username && !url.password) {
                return url.href;
            }
        } catch (e) { /* ignore invalid URL */ }
        return null;
    }
    const fallback = '/chat/' + encodeURIComponent(data.channel_id) +
        '/#message-' + encodeURIComponent(data.message_id);
    return sameOrigin(data.link) || sameOrigin(fallback) || new URL('/', window.location.href).href;
}

// Escape text for safe insertion into innerHTML (toasts).
function escapeHtml(s) {
    const div = document.createElement('div');
    div.textContent = (s === undefined || s === null) ? '' : String(s);
    return div.innerHTML;
}

// Show one message notification: sound, tab-title badge + favicon dot, a
// desktop notification (only when the tab is backgrounded and permitted),
// and an in-app toast. Shared by global.js (non-chat pages) and chat.js.
//
// The server sends at most one 'notification' per message per user, and
// already drops the sender, muted channels, do-not-disturb and channels the
// user can't access. The client adds two rules:
//   - skip entirely while the user is looking at that exact channel in a
//     visible tab (they see the message arrive);
//   - never show the same message_id twice in this tab (safety net).
(function () {
    const seen = new Set();
    const seenOrder = [];

    function alreadyShown(data) {
        const id = data.message_id;
        if (!id) return false; // administrative notices have no message id
        if (seen.has(id)) return true;
        seen.add(id);
        seenOrder.push(id);
        if (seenOrder.length > 200) seen.delete(seenOrder.shift());
        return false;
    }

    function viewingChannel(channelId) {
        return !document.hidden && window.channelId !== undefined && window.channelId !== null
            && String(channelId) === String(window.channelId);
    }

    function describe(data) {
        const sender = data.sender || 'Someone';
        const where = data.channel_name || 'chat';
        if (data.title) {
            return { title: data.title, line: data.body || '' , raw: true };
        }
        if (data.kind === 'dm' || (data.kind == null && data.is_dm)) {
            return { title: 'New direct message', line: sender + ' sent you a direct message.' };
        }
        if (data.kind === 'message') {
            return { title: 'New message in #' + where, line: sender + ' posted in #' + where + '.' };
        }
        return { title: 'New Mention', line: sender + ' mentioned you in ' + where + '.' };
    }

    function container() {
        let c = document.getElementById('notification-container');
        if (!c) {
            c = document.createElement('div');
            c.id = 'notification-container';
            document.body.appendChild(c);
        }
        return c;
    }

    function handle(data) {
        if (!data) return false;
        const isNotice = !!data.title;
        if (!isNotice && viewingChannel(data.channel_id)) return false;
        if (alreadyShown(data)) return false;

        if (window.flackNotify) window.flackNotify.notify();

        const link = flackNotificationLink(data);
        const text = describe(data);

        if (document.hidden && 'Notification' in window && Notification.permission === 'granted') {
            try {
                const opts = {
                    body: data.body || data.content || '',
                    icon: '/static/chat/images/favicon.png',
                };
                if (data.message_id) opts.tag = 'notif-' + data.message_id;
                const n = new Notification(text.title === 'New Mention' && !data.title
                    ? 'New mention from ' + (data.sender || '') : text.title, opts);
                n.onclick = function () {
                    window.focus();
                    window.location.href = link;
                    this.close();
                };
            } catch (e) { /* ignore */ }
        }

        const toast = document.createElement('div');
        toast.className = 'notification-toast';
        if (data.message_id) toast.dataset.messageId = String(data.message_id);
        const head = document.createElement('div');
        head.className = 'notification-toast-title';
        head.textContent = text.title;
        const line = document.createElement('div');
        line.className = 'notification-toast-body';
        if (text.raw) {
            line.textContent = text.line;
        } else if (data.kind === 'dm' || data.kind === 'message' || (data.kind == null && data.is_dm)) {
            line.textContent = text.line;
        } else {
            const strong = document.createElement('strong');
            strong.textContent = data.sender || '';
            line.appendChild(strong);
            line.appendChild(document.createTextNode(' mentioned you in ' + (data.channel_name || 'chat') + '.'));
        }
        toast.appendChild(head);
        toast.appendChild(line);
        const preview = (data.content || '').substring(0, 50);
        if (preview && !data.body) {
            const p = document.createElement('div');
            p.className = 'notification-toast-preview';
            p.textContent = preview + ((data.content || '').length > 50 ? '...' : '');
            toast.appendChild(p);
        }
        toast.addEventListener('click', function () { window.location.href = link; });
        container().appendChild(toast);
        setTimeout(function () { toast.remove(); }, 5000);
        return true;
    }

    window.handleFlackNotification = handle;
})();

// Global notifications/presence socket with auto-reconnect (reconnect.js):
// capped exponential backoff + jitter, no retry after auth close / logout /
// navigation away, immediate retry on "online" / tab visible, and a delayed
// "Reconnecting…" banner. See window.flackGlobalReconnect.
let globalHeartbeat = null;

function stopGlobalHeartbeat() {
    if (globalHeartbeat) { clearInterval(globalHeartbeat); globalHeartbeat = null; }
}

function sendGlobalHeartbeat() {
    const sock = window.globalSocket;
    if (sock && sock.readyState === WebSocket.OPEN) {
        try { sock.send(JSON.stringify({ command: 'heartbeat' })); } catch (e) { /* ignore */ }
    }
}

// Background/occluded tabs throttle setInterval (Chrome can stretch it to
// about 60s), so refresh presence immediately when the tab becomes visible or
// focused again instead of waiting for the next interval tick.
let globalHeartbeatWakeupsBound = false;
function bindGlobalHeartbeatWakeups() {
    if (globalHeartbeatWakeupsBound) return;
    globalHeartbeatWakeupsBound = true;
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) sendGlobalHeartbeat();
    });
    window.addEventListener('focus', sendGlobalHeartbeat);
    window.addEventListener('pageshow', sendGlobalHeartbeat);
}

function applyPresenceSnapshot(ids) {
    if (!Array.isArray(ids)) return;
    const online = new Set(ids.map(function (id) { return String(id); }));
    document.querySelectorAll('[data-user-id].presence-dot, [data-user-id].presence-dot-small, [data-user-id].presence-dot-overlay').forEach(function (el) {
        const isOnline = online.has(String(el.getAttribute('data-user-id')));
        el.classList.remove('status-online', 'status-offline');
        el.classList.add(isOnline ? 'status-online' : 'status-offline');
    });
}
window.applyPresenceSnapshot = applyPresenceSnapshot;

function handleGlobalMessage(e) {
    let data;
    try { data = JSON.parse(e.data); } catch (err) { return; }

    if (data.type === 'user_status') {
        if (window.updateUserStatus) {
            window.updateUserStatus(data.user_id, data.status);
        }
    } else if (data.type === 'presence_snapshot') {
        // Sent by the server right after (re)connect: refresh every dot.
        applyPresenceSnapshot(data.online_user_ids);
    } else if (data.type === 'notification') {
        // Mentions, DMs, new channel messages and admin notices.
        window.handleFlackNotification(data);
    } else if (data.type === 'channel_deleted') {
        handleChannelDeleted(data);
    } else if (data.type === 'channel_created') {
        handleChannelCreated(data);
    } else if (data.type === 'channel_activity') {
        // New message in a channel this user can see (never their own,
        // muted, or inaccessible channels: filtered server-side).
        // Only bumps the unread badge; sounds/toasts stay with 'notification'.
        bumpChannelUnreadBadge(data.channel_id);
    }
}

function connectGlobalSocket() {
    const protocol = (window.location.protocol === 'https:' ? 'wss://' : 'ws://');
    const url = protocol + window.location.host + '/ws/global/';

    if (!window.FlackReconnect) {
        // Fallback if reconnect.js failed to load: plain single connection.
        window.globalSocket = new WebSocket(url);
        return;
    }
    if (window.flackGlobalReconnect) {
        window.flackGlobalReconnect.retryNow();
        return;
    }

    const banner = window.FlackReconnect.createBanner(document);
    const rc = window.FlackReconnect.createReconnector({
        connect: function () {
            window.globalSocket = new WebSocket(url);
            return window.globalSocket;
        },
        banner: banner,
        checkSession: window.FlackReconnect.sessionChecker(window),
        onOpen: function (sock, info) {
            console.log(info.reconnected ? 'Global socket reconnected' : 'Global socket connected');
            // Heartbeat so the server keeps presence accurate (a dropped socket
            // stops heartbeating and is reaped instead of lingering "online").
            // One interval only: clear any previous one before starting.
            stopGlobalHeartbeat();
            sendGlobalHeartbeat();
            // Ask the server for the current online set so presence dots are
            // correct again right after a reconnect (e.g. flack-web restart).
            try { sock.send(JSON.stringify({ command: 'presence_sync' })); } catch (e) { /* ignore */ }
            globalHeartbeat = setInterval(sendGlobalHeartbeat, 20000);
            bindGlobalHeartbeatWakeups();
        },
        onMessage: handleGlobalMessage,
        onDown: function () {
            stopGlobalHeartbeat();
        },
        onStop: function () {
            stopGlobalHeartbeat();
        }
    });
    window.flackGlobalReconnect = rc;
    window.FlackReconnect.bindLogoutForms(document, function () { rc.stop(false); });
    rc.start();
}

function showGlobalToast(data) {
    // Sound + tab-title unread badge.
    window.flackNotify.notify();

    const link = flackNotificationLink(data);

    // Check permission for desktop notif
    if (document.hidden && "Notification" in window && Notification.permission === "granted") {
        new Notification(data.title || `New mention from ${data.sender}`, {
            body: data.body || data.content || '',
            icon: '/static/chat/images/favicon.png'
        });
    }

    // In-app toast
    let container = document.getElementById('notification-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'notification-container';
        container.style.position = 'fixed';
        container.style.top = '20px';
        container.style.right = '20px';
        container.style.zIndex = '9999';
        document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.className = 'notification-toast'; // Ensure CSS is available or inline it
    toast.style.background = 'var(--surface-elevated)';
    toast.style.color = 'white';
    toast.style.padding = '15px';
    toast.style.borderRadius = '5px';
    toast.style.marginBottom = '10px';
    toast.style.boxShadow = '0 2px 10px rgba(0,0,0,0.5)';
    toast.style.cursor = 'pointer';
    toast.style.animation = 'slideIn 0.3s ease-out';

    const bodyLine = data.body
        ? escapeHtml(data.body)
        : `<strong>${escapeHtml(data.sender)}</strong> mentioned you in ${escapeHtml(data.channel_name || 'chat')}.`;
    const preview = (data.content || '').substring(0, 50);
    toast.innerHTML = `
        <div style="font-weight:bold; margin-bottom:5px;">${escapeHtml(data.title || 'New Mention')}</div>
        <div style="font-size:0.9em;">${bodyLine}</div>
        ${preview ? `<div style="font-size:0.8em; margin-top:5px; color:var(--text-soft);">${escapeHtml(preview)}...</div>` : ''}
    `;

    toast.onclick = function () {
        window.location.href = link;
    };

    container.appendChild(toast);
    setTimeout(() => { toast.remove(); }, 5000);
}

// Ensure updateUserStatus is available globally if chat.js isn't loaded
if (!window.updateUserStatus) {
    window.updateUserStatus = function (userId, status) {
        const isOnline = (status === 'online');
        const elements = document.querySelectorAll(`[data-user-id="${userId}"].presence-dot, [data-user-id="${userId}"].presence-dot-small, [data-user-id="${userId}"].presence-dot-overlay`);

        elements.forEach(el => {
            el.classList.remove('status-online', 'status-offline');
            el.classList.add(isOnline ? 'status-online' : 'status-offline');
        });
    };
}

function handleChannelDeleted(data) {
    // Remove the channel/DM from the list if we're on the channel list page
    const channelLink = document.querySelector(`a[href="/chat/${data.channel_id}/"]`);
    if (channelLink) {
        const listItem = channelLink.closest('li');
        if (listItem) {
            listItem.style.transition = 'opacity 0.3s, transform 0.3s';
            listItem.style.opacity = '0';
            listItem.style.transform = 'translateX(-20px)';
            setTimeout(() => listItem.remove(), 300);
        }
    }

    // Show a toast notification
    showToast('Conversation Deleted', `${data.deleted_by} deleted the conversation.`, 'var(--danger-bg)');
}

function handleChannelCreated(data) {
    const dmChannelId = Number.parseInt(data.channel_id, 10);
    // Show toast notification
    showToast('New Conversation', `${data.created_by} started a conversation with you.`, 'var(--success-bg)');

    // Add the new DM to the list if we're on the channel list page
    const dmList = document.getElementById('dm-list');
    if (!dmList || !data.is_dm) {
        return;
    }

    // Check if it already exists
    if (document.querySelector(`a[href="/chat/${dmChannelId}/"]`)) {
        return;
    }

    // Remove "No direct messages" placeholder if present
    const placeholder = document.getElementById('no-dms-placeholder');
    if (placeholder) {
        placeholder.remove();
    }

    // Create new list item
    const li = document.createElement('li');
    li.className = 'nav-item';
    li.dataset.name = data.created_by.toLowerCase();
    li.style.cssText = 'display: flex; justify-content: space-between; align-items: center;';
    li.innerHTML = `
        <a href="/chat/${dmChannelId}/" style="display: flex; align-items: center; gap: 8px; flex: 1;">
        </a>
        <form method="post" action="/chat/${dmChannelId}/delete/" style="margin: 0;" data-confirm="Delete this conversation?">
            <input type="hidden" name="csrfmiddlewaretoken" value="${document.querySelector('[name=csrfmiddlewaretoken]')?.value || ''}">
            <button type="submit" style="background: none; border: none; color: var(--error-color); cursor: pointer; padding: 5px;" title="Delete conversation">✕</button>
        </form>
    `;

    const dmLink = li.querySelector('a');
    const dmDot = document.createElement('span');
    dmDot.className = 'presence-dot status-online';
    dmDot.setAttribute('data-user-id', data.created_by_id == null ? '' : String(data.created_by_id));
    dmLink.replaceChildren(dmDot, document.createTextNode(data.created_by == null ? '' : String(data.created_by)));

    // Add to beginning of list
    dmList.insertBefore(li, dmList.firstChild);
}

function showToast(title, message, bgColor) {
    let container = document.getElementById('notification-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'notification-container';
        container.style.position = 'fixed';
        container.style.top = '20px';
        container.style.right = '20px';
        container.style.zIndex = '9999';
        document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.style.background = bgColor || 'var(--surface-elevated)';
    toast.style.color = 'white';
    toast.style.padding = '15px';
    toast.style.borderRadius = '5px';
    toast.style.marginBottom = '10px';
    toast.style.boxShadow = '0 2px 10px rgba(0,0,0,0.5)';
    toast.style.cursor = 'pointer';

    toast.innerHTML = `
        <div style="font-weight:bold; margin-bottom:5px;">${escapeHtml(title)}</div>
        <div style="font-size:0.9em;">${escapeHtml(message)}</div>
    `;

    toast.onclick = () => toast.remove();
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
}

// ---- Username hover profile card ----
// Shows a small profile card when hovering any element with class
// "user-hover" and a data-user-id. Works across channels, DMs and threads
// via event delegation, so dynamically-added messages are covered too.
(function () {
    const cache = {};
    let card = null;
    let showTimer = null;
    let hideTimer = null;
    let currentId = null;

    function ensureCard() {
        if (card) return card;
        card = document.createElement('div');
        card.className = 'user-hovercard';
        document.body.appendChild(card);
        card.addEventListener('mouseenter', () => clearTimeout(hideTimer));
        card.addEventListener('mouseleave', hideCard);
        return card;
    }

    function render(d) {
        const el = (tag, className, text) => {
            const node = document.createElement(tag);
            if (className) node.className = className;
            if (text !== undefined && text !== null) node.textContent = String(text);
            return node;
        };
        const fragment = document.createDocumentFragment();
        const head = el('div', 'user-hovercard-head');
        let avatar;
        if (d.avatar_url) {
            avatar = el('img', 'user-hovercard-avatar');
            avatar.setAttribute('src', String(d.avatar_url));
            avatar.setAttribute('alt', '');
        } else {
            avatar = el('div', 'user-hovercard-avatar', d.initial || '?');
        }

        const details = el('div');
        const name = el('div', 'user-hovercard-name', (d.username || '') + ' ');
        if (d.is_superuser || d.is_staff) {
            name.appendChild(d.is_superuser
                ? el('span', 'badge badge-admin', 'ADMIN')
                : el('span', 'badge badge-mod', 'MOD'));
        }
        details.appendChild(name);

        const presence = el('div', 'user-hovercard-row');
        presence.style.marginTop = '2px';
        presence.appendChild(el('span', 'presence-dot ' + (d.online ? 'status-online' : 'status-offline')));
        presence.appendChild(document.createTextNode(' ' + (d.online ? 'Online' : 'Offline')));
        details.appendChild(presence);
        head.appendChild(avatar);
        head.appendChild(details);
        fragment.appendChild(head);

        if (d.status_message) {
            const emoji = d.status_emoji ? String(d.status_emoji) + ' ' : '';
            fragment.appendChild(el('div', 'user-hovercard-row', emoji + String(d.status_message)));
        }
        fragment.appendChild(el('div', 'user-hovercard-row', 'Member since ' + (d.member_since || '')));
        return fragment;
    }

    function position(target) {
        const r = target.getBoundingClientRect();
        const c = ensureCard();
        const cw = c.offsetWidth, ch = c.offsetHeight;
        let left = r.left;
        let top = r.bottom + 8;
        if (left + cw > window.innerWidth - 8) left = window.innerWidth - cw - 8;
        if (left < 8) left = 8;
        if (top + ch > window.innerHeight - 8) top = r.top - ch - 8; // flip above
        if (top < 8) top = 8;
        c.style.left = left + 'px';
        c.style.top = top + 'px';
    }

    function showFor(target) {
        const id = target.dataset.userId;
        if (!id || id === 'undefined') return;
        currentId = id;
        const c = ensureCard();
        const show = (d) => {
            if (currentId !== id) return;
            c.replaceChildren(render(d));
            position(target);
            c.classList.add('visible');
        };
        if (cache[id]) { show(cache[id]); return; }
        fetch(`/user/${id}/info/`, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(r => r.ok ? r.json() : Promise.reject())
            .then(d => { cache[id] = d; show(d); })
            .catch(() => {});
    }

    function hideCard() {
        if (card) card.classList.remove('visible');
        currentId = null;
    }

    document.addEventListener('mouseover', (e) => {
        const t = e.target.closest('.user-hover');
        if (!t) return;
        clearTimeout(hideTimer);
        clearTimeout(showTimer);
        showTimer = setTimeout(() => showFor(t), 250);
    });
    document.addEventListener('mouseout', (e) => {
        const t = e.target.closest('.user-hover');
        if (!t) return;
        clearTimeout(showTimer);
        hideTimer = setTimeout(hideCard, 200);
    });
    window.addEventListener('scroll', hideCard, true);
})();

// Live unread badges on the channel list. Increments the badge for a channel,
// creating/unhiding it if it was rendered hidden (count 0).
function bumpChannelUnreadBadge(channelId) {
    if (channelId === undefined || channelId === null) return;
    const id = String(channelId);
    let badge = document.querySelector('[data-unread-badge="' + id + '"]');
    if (!badge) {
        const item = document.querySelector('[data-channel-id="' + id + '"]');
        if (!item) return; // not on the channel list, or muted (no badge rendered)
        badge = document.createElement('span');
        badge.className = 'unread-badge';
        badge.setAttribute('data-unread-badge', id);
        badge.textContent = '0';
        (item.querySelector('a') || item).appendChild(badge);
    }
    const n = (parseInt(badge.textContent, 10) || 0) + 1;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.hidden = false;
}
window.bumpChannelUnreadBadge = bumpChannelUnreadBadge;

// Local-time rendering for <time class="local-time" datetime="ISO-8601 UTC">
// elements and for live WebSocket/JSON messages. The server sends UTC; the
// browser converts to the viewer's timezone: the profile timezone if one is
// set (data-user-timezone on <html>, or window.userTimezone), otherwise the
// browser's own timezone. Without JavaScript the server-rendered "… UTC"
// fallback text stays visible.
(function () {
    function viewerTimeZone() {
        if (window.userTimezone) return window.userTimezone;
        const attr = document.documentElement && document.documentElement.getAttribute('data-user-timezone');
        return attr || undefined;
    }

    // Parse server timestamps. Values without an offset are treated as UTC.
    function parseInstant(value) {
        if (value instanceof Date) return value;
        if (typeof value === 'number') return new Date(value);
        let s = String(value || '').trim();
        if (!s) return new Date(NaN);
        s = s.replace(' ', 'T');
        if (!/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) s += 'Z';
        return new Date(s);
    }

    function part(d, opts) {
        return new Intl.DateTimeFormat('en-US', Object.assign({ timeZone: viewerTimeZone() }, opts)).format(d);
    }

    function dayKeyIn(d) {
        return new Intl.DateTimeFormat('en-CA', {
            timeZone: viewerTimeZone(), year: 'numeric', month: '2-digit', day: '2-digit'
        }).format(d);
    }

    function timeOf(d) {
        return part(d, { hour: 'numeric', minute: '2-digit' });
    }

    // Formats:
    //   'time'     -> '12:41 PM'
    //   'smart'    -> '12:41 PM' today, 'Dec 16, 12:41 PM' this year,
    //                 'Dec 16, 2025, 12:41 PM' older (chat messages, bookmarks)
    //   'datetime' -> 'Dec 17, 2026, 12:41 PM'
    //   'date'     -> 'Dec 17, 2026'
    function formatLocalTimestamp(iso, format) {
        const d = parseInstant(iso);
        if (isNaN(d.getTime())) return { text: iso ? String(iso) : '', full: '', date: null };
        const time = timeOf(d);
        let text;
        if (format === 'time') {
            text = time;
        } else if (format === 'datetime') {
            text = part(d, { month: 'short', day: 'numeric', year: 'numeric' }) + ', ' + time;
        } else if (format === 'date') {
            text = part(d, { month: 'short', day: 'numeric', year: 'numeric' });
        } else {
            const now = new Date();
            if (dayKeyIn(d) === dayKeyIn(now)) {
                text = time;
            } else if (part(d, { year: 'numeric' }) === part(now, { year: 'numeric' })) {
                text = part(d, { month: 'short', day: 'numeric' }) + ', ' + time;
            } else {
                text = part(d, { month: 'short', day: 'numeric', year: 'numeric' }) + ', ' + time;
            }
        }
        const full = part(d, {
            weekday: 'long', month: 'long', day: 'numeric', year: 'numeric'
        }) + ' at ' + time;
        return { text: text, full: full, date: d };
    }

    // Rewrite every <time class="local-time"> under root (default: document).
    function formatLocalTimes(root) {
        const scope = root || document;
        const els = Array.from(scope.querySelectorAll('time.local-time[datetime]'));
        if (scope.matches && scope.matches('time.local-time[datetime]')) els.push(scope);
        els.forEach(function (el) {
            const iso = el.getAttribute('datetime');
            const out = formatLocalTimestamp(iso, el.getAttribute('data-time-format') || 'smart');
            if (!out.date) return;
            el.textContent = out.text;
            if (out.full) el.setAttribute('title', out.full);
            el.setAttribute('data-localized', '1');
        });
        // Day dividers group on data-day; recompute it in the viewer's timezone.
        const msgs = Array.from(scope.querySelectorAll('.message[data-day]'));
        msgs.forEach(function (m) {
            const t = m.querySelector('time.local-time[datetime]');
            if (!t) return;
            const d = parseInstant(t.getAttribute('datetime'));
            if (!isNaN(d.getTime())) m.setAttribute('data-day', dayKeyIn(d));
        });
        if (msgs.length && window.refreshDayDividers) window.refreshDayDividers();
        return els.length;
    }

    // Build a <time> element for a live message (same rendering as hydrated ones).
    function localTimeElement(iso, format, className) {
        const el = document.createElement('time');
        el.className = (className ? className + ' ' : '') + 'local-time';
        el.setAttribute('datetime', iso || '');
        el.setAttribute('data-time-format', format || 'smart');
        const out = formatLocalTimestamp(iso, format || 'smart');
        el.textContent = out.text;
        if (out.full) el.setAttribute('title', out.full);
        return el;
    }

    window.formatLocalTimestamp = formatLocalTimestamp;
    window.formatLocalTimes = formatLocalTimes;
    window.localTimeElement = localTimeElement;
    window.localDayKey = function (iso) {
        const d = parseInstant(iso);
        return isNaN(d.getTime()) ? '' : dayKeyIn(d);
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { formatLocalTimes(document); });
    } else {
        formatLocalTimes(document);
    }
})();
