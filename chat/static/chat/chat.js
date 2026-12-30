// chat.js - Real-time chat logic for Flack

function isImageFile(filename) {
    if (!filename) return false;
    const ext = filename.split('.').pop().toLowerCase();
    return ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg'].includes(ext);
}

// Escape text for safe insertion into innerHTML (toasts, etc.).
function escapeHtml(s) {
    const div = document.createElement('div');
    div.textContent = (s === undefined || s === null) ? '' : String(s);
    return div.innerHTML;
}

let markdownSanitizerHooksInstalled = false;
function installMarkdownSanitizerHooks() {
    if (markdownSanitizerHooksInstalled || typeof DOMPurify === 'undefined') return;
    markdownSanitizerHooksInstalled = true;
    DOMPurify.addHook('uponSanitizeAttribute', function (node, data) {
        if (data.attrName !== 'class') return;
        const tag = (node.tagName || '').toLowerCase();
        const kept = (tag === 'pre' || tag === 'code')
            ? String(data.attrValue || '').split(/\s+/).filter(c => /^language-[A-Za-z0-9_+-]+$/.test(c))
            : [];
        if (kept.length) {
            data.attrValue = kept.join(' ');
        } else {
            data.keepAttr = false;
        }
    });
    DOMPurify.addHook('afterSanitizeAttributes', function (node) {
        const tag = (node.tagName || '').toLowerCase();
        if (tag === 'a' || tag === 'area' || (node.hasAttribute && node.hasAttribute('target'))) {
            node.setAttribute('rel', 'noopener noreferrer');
        }
    });
}

function safeAttachmentUrl(value) {
    if (typeof value !== 'string' || !value) return null;
    try {
        const parsed = new URL(value, window.location.href);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return value;
    } catch (e) { /* invalid URL */ }
    return null;
}

function safePreviewImageUrl(value) {
    if (typeof value !== 'string' || !/^https?:\/\//i.test(value)) return null;
    try {
        const parsed = new URL(value);
        return (parsed.protocol === 'http:' || parsed.protocol === 'https:') ? parsed.href : null;
    } catch (e) {
        return null;
    }
}

function attachmentLink(name, url, css) {
    const link = document.createElement('a');
    if (url) link.setAttribute('href', url);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    if (css) link.style.cssText = css;
    link.textContent = '\u{1F4CE} ' + name;
    return link;
}

// Build an attachment with DOM APIs so names and URLs never become HTML.
function createAttachmentFragment(attachment, inThread) {
    const frag = document.createDocumentFragment();
    const name = attachment.name == null ? '' : String(attachment.name);
    const url = safeAttachmentUrl(attachment.url);
    if (!inThread) frag.appendChild(document.createElement('br'));
    if (isImageFile(name)) {
        const link = document.createElement('a');
        if (url) link.setAttribute('href', url);
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.className = 'message-image-link';
        link.setAttribute('data-lightbox', '');
        link.setAttribute('data-filename', name);
        if (!inThread) link.setAttribute('aria-label', 'View image ' + name);
        const img = document.createElement('img');
        if (url) img.setAttribute('src', url);
        img.alt = name;
        img.className = inThread ? 'message-image thread-message-image' : 'message-image';
        link.appendChild(img);
        frag.appendChild(link);
        if (!inThread) {
            frag.appendChild(document.createElement('br'));
            frag.appendChild(attachmentLink(name, url,
                'color: var(--primary-color); text-decoration: none; font-size: 0.9em; opacity: 0.8;'));
        }
    } else if (inThread) {
        frag.appendChild(attachmentLink(name, url, 'color: var(--primary-color); font-size:0.9em;'));
    } else {
        frag.appendChild(attachmentLink(name, url, 'color: var(--primary-color); text-decoration: none;'));
    }
    return frag;
}

function fillAttachmentPlaceholder(container, attachment, inThread) {
    if (!attachment) return;
    const slots = Array.from(container.querySelectorAll('[data-attachment-slot]'))
        .filter(el => !el.closest('.message-content'));
    const slot = slots[slots.length - 1];
    if (slot) slot.replaceWith(createAttachmentFragment(attachment, inThread));
}

function renderMarkdown(text) {
    if (!text) return '';
    marked.use({ breaks: true });
    const rawHtml = marked.parse(text);
    installMarkdownSanitizerHooks();
    const sanitized = DOMPurify.sanitize(rawHtml, {
        ADD_ATTR: ['target', 'class'],
        ALLOW_DATA_ATTR: false
    });

    // Apply syntax highlighting to code blocks if hljs is available
    const tempDiv = document.createElement('div');
    tempDiv.innerHTML = sanitized;

    if (typeof hljs !== 'undefined') {
        tempDiv.querySelectorAll('pre code').forEach((block) => {
            hljs.highlightElement(block);
        });
    }

    return tempDiv.innerHTML;
}

function checkMentions(messageContent, messageElement) {
    if (!messageContent || !window.currentUser) return;
    const escapedUser = String(window.currentUser).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const mentionRegex = new RegExp('@' + escapedUser + '\\b', 'i');
    if (mentionRegex.test(messageContent)) {
        messageElement.classList.add('mentioned-message');
    }
}

// Wrap the current selection in the message input with Markdown markers
// (e.g. **bold**). With no selection, inserts the markers and places the
// cursor between them so the user can type. Used by the formatting toolbar
// and Ctrl/Cmd+B / Ctrl/Cmd+I shortcuts.
window.applyFormat = function (prefix, suffix, inputId) {
    const input = document.getElementById(inputId || 'chat-message-input');
    if (!input) return;
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? input.value.length;
    const value = input.value;
    const selected = value.slice(start, end);
    input.value = value.slice(0, start) + prefix + selected + suffix + value.slice(end);
    const innerStart = start + prefix.length;
    input.focus();
    input.setSelectionRange(innerStart, innerStart + selected.length);
};

// Toggle muting notifications for the current channel.
window.toggleMute = function () {
    const btn = document.getElementById('mute-btn');
    const csrfEl = document.querySelector('#file-upload-form [name=csrfmiddlewaretoken]');
    fetch(`/chat/${window.channelId}/mute/`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfEl ? csrfEl.value : '' },
    })
        .then(r => r.json())
        .then(data => {
            if (typeof data.muted === 'undefined' || !btn) return;
            btn.innerHTML = data.muted ? '🔕 Muted' : '🔔 Mute';
            btn.title = data.muted ? 'Unmute this channel' : 'Mute notifications for this channel';
        })
        .catch(() => {});
};

// Transient error toast (e.g. message too long / rate limited). Ensures the
// notification container exists since it isn't in the page by default.
// Generic transient toast. `variant` adds a modifier class ('error' for the
// red error styling; omit for a neutral toast).
window.showChatToast = function (msg, variant) {
    let container = document.getElementById('notification-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'notification-container';
        document.body.appendChild(container);
    }
    const toast = document.createElement('div');
    toast.className = 'notification-toast' + (variant === 'error' ? ' status-alert-error' : '');
    toast.textContent = msg;
    toast.addEventListener('click', () => toast.remove());
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
};

window.showChatError = function (msg) {
    window.showChatToast(msg, 'error');
};

// @mention autocomplete: typing "@" + a partial name shows a filterable
// dropdown; Up/Down to move, Enter/Tab/click to insert "@username ".
function initMentionAutocomplete() {
    const input = document.getElementById('chat-message-input');
    const box = document.getElementById('mention-box');
    const dataEl = document.getElementById('mention-users-data');
    if (!input || !box || !dataEl) return;

    let users = [];
    try { users = JSON.parse(dataEl.textContent) || []; } catch (e) { users = []; }

    let matches = [], active = 0, open = false, atIndex = -1;

    const esc = (s) => { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; };

    function close() { open = false; box.style.display = 'none'; box.innerHTML = ''; matches = []; atIndex = -1; }

    function render() {
        box.innerHTML = matches.map((u, i) =>
            `<div class="mention-item${i === active ? ' active' : ''}" data-idx="${i}">` +
            `<span class="mention-avatar">${esc((u[0] || '?').toUpperCase())}</span>${esc(u)}</div>`
        ).join('');
        box.style.display = 'block';
        const act = box.querySelector('.mention-item.active');
        if (act) act.scrollIntoView({ block: 'nearest' });
    }

    function update() {
        const pos = input.selectionStart;
        const before = input.value.slice(0, pos);
        const m = /(^|\s)@(\w*)$/.exec(before);
        if (!m) { if (open) close(); return; }
        const query = m[2].toLowerCase();
        atIndex = pos - m[2].length - 1; // position of '@'
        matches = users.filter(u => u.toLowerCase().includes(query)).slice(0, 8);
        if (!matches.length) { close(); return; }
        active = 0; open = true; render();
    }

    function choose() {
        if (!open || !matches[active]) return;
        const pos = input.selectionStart;
        const value = input.value;
        const head = value.slice(0, atIndex) + '@' + matches[active] + ' ';
        input.value = head + value.slice(pos);
        const caret = head.length;
        input.focus();
        input.setSelectionRange(caret, caret);
        close();
    }

    input.addEventListener('input', update);
    input.addEventListener('keydown', function (e) {
        if (!open) return;
        if (e.key === 'ArrowDown') { e.preventDefault(); active = (active + 1) % matches.length; render(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); active = (active - 1 + matches.length) % matches.length; render(); }
        else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); if (e.key === 'Enter') window._suppressEnterSend = true; choose(); }
        else if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
    box.addEventListener('mousedown', function (e) {
        const item = e.target.closest('.mention-item');
        if (!item) return;
        e.preventDefault();
        active = parseInt(item.dataset.idx, 10);
        choose();
    });
    input.addEventListener('blur', () => setTimeout(close, 150));
}
window.initMentionAutocomplete = initMentionAutocomplete;

// Slash-command autocomplete: typing "/" at the start of the message shows a
// filterable list of commands; Up/Down to move, Enter/Tab/click to insert.
function initCommandAutocomplete() {
    const input = document.getElementById('chat-message-input');
    const box = document.getElementById('command-box');
    const dataEl = document.getElementById('slash-commands-data');
    if (!input || !box || !dataEl) return;

    let cmds = [];
    try { cmds = JSON.parse(dataEl.textContent) || []; } catch (e) { cmds = []; }

    let matches = [], active = 0, open = false;
    const esc = (s) => { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; };

    function close() { open = false; box.style.display = 'none'; box.innerHTML = ''; matches = []; }

    function render() {
        box.innerHTML = matches.map((c, i) =>
            `<div class="mention-item${i === active ? ' active' : ''}" data-idx="${i}" style="display:block;">` +
            `<strong>/${esc(c.name)}</strong> ` +
            `<span style="color:var(--text-soft); font-size:0.85em;">${esc(c.description)}</span></div>`
        ).join('');
        box.style.display = 'block';
        const act = box.querySelector('.mention-item.active');
        if (act) act.scrollIntoView({ block: 'nearest' });
    }

    function update() {
        const pos = input.selectionStart;
        const before = input.value.slice(0, pos);
        const m = /^\/(\w*)$/.exec(before); // "/" at the very start, still typing the name
        if (!m) { if (open) close(); return; }
        const q = m[1].toLowerCase();
        matches = cmds.filter(c => c.name.toLowerCase().startsWith(q)).slice(0, 8);
        if (!matches.length) { close(); return; }
        active = 0; open = true; render();
    }

    function choose() {
        if (!open || !matches[active]) return;
        const pos = input.selectionStart;
        const head = '/' + matches[active].name + ' ';
        input.value = head + input.value.slice(pos);
        input.focus();
        input.setSelectionRange(head.length, head.length);
        close();
    }

    input.addEventListener('input', update);
    input.addEventListener('keydown', function (e) {
        if (!open) return;
        if (e.key === 'ArrowDown') { e.preventDefault(); active = (active + 1) % matches.length; render(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); active = (active - 1 + matches.length) % matches.length; render(); }
        else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); if (e.key === 'Enter') window._suppressEnterSend = true; choose(); }
        else if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
    box.addEventListener('mousedown', function (e) {
        const item = e.target.closest('.mention-item');
        if (!item) return;
        e.preventDefault();
        active = parseInt(item.dataset.idx, 10);
        choose();
    });
    input.addEventListener('blur', () => setTimeout(close, 150));
}
window.initCommandAutocomplete = initCommandAutocomplete;

// Fetch the previous page of history and prepend it, preserving scroll
// position. Returns true if older messages still remain. Shared by the
// scroll-up handler and the deep-link "jump to message" seeker.
let _historyLoading = false;
async function loadOlderMessages() {
    const chatLog = document.getElementById('chat-log');
    if (!chatLog) return false;
    if (_historyLoading || chatLog.dataset.hasOlder !== '1') {
        return chatLog.dataset.hasOlder === '1';
    }
    const before = chatLog.dataset.oldestId;
    if (!before) return false;
    const indicator = document.getElementById('load-older-indicator');
    _historyLoading = true;
    if (indicator) indicator.style.display = 'block';
    try {
        const res = await fetch(`/chat/${window.channelId}/older/?before=${encodeURIComponent(before)}`);
        if (!res.ok) throw new Error('failed');
        const data = await res.json();
        // Anchor scroll so the view doesn't jump when we prepend.
        const prevHeight = chatLog.scrollHeight;
        const prevTop = chatLog.scrollTop;
        const tmp = document.createElement('div');
        tmp.innerHTML = data.html;
        const frag = document.createDocumentFragment();
        while (tmp.firstChild) frag.appendChild(tmp.firstChild);
        chatLog.insertBefore(frag, indicator ? indicator.nextSibling : chatLog.firstChild);
        // Lift any newly-loaded pinned messages into the sticky zone.
        if (window.initPinnedZone) window.initPinnedZone();
        // Older history is server-rendered with UTC fallbacks; localize it.
        if (window.formatLocalTimes) window.formatLocalTimes(chatLog);
        refreshDayDividers();
        chatLog.dataset.hasOlder = data.has_older ? '1' : '0';
        if (data.oldest_id) chatLog.dataset.oldestId = String(data.oldest_id);
        chatLog.scrollTop = prevTop + (chatLog.scrollHeight - prevHeight);
        if (window.flackChatScroll) window.flackChatScroll.afterPrepend();
        return chatLog.dataset.hasOlder === '1';
    } catch (e) {
        // Leave hasOlder set so scrolling up again retries.
        return false;
    } finally {
        _historyLoading = false;
        if (indicator) indicator.style.display = 'none';
    }
}
window.loadOlderMessages = loadOlderMessages;

// Infinite scroll-up: when the user nears the top of the chat log, fetch the
// previous page of messages and prepend them.
function initLazyHistory() {
    const chatLog = document.getElementById('chat-log');
    if (!chatLog) return;
    chatLog.addEventListener('scroll', function () {
        if (chatLog.scrollTop <= 60) loadOlderMessages();
    });
}
window.initLazyHistory = initLazyHistory;

// Reliable auto-scroll (scroll.js): land at the latest message on open, stay
// pinned while images/attachments load, don't fight a reader who scrolled up,
// and offer "Jump to latest" when new messages arrive while reading history.
function initChatScroll(chatLogEl) {
    if (!chatLogEl) return;
    const deepLink = /^#message-\d+$/.test(window.location.hash || '');
    if (!window.FlackScroll) {
        if (!deepLink) chatLogEl.scrollTop = chatLogEl.scrollHeight;
        return;
    }
    let jump = document.getElementById('jump-to-latest');
    if (!jump) {
        jump = document.createElement('button');
        jump.type = 'button';
        jump.id = 'jump-to-latest';
        jump.className = 'jump-to-latest';
        jump.hidden = true;
        jump.textContent = '\u2193 Jump to latest';
        // Anchor inside the log's positioning wrapper so it floats just above
        // the composer; fall back to the log's parent.
        const host = chatLogEl.parentNode;
        if (host && host.classList) host.classList.add('chat-log-host');
        (host || document.body).appendChild(jump);
    }
    const ctl = window.FlackScroll.createController({ log: chatLogEl, jumpButton: jump, win: window });
    window.flackChatScroll = ctl;
    ctl.attach();
    if (deepLink) ctl.releasePin();
    else ctl.pin();
}
window.initChatScroll = initChatScroll;

// If the URL targets a specific message (#message-<id>), load older history
// until that message is in the DOM, then center and briefly highlight it. This
// is what makes bookmark, copy-link, and search-result links land on messages
// that are outside the initially-rendered page. Bounded so a very deep target
// can't loop forever; thread replies (not in the main log) simply no-op.
async function jumpToMessageFromHash() {
    const match = (window.location.hash || '').match(/^#message-(\d+)$/);
    if (!match) return;
    const targetId = `message-${match[1]}`;
    let el = document.getElementById(targetId);
    let guard = 0;
    while (!el && guard < 40) {
        const more = await loadOlderMessages();
        el = document.getElementById(targetId);
        if (el || !more) break;
        guard++;
    }
    if (el) {
        el.scrollIntoView({ block: 'center' });
        el.classList.remove('message-flash');
        // Reflow so re-adding the class restarts the animation on repeat jumps.
        void el.offsetWidth;
        el.classList.add('message-flash');
        setTimeout(() => el.classList.remove('message-flash'), 2200);
    }
}
window.jumpToMessageFromHash = jumpToMessageFromHash;

function handleCommandResponse(data) {
    // Handle special /clear command
    if (data.clear_chat) {
        const chatLog = document.querySelector('#chat-log');
        if (chatLog) {
            chatLog.innerHTML = '';
        }
        return;
    }

    // Display ephemeral command response
    const chatLog = document.querySelector('#chat-log');
    if (!chatLog) return;

    const responseElement = document.createElement('div');
    responseElement.className = 'command-response';
    responseElement.style.cssText = `
        padding: 10px 15px;
        margin: 5px 0;
        border-radius: 6px;
        background: ${data.success ? 'rgba(76, 175, 80, 0.15)' : 'rgba(244, 67, 54, 0.15)'};
        border-left: 3px solid ${data.success ? 'var(--success-color)' : 'var(--error-color)'};
        color: var(--text-main);
        font-size: 0.95em;
    `;

    const commandBadge = document.createElement('span');
    commandBadge.style.cssText = 'background: rgba(255,255,255,0.1); padding: 2px 6px; border-radius: 3px; font-family: monospace; font-size: 0.85em; margin-right: 8px;';
    commandBadge.textContent = data.command == null ? '' : String(data.command);
    const commandBody = document.createElement('template');
    commandBody.innerHTML = renderMarkdown(typeof data.message === 'string' ? data.message : '');
    responseElement.replaceChildren(commandBadge, commandBody.content);
    chatLog.appendChild(responseElement);
    chatLog.scrollTop = chatLog.scrollHeight;

    // Auto-fade ephemeral messages after 10 seconds (except /help which stays)
    if (data.ephemeral && data.command !== '/help') {
        setTimeout(() => {
            responseElement.style.transition = 'opacity 0.5s';
            responseElement.style.opacity = '0';
            setTimeout(() => responseElement.remove(), 500);
        }, 10000);
    }
}

// The viewer's preferred timezone (IANA name) or undefined to use the browser's.
function viewerTz() {
    return window.userTimezone || undefined;
}

// Escape an ISO timestamp for use inside an HTML attribute.
function escapeAttr(s) {
    return String(s === undefined || s === null ? '' : s)
        .replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// Compact label + full tooltip for a live message, from the shared
// local-time formatter in global.js (same output as hydrated <time> elements).
function liveTime(value) {
    if (window.formatLocalTimestamp) {
        if (!value) return { short: 'Just now', full: '' };
        const out = window.formatLocalTimestamp(value, 'smart');
        return { short: out.text, full: out.full };
    }
    return formatMessageTime(value);
}

// YYYY-MM-DD for a timestamp in the viewer's timezone. Mirrors the server-side
// `day_key` filter and is the key the date dividers group on.
function dayKey(value) {
    const d = (value instanceof Date) ? value : new Date(value);
    if (isNaN(d.getTime())) return '';
    // en-CA renders ISO-style YYYY-MM-DD.
    return new Intl.DateTimeFormat('en-CA', {
        timeZone: viewerTz(), year: 'numeric', month: '2-digit', day: '2-digit'
    }).format(d);
}

// Friendly label for a YYYY-MM-DD key: "Today" / "Yesterday" / "Monday, June 9".
function dayLabel(key) {
    if (!key) return '';
    const todayKey = dayKey(new Date());
    const yest = new Date();
    yest.setDate(yest.getDate() - 1);
    const yesterdayKey = dayKey(yest);
    if (key === todayKey) return 'Today';
    if (key === yesterdayKey) return 'Yesterday';
    const [y, m, dd] = key.split('-').map(Number);
    const dt = new Date(y, m - 1, dd);
    const opts = { weekday: 'long', month: 'long', day: 'numeric' };
    if (y !== new Date().getFullYear()) opts.year = 'numeric';
    return dt.toLocaleDateString([], opts);
}

// Rebuild the "Today / Yesterday / <date>" dividers in the main chat log from
// each message's data-day attribute. Idempotent: clears old dividers first, so
// it's safe to call after initial render, prepending older history, or a new
// live message. Pinned messages live in #pinned-zone (not direct children) and
// are correctly ignored.
function refreshDayDividers() {
    const log = document.getElementById('chat-log');
    if (!log) return;
    log.querySelectorAll(':scope > .day-divider').forEach(e => e.remove());
    let prevDay = null;
    log.querySelectorAll(':scope > .message[data-day]').forEach(msg => {
        const day = msg.getAttribute('data-day');
        if (day && day !== prevDay) {
            const div = document.createElement('div');
            div.className = 'day-divider';
            div.innerHTML = `<span>${dayLabel(day)}</span>`;
            log.insertBefore(div, msg);
            prevDay = day;
        }
    });
}
window.refreshDayDividers = refreshDayDividers;

// Format a message timestamp into a compact label plus a full tooltip.
// Mirrors the server-side `msg_time` / `msg_time_full` template filters.
function formatMessageTime(value) {
    if (!value) return { short: 'Just now', full: '' };
    const d = new Date(value);
    if (isNaN(d.getTime())) return { short: value, full: value };
    const tz = viewerTz();
    const now = new Date();
    const time = d.toLocaleTimeString([], { timeZone: tz, hour: 'numeric', minute: '2-digit' });
    let short;
    if (dayKey(d) === dayKey(now)) {
        short = time;
    } else if (d.getFullYear() === now.getFullYear()) {
        short = d.toLocaleDateString([], { timeZone: tz, month: 'short', day: 'numeric' }) + ', ' + time;
    } else {
        short = d.toLocaleDateString([], { timeZone: tz, month: 'short', day: 'numeric', year: 'numeric' }) + ', ' + time;
    }
    const full = d.toLocaleString([], {
        timeZone: tz, weekday: 'long', year: 'numeric', month: 'long', day: 'numeric',
        hour: 'numeric', minute: '2-digit'
    });
    return { short, full };
}

function createMessageElement(data) {
    const chatLog = document.querySelector('#chat-log');
    if (!chatLog) return;
    // Decide before appending: afterwards the new message itself pushes the
    // bottom further away.
    const scrollCtl = window.flackChatScroll;
    const wasNearBottom = scrollCtl ? (scrollCtl.isPinned() || scrollCtl.nearBottom()) : true;
    const ts = liveTime(data.timestamp);

    const messageElement = document.createElement('div');
    messageElement.className = 'message';
    if (data.is_pinned) {
        messageElement.classList.add('pinned-message');
    }
    messageElement.id = `message-${data.id}`;
    messageElement.setAttribute('data-day', dayKey(data.timestamp));

    checkMentions(data.message, messageElement);

    // Pinning is channel-wide and restricted to moderators (staff/superuser).
    const pinButton = window.isMod
        ? `<button data-action="pin" data-message-id="${data.id}" id="pin-btn-${data.id}" style="background:none; border:none; color:var(--text-soft); cursor:pointer;" title="Pin Message">📌</button>`
        : '';
    let buttons = `
        <button data-action="reaction-picker" data-message-id="${data.id}" style="background:none; border:none; color:var(--text-soft); cursor:pointer;" title="Add Reaction">☺+</button>
        <button data-action="open-thread" data-message-id="${data.id}" style="background:none; border:none; color:var(--text-soft); cursor:pointer;" title="Reply in Thread">
            💬 <span id="thread-count-${data.id}" style="font-size: 0.8em; margin-left: 2px;"></span>
        </button>
        ${pinButton}
        <button data-action="bookmark" data-message-id="${data.id}" id="bookmark-btn-${data.id}" style="background:none; border:none; color:var(--text-soft); cursor:pointer;" title="Bookmark">🔖</button>
        <button data-action="copy-link" data-message-id="${data.id}" style="background:none; border:none; color:var(--text-soft); cursor:pointer;" title="Copy link to message">🔗</button>
    `;

    if (data.user === window.currentUser) {
        buttons += `
            <button data-action="edit" data-message-id="${data.id}" style="background:none; border:none; color:var(--primary-color); cursor:pointer;" title="Edit Message">✎</button>
        `;
    }
    if (data.user === window.currentUser || window.isSuperuser) {
        buttons += `
            <button data-action="delete" data-message-id="${data.id}" style="background:none; border:none; color:var(--error-color); cursor:pointer;" title="Delete Message">✖</button>
        `;
    }

    const actions = `<div class="message-actions" style="margin-left: 10px; opacity: 0.5;">${buttons}</div>`;

    let contentHtml = `
        <div style="display:flex; justify-content:space-between; width:100%;">
            <div style="flex-grow: 1; margin-right: 15px; min-width: 0;">
                <strong class="message-meta">
                    <span class="presence-dot-small status-online" data-user-id="${escapeAttr(data.user_id)}"></span>
                    <span class="user-hover" data-user-id="${escapeAttr(data.user_id)}"></span>
                    ${data.is_superuser ? '<span class="badge badge-admin" title="Administrator">ADMIN</span>' : ''}
                    ${!data.is_superuser && data.is_staff ? '<span class="badge badge-mod" title="Moderator">MOD</span>' : ''}
                    <time class="message-time local-time" datetime="${escapeAttr(data.timestamp)}" data-time-format="smart" title="${ts.full}" style="font-size:0.75em; color:var(--text-soft); font-weight:normal; cursor:default;">${ts.short}</time>
                <span class="message-content">${renderMarkdown(data.message)}</span>
                <div class="reactions-container" id="reactions-${data.id}" style="margin-top: 5px; display: flex; gap: 5px; flex-wrap: wrap;"></div>
    `;

    if (data.attachment) {
        contentHtml += '<span data-attachment-slot></span>';
    }

    contentHtml += `</div>${actions}</div>`;

    messageElement.innerHTML = contentHtml;
    const userSpan = messageElement.querySelector('.message-meta .user-hover');
    if (userSpan) userSpan.textContent = data.user == null ? '' : String(data.user);
    fillAttachmentPlaceholder(messageElement, data.attachment, false);
    chatLog.appendChild(messageElement);
    refreshDayDividers();
    if (scrollCtl) {
        const self = (data.user_id !== undefined && data.user_id !== null)
            ? String(data.user_id) === String(window.currentUserId)
            : data.user === window.currentUser;
        // Follow the conversation if near the bottom or if we sent it;
        // otherwise leave the reader where they are and offer "Jump to latest".
        if (wasNearBottom || self) scrollCtl.pin();
        else scrollCtl.onNewMessage({ self: false });
    } else {
        chatLog.scrollTop = chatLog.scrollHeight;
    }
}

// "(edited)" tag; tooltip shows when the edit happened (local time).
function makeEditedTag(editedAt) {
    const span = document.createElement('span');
    span.className = 'edited-tag';
    span.textContent = ' (edited)';
    if (editedAt && window.formatLocalTimestamp) {
        const full = window.formatLocalTimestamp(editedAt, 'datetime').full;
        if (full) span.title = 'Edited ' + full;
    }
    return span;
}

window.editMessage = function (id) {
    const messageNode = document.querySelector(`#message-${id} .message-content`);
    if (!messageNode) return;
    const msgWrapper = messageNode.parentNode;

    if (msgWrapper.querySelector('.edit-form')) return;

    const currentText = messageNode.innerText;
    messageNode.style.display = 'none';

    const form = document.createElement('div');
    form.className = 'edit-form';
    form.innerHTML = `
        <textarea id="edit-input-${id}" class="edit-input" rows="3" aria-label="Edit message"></textarea>
        <div class="edit-actions">
            <button type="button" class="edit-save" data-edit-save="${id}">Save</button>
            <button type="button" class="edit-cancel" data-edit-cancel="${id}">Cancel</button>
            <span class="edit-hint">Enter to save · Esc to cancel</span>
        </div>
        <p class="edit-error" role="alert" hidden></p>
    `;
    form.querySelector('[data-edit-save]').addEventListener('click', () => saveEdit(id));
    form.querySelector('[data-edit-cancel]').addEventListener('click', () => cancelEdit(id));

    msgWrapper.insertBefore(form, messageNode.nextSibling);

    const input = form.querySelector('textarea');
    input.value = currentText;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);

    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            saveEdit(id);
        }
        if (e.key === 'Escape') {
            cancelEdit(id);
        }
    });
};

window.cancelEdit = function (id) {
    const messageNode = document.querySelector(`#message-${id} .message-content`);
    if (!messageNode) return;
    const msgWrapper = messageNode.parentNode;
    const form = msgWrapper.querySelector('.edit-form');

    if (form) form.remove();
    messageNode.style.display = '';
    const editBtn = document.querySelector(`#message-${id} [title="Edit Message"]`);
    if (editBtn) editBtn.focus();
};

window.saveEdit = function (id) {
    const input = document.querySelector(`#edit-input-${id}`);
    if (!input) return;

    const newText = input.value;
    const form = input.closest('.edit-form');
    const showErr = (msg) => {
        const err = form && form.querySelector('.edit-error');
        if (err) { err.textContent = msg; err.hidden = false; }
    };
    if (!newText.trim()) { showErr('Message cannot be empty.'); input.focus(); return; }
    if (!(window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN)) {
        showErr('Connection lost. Reconnecting...');
        return;
    }
    window.chatSocket.send(JSON.stringify({
        'command': 'edit_message',
        'message_id': id,
        'message': newText
    }));
    // The server broadcasts message_updated to everyone in the channel
    // (including this client), which re-renders the markdown and adds (edited).
    window._pendingEditId = id;
    cancelEdit(id);
};

window.deleteMessage = function (id) {
    if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
        window.chatSocket.send(JSON.stringify({
            'command': 'delete_message',
            'message_id': id
        }));
    }
};

// Copy a permalink to a specific message. The #message-<id> anchor is already
// used for notification deep-links, so this just exposes it to the user.
window.copyMessageLink = function (id) {
    const url = `${window.location.origin}/chat/${window.channelId}/#message-${id}`;
    const done = () => window.showChatToast('Link copied to clipboard');
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(url).then(done).catch(() => fallbackCopy(url, done));
    } else {
        fallbackCopy(url, done);
    }
};

function fallbackCopy(text, done) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); done(); } catch (e) { /* ignore */ }
    document.body.removeChild(ta);
}

let currentReactMsgId = null;

window.toggleReactionPicker = function (event, msgId) {
    event.stopPropagation();
    currentReactMsgId = msgId;
    const popover = document.querySelector('#emoji-picker-popover');
    if (popover) {
        popover.style.display = 'block';
    }
};

window.addReaction = function (msgId, emoji) {
    if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
        window.chatSocket.send(JSON.stringify({
            'command': 'add_reaction',
            'message_id': msgId,
            'emoji': emoji
        }));
    }
};

window.removeReaction = function (msgId, emoji) {
    if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
        window.chatSocket.send(JSON.stringify({
            'command': 'remove_reaction',
            'message_id': msgId,
            'emoji': emoji
        }));
    }
};

window.handleReactionClick = function (msgId, emoji) {
    const container = document.getElementById('reactions-' + msgId);
    const badge = container && Array.from(container.children).find(el => el.dataset.emoji === emoji);
    if (badge && badge.classList.contains('user-reacted')) {
        window.removeReaction(msgId, emoji);
    } else {
        window.addReaction(msgId, emoji);
    }
};

window.updateReactionUI = function (msgId, emoji, action, userId) {
    const container = document.getElementById(`reactions-${msgId}`);
    if (!container) return;

    let badge = Array.from(container.children).find(el => el.dataset.emoji === emoji);
    const isCurrentUser = (userId === window.currentUserId);

    if (action === 'add') {
        if (badge) {
            let countSpan = badge.querySelector('.count');
            let count = parseInt(countSpan.innerText);
            countSpan.innerText = count + 1;
            if (isCurrentUser) {
                badge.classList.add('user-reacted');
                badge.style.borderColor = "var(--primary-color)";
            }
        } else {
            badge = document.createElement('span');
            badge.className = `reaction-badge ${isCurrentUser ? 'user-reacted' : ''}`;
            badge.dataset.emoji = emoji;
            badge.style.cssText = "background: rgba(255,255,255,0.1); border-radius: 12px; padding: 2px 6px; font-size: 0.8em; cursor: pointer; border: 1px solid transparent; display: flex; align-items: center; gap: 4px;";
            if (isCurrentUser) badge.style.borderColor = "var(--primary-color)";

            const countSpan = document.createElement('span');
            countSpan.className = 'count';
            countSpan.textContent = '1';
            badge.replaceChildren(document.createTextNode(String(emoji)), countSpan);
            container.appendChild(badge);
        }
    } else if (action === 'remove') {
        if (badge) {
            let countSpan = badge.querySelector('.count');
            let count = parseInt(countSpan.innerText);
            if (count > 1) {
                countSpan.innerText = count - 1;
                if (isCurrentUser) {
                    badge.classList.remove('user-reacted');
                    badge.style.borderColor = "transparent";
                }
            } else {
                badge.remove();
            }
        }
    }
};

// Ensure we don't redefine and lose state if loaded twice
if (window.chatJsLoaded) {
    console.warn("chat.js loaded twice, skipping.");
} else {
    window.chatJsLoaded = true;

    document.addEventListener('click', function (event) {
        const target = event.target;
        if (!target || typeof target.closest !== 'function') return;
        const badge = target.closest('.reactions-container .reaction-badge');
        if (!badge || badge.dataset.emoji === undefined) return;
        const container = badge.closest('.reactions-container');
        const match = /^reactions-([0-9]+)$/.exec(container.id);
        if (!match) return;
        const msgId = Number(match[1]);
        const emoji = badge.dataset.emoji;
        if (badge.classList.contains('user-reacted')) {
            window.removeReaction(msgId, emoji);
        } else {
            window.addReaction(msgId, emoji);
        }
    });

    // Chat-room socket with auto-reconnect (reconnect.js): capped exponential
    // backoff + jitter, no retry after auth close / logout / navigation away,
    // immediate retry on "online" / tab visible, delayed "Reconnecting…"
    // banner, and presence re-sync on reconnect (server sends a
    // presence_snapshot right after accepting the socket).
    let chatHeartbeat = null;
    function stopChatHeartbeat() {
        if (chatHeartbeat) { clearInterval(chatHeartbeat); chatHeartbeat = null; }
        window._chatHeartbeat = null;
    }
    function sendChatHeartbeat() {
        if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
            try { window.chatSocket.send(JSON.stringify({ command: 'heartbeat' })); } catch (err) { /* ignore */ }
        }
    }

    // Background/occluded tabs throttle setInterval (Chrome can stretch it to
    // about 60s), so refresh presence immediately when the tab becomes visible
    // or focused again instead of waiting for the next interval tick.
    let chatHeartbeatWakeupsBound = false;
    function bindChatHeartbeatWakeups() {
        if (chatHeartbeatWakeupsBound) return;
        chatHeartbeatWakeupsBound = true;
        document.addEventListener('visibilitychange', function () {
            if (!document.hidden) sendChatHeartbeat();
        });
        window.addEventListener('focus', sendChatHeartbeat);
        window.addEventListener('pageshow', sendChatHeartbeat);
    }

    window.connectWebSocket = function (passedChannelId) {
        const chanId = passedChannelId || window.channelId;
        if (!chanId) {
            console.error("connectWebSocket: channelId is missing!");
            const debugEl = document.getElementById('debug-socket-status');
            if (debugEl) debugEl.innerText = "ERR: NO CHAN ID";
            return;
        }
        if (window.flackChatReconnect) {
            // Already managed: retry now if we're disconnected.
            if (!window.flackChatReconnect.isOpen()) window.flackChatReconnect.retryNow();
            return;
        }
        if (window.chatSocket && (window.chatSocket.readyState === WebSocket.OPEN || window.chatSocket.readyState === WebSocket.CONNECTING)) {
            console.log("WebSocket already active. Skipping connect.");
            return;
        }
        const protocol = (window.location.protocol === 'https:' ? 'wss://' : 'ws://');
        const url = protocol + window.location.host + '/ws/chat/' + window.channelId + '/';
        console.log("Attempting WebSocket Connection to:", url);

        if (!window.FlackReconnect) {
            window.chatSocket = new WebSocket(url);
            window.chatSocket.onmessage = handleChatMessage;
            return;
        }
        const banner = window.FlackReconnect.createBanner(document);
        const rc = window.FlackReconnect.createReconnector({
            connect: function () {
                window.chatSocket = new WebSocket(url);
                return window.chatSocket;
            },
            banner: banner,
            checkSession: window.FlackReconnect.sessionChecker(window),
            onOpen: function (sock, info) {
                console.log(info.reconnected ? "Chat socket reconnected" : "Chat socket connected");
                // Heartbeat to keep presence accurate; a dropped socket stops
                // heartbeating and is reaped server-side instead of lingering online.
                // Exactly one interval, even across reconnects.
                stopChatHeartbeat();
                sendChatHeartbeat();
                // Presence re-sync after (re)connect.
                try { sock.send(JSON.stringify({ command: 'presence_sync' })); } catch (e) { /* ignore */ }
                chatHeartbeat = setInterval(sendChatHeartbeat, 20000);
                window._chatHeartbeat = chatHeartbeat;
                bindChatHeartbeatWakeups();
            },
            onMessage: function (e) { handleChatMessage(e); },
            onDown: function () {
                stopChatHeartbeat();
                const statusEl = document.getElementById('debug-socket-status');
                if (statusEl) statusEl.innerText = 'Disconnected (Retrying...)';
            },
            onStop: function () { stopChatHeartbeat(); }
        });
        window.flackChatReconnect = rc;
        window.FlackReconnect.bindLogoutForms(document, function () { rc.stop(false); });
        rc.start();
    };

    function handleChatMessage(e) {

            let data;
            try {
                data = JSON.parse(e.data);
            } catch (err) {
                console.error("Failed to parse WebSocket message:", e.data, err);
                return;
            }

            try {
                if (data.type === 'command_response') {
                    handleCommandResponse(data);
                    return;
                } else if (data.type === 'error') {
                    window.showChatError(data.error || 'Something went wrong.');
                    return;
                } else if (data.type === 'message_updated') {
                    if (data.link_preview) {
                        window.appendLinkPreview(data.id, data.link_preview);
                    }
                    // Update main chat message
                    const msgEl = document.querySelector(`#message-${data.id} .message-content`);
                    const metaEl = document.querySelector(`#message-${data.id} .message-meta`);
                    if (msgEl && data.message) msgEl.innerHTML = renderMarkdown(data.message);
                    if (metaEl && !metaEl.innerText.includes('(edited)')) {
                        metaEl.appendChild(makeEditedTag(data.edited_at));
                    }
                    const threadMetaEl = document.querySelector(`#thread-message-${data.id} .thread-message-meta`);
                    if (data.message && threadMetaEl && !threadMetaEl.textContent.includes('(edited)')) {
                        threadMetaEl.appendChild(makeEditedTag(data.edited_at));
                    }
                    // Update thread message if it exists
                    const threadMsgEl = document.querySelector(`#thread-message-${data.id} .message-content`);
                    if (threadMsgEl && data.message) {
                        threadMsgEl.innerHTML = renderMarkdown(data.message);
                    }
                } else if (data.type === 'message_deleted') {
                    const el = document.querySelector(`#message-${data.id}`);
                    if (el) el.remove();
                    // Drop the sticky "Pinned" header if its last message is gone.
                    const pinZone = document.getElementById('pinned-zone');
                    if (pinZone) pinZone.classList.toggle('has-pins', !!pinZone.querySelector('.message'));

                    // Handle thread message deletion
                    const threadEl = document.getElementById(`thread-message-${data.id}`);
                    if (threadEl) threadEl.remove();
                    if (window.updateThreadEmptyState) window.updateThreadEmptyState();

                    // Update thread count if applicable
                    if (data.parent_id) {
                        const parentCountSpan = document.getElementById(`thread-count-${data.parent_id}`);
                        if (parentCountSpan) {
                            let count = parseInt(parentCountSpan.innerText) || 0;
                            if (count > 0) count--;
                            parentCountSpan.innerText = count > 0 ? count : '';
                            parentCountSpan.parentNode.style.color = count > 0 ? 'var(--primary-color)' : 'var(--text-soft)';
                        }
                    }
                } else if (data.type === 'reaction_update') {
                    window.updateReactionUI(data.id, data.emoji, data.action, data.user_id);
                } else if (data.parent_id) {
                    if (window.currentThreadId && window.currentThreadId == data.parent_id) {
                        window.appendThreadMessage(data);
                    }
                    const parentCountSpan = document.getElementById(`thread-count-${data.parent_id}`);
                    if (parentCountSpan) {
                        let count = parseInt(parentCountSpan.innerText) || 0;
                        count++;
                        parentCountSpan.innerText = count;
                        parentCountSpan.parentNode.style.color = 'var(--primary-color)';
                    }
                } else if (data.type === 'message_pinned') {
                    window.handlePinUpdate(data.id, data.is_pinned);
                } else if (data.type === 'bookmark_update') {
                    window.handleBookmarkUpdate(data.id, data.is_bookmarked);
                } else if (data.type === 'notification') {
                    // Shared handler (global.js): skips the notification only
                    // while this exact channel is open in a visible tab, and
                    // shows each message at most once.
                    window.handleFlackNotification(data);
                } else if (data.type === 'channel_activity') {
                    // New message elsewhere: bump the "Back to Channels" badge.
                    // No sound/toast here; those stay with 'notification'.
                    bumpBackUnreadBadge(data.channel_id);
                    return;
                } else if (data.type === 'user_typing') {
                    window.handleTyping(data.user);
                } else if (data.type === 'user_status') {
                    window.updateUserStatus(data.user_id, data.status);
                    return;
                } else if (data.type === 'presence_snapshot') {
                    // Sent right after (re)connect so presence dots are correct
                    // again after e.g. a server restart.
                    if (window.applyPresenceSnapshot) window.applyPresenceSnapshot(data.online_user_ids);
                    return;
                } else if (data.type === 'channel_deleted') {
                    // If we're in the deleted channel, redirect to channel list
                    if (data.channel_id == window.channelId) {
                        alert('This conversation has been deleted by ' + data.deleted_by);
                        window.location.href = '/';
                    }
                    return;
                } else {
                    // New Message or Chat Message
                    // createMessageElement handles scrolling / "Jump to latest".
                    createMessageElement(data);
                }
            } catch (err) {
                console.error("Error processing WebSocket message:", data, err);
            }
        };

    window.updateUserStatus = function (userId, status) {
        const isOnline = (status === 'online');
        // Select all status dots for this user (both sidebar/header and messages)
        const elements = document.querySelectorAll(`[data-user-id="${userId}"].presence-dot, [data-user-id="${userId}"].presence-dot-small, [data-user-id="${userId}"].presence-dot-overlay`);

        elements.forEach(el => {
            el.classList.remove('status-online', 'status-offline');
            el.classList.add(isOnline ? 'status-online' : 'status-offline');
        });
    };

    function pinnedMsgId(el) {
        const m = /message-(\d+)/.exec(el.id || '');
        return m ? parseInt(m[1], 10) : 0;
    }

    function getPinnedZone() {
        const chatLog = document.querySelector('#chat-log');
        if (!chatLog) return null;
        let zone = document.getElementById('pinned-zone');
        if (!zone) {
            zone = document.createElement('div');
            zone.id = 'pinned-zone';
            chatLog.insertBefore(zone, chatLog.firstChild);
        }
        return zone;
    }

    function updateZoneVisibility() {
        const zone = document.getElementById('pinned-zone');
        if (zone) zone.classList.toggle('has-pins', !!zone.querySelector('.message'));
    }

    // Insert el into container among existing .message children in ascending id order.
    function insertByIdOrder(container, el) {
        const id = pinnedMsgId(el);
        const siblings = Array.from(container.querySelectorAll(':scope > .message'));
        let target = null;
        for (const s of siblings) {
            if (s !== el && pinnedMsgId(s) > id) { target = s; break; }
        }
        if (target) container.insertBefore(el, target);
        else container.appendChild(el);
    }

    function placeInPinnedZone(el) {
        const zone = getPinnedZone();
        if (zone) { insertByIdOrder(zone, el); updateZoneVisibility(); }
    }

    function placeInChronological(el) {
        const chatLog = document.querySelector('#chat-log');
        if (chatLog) { insertByIdOrder(chatLog, el); updateZoneVisibility(); }
    }

    // Lift any server-rendered pinned messages into the sticky pinned zone.
    window.initPinnedZone = function () {
        const chatLog = document.querySelector('#chat-log');
        if (!chatLog) return;
        getPinnedZone();
        Array.from(chatLog.querySelectorAll(':scope > .message.pinned-message'))
            .sort((a, b) => pinnedMsgId(a) - pinnedMsgId(b))
            .forEach(placeInPinnedZone);
    };

    window.handlePinUpdate = function (messageId, isPinned) {
        const msgElement = document.getElementById(`message-${messageId}`);
        if (!msgElement) return;

        const metaElement = msgElement.querySelector('.message-meta');
        const pinBtn = document.getElementById(`pin-btn-${messageId}`);

        if (isPinned) {
            msgElement.classList.add('pinned-message');
            if (metaElement && !metaElement.querySelector('.pin-icon')) {
                const pinIcon = document.createElement('span');
                pinIcon.className = 'pin-icon';
                pinIcon.style.color = 'var(--pinned-color)';
                pinIcon.style.fontSize = '0.9em';
                pinIcon.innerText = ' 📌 Pinned';
                metaElement.appendChild(pinIcon);
            }
            if (pinBtn) { pinBtn.title = 'Unpin Message'; pinBtn.style.color = 'var(--pinned-color)'; }
            placeInPinnedZone(msgElement);
        } else {
            msgElement.classList.remove('pinned-message');
            if (metaElement) {
                const pinIcon = metaElement.querySelector('.pin-icon');
                if (pinIcon) pinIcon.remove();
            }
            if (pinBtn) { pinBtn.title = 'Pin Message'; pinBtn.style.color = 'var(--text-soft)'; }
            placeInChronological(msgElement);
        }
    };

    window.handleBookmarkUpdate = function (messageId, isBookmarked) {
        const btn = document.getElementById(`bookmark-btn-${messageId}`);
        if (btn) {
            if (isBookmarked) {
                btn.style.color = 'var(--primary-color)';
                btn.title = 'Remove Bookmark';
            } else {
                btn.style.color = 'var(--text-soft)';
                btn.title = 'Bookmark';
            }
        }
    };

    window.togglePin = function (messageId) {
        if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
            window.chatSocket.send(JSON.stringify({
                'command': 'pin_message',
                'message_id': messageId
            }));
        }
    };

    window.toggleBookmark = function (messageId) {
        if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
            window.chatSocket.send(JSON.stringify({
                'command': 'toggle_bookmark',
                'message_id': messageId
            }));
        }
    };

    // Kept for compatibility; notifications go through the shared handler.
    window.handleNotification = function (data) {
        return window.handleFlackNotification(data);
    };

    window.handleTyping = function (username) {
        if (username === window.currentUser) return;
        const typingIndicator = document.getElementById('typing-indicator');
        if (!typingIndicator) return;

        typingIndicator.innerText = `${username} is typing...`;
        if (window.clearTypingTimeout) clearTimeout(window.clearTypingTimeout);
        window.clearTypingTimeout = setTimeout(() => {
            typingIndicator.innerText = '';
        }, 3000);
    };

    window.updateThreadEmptyState = function () {
        const container = document.getElementById('thread-messages');
        if (!container) return;
        const hasReplies = !!container.querySelector('.thread-message');
        let empty = container.querySelector('.thread-empty');
        if (!hasReplies && !empty && !container.querySelector('.thread-loading')) {
            empty = document.createElement('div');
            empty.className = 'thread-empty';
            empty.style.cssText = 'color:var(--text-soft); text-align:center; margin-top:20px;';
            empty.innerText = 'No replies yet. Start the conversation!';
            container.appendChild(empty);
        } else if (hasReplies && empty) {
            empty.remove();
        }
    };

    window.openThread = function (event, msgId) {
        if (event) event.stopPropagation();
        const sidebar = document.getElementById('thread-sidebar');
        if (sidebar) sidebar.classList.add('open');

        const container = document.getElementById('thread-messages');
        if (!container) return;

        // Reset synchronously when (re)opening: switching threads clears the old
        // one, and a WS reply arriving during the fetch is kept (we never wipe
        // again on resolve), which fixes replies occasionally not appearing.
        window.currentThreadId = msgId;
        container.innerHTML = '';
        window.displayThreadParent(msgId);
        const loading = document.createElement('div');
        loading.className = 'thread-loading';
        loading.style.cssText = 'color:var(--text-soft); text-align:center; margin-top:20px;';
        loading.innerText = 'Loading replies...';
        container.appendChild(loading);

        fetch(`/message/${msgId}/replies/`)
            .then(res => res.json())
            .then(data => {
                if (window.currentThreadId != msgId) return; // user switched threads
                const l = container.querySelector('.thread-loading');
                if (l) l.remove();
                (data.replies || []).forEach(reply => window.appendThreadMessage(reply));
                window.updateThreadEmptyState();
            })
            .catch(() => {
                const l = container.querySelector('.thread-loading');
                if (l) { l.style.color = 'var(--error-color)'; l.innerText = 'Error loading replies'; }
            });
    };

    window.closeThread = function () {
        const sidebar = document.getElementById('thread-sidebar');
        if (sidebar) sidebar.classList.remove('open');
        window.currentThreadId = null;
    };

    window.sendReply = function () {
        const input = document.getElementById('thread-input');
        if (!input) return;
        const content = input.value;
        if (content && window.currentThreadId) {
            if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
                window.chatSocket.send(JSON.stringify({
                    'command': 'new_message',
                    'message': content,
                    'parent_id': window.currentThreadId
                }));
            }
            input.value = '';
        }
    };

    // Upload a file as a thread reply via the HTTP endpoint (which broadcasts
    // it back over the socket with parent_id, so it lands in the open thread).
    window.uploadThreadFile = function (file) {
        if (!file || !window.currentThreadId) return;
        if (window.validateAttachmentFile) {
            const problem = window.validateAttachmentFile(file);
            if (problem) {
                if (window.showChatError) window.showChatError(problem);
                return;
            }
        }
        const csrfEl = document.querySelector('#file-upload-form [name=csrfmiddlewaretoken]');
        const fd = new FormData();
        fd.append('channel', window.channelId);
        fd.append('parent_id', window.currentThreadId);
        fd.append('content', '');
        fd.append('attachment', file);
        if (csrfEl) fd.append('csrfmiddlewaretoken', csrfEl.value);
        fetch('/send_message/', { method: 'POST', body: fd })
            .then(r => r.json())
            .then(res => { if (!res.success) alert('Upload failed: ' + (res.error || 'unknown error')); })
            .catch(() => alert('Upload failed. Please try again.'));
    };

    window.appendThreadMessage = function (data) {
        const container = document.getElementById('thread-messages');
        if (!container) return;

        // Idempotent: never add the same reply twice (e.g. WS echo + HTTP load).
        if (document.getElementById(`thread-message-${data.id}`)) return;

        const empty = container.querySelector('.thread-empty');
        if (empty) empty.remove();

        // Check if the current user is the author
        const isAuthor = data.user === window.currentUser;
        const actionsHtml = isAuthor ? `
        <div style="margin-left:5px; opacity:0.5; font-size:0.8em;" class="thread-actions">
            <button data-action="edit-reply" data-message-id="${data.id}" style="background:none; border:none; color:var(--primary-color); cursor:pointer;" title="Edit Reply">✎</button>
            <button data-action="delete-reply" data-message-id="${data.id}" style="background:none; border:none; color:var(--error-color); cursor:pointer;" title="Delete Reply">✖</button>
        </div>
    ` : '';

        let attachmentHtml = '';
        if (data.attachment && data.attachment.url) {
            attachmentHtml = '<span data-attachment-slot></span>';
        }
        const contentHtml = (data.message && data.message.trim())
            ? `<div class="message-content" style="color: white; overflow-wrap: break-word;">${renderMarkdown(data.message)}</div>` : '';

        const div = document.createElement('div');
        div.className = 'message thread-message';
        div.id = `thread-message-${data.id}`;
        div.innerHTML = `
        <div style="display:flex; justify-content:space-between;">
             <div class="thread-message-meta" style="font-size:0.8rem; color:var(--text-soft); margin-bottom:2px;"><span class="thread-message-user"></span> <time class="message-time local-time" datetime="${escapeAttr(data.timestamp)}" data-time-format="smart" title="${liveTime(data.timestamp).full}" style="font-size:0.7rem; cursor:default;">${liveTime(data.timestamp).short}</time></div>
             ${actionsHtml}
        </div>
        ${contentHtml}
        ${attachmentHtml}
    `;

        const threadUser = div.querySelector('.thread-message-meta .thread-message-user');
        if (threadUser) {
            threadUser.textContent = data.user == null ? '' : String(data.user);
            if (data.user_id) {
                threadUser.classList.add('user-hover');
                threadUser.setAttribute('data-user-id', String(data.user_id));
            }
        }
        if (data.attachment && data.attachment.url) {
            fillAttachmentPlaceholder(div, data.attachment, true);
        }

        // Insert in ascending message-id order so HTTP-loaded and WS replies
        // interleave correctly regardless of arrival order.
        const id = parseInt(data.id, 10);
        const siblings = Array.from(container.querySelectorAll('.thread-message'));
        let target = null;
        for (const s of siblings) {
            if (parseInt(s.id.replace('thread-message-', ''), 10) > id) { target = s; break; }
        }
        if (target) container.insertBefore(div, target);
        else container.appendChild(div);
        container.scrollTop = container.scrollHeight;
    };

    window.editThreadMessage = function (msgId) {
        const msgElement = document.getElementById(`thread-message-${msgId}`);
        const contentElement = msgElement.querySelector('.message-content');
        const currentContent = contentElement.innerText;

        const newContent = prompt("Edit your reply:", currentContent);
        if (newContent !== null && newContent !== currentContent) {
            if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
                window.chatSocket.send(JSON.stringify({
                    'command': 'edit_message',
                    'message_id': msgId,
                    'message': newContent
                }));
            }
        }
    };

    window.deleteThreadMessage = function (msgId) {
        if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
            window.chatSocket.send(JSON.stringify({
                'command': 'delete_message',
                'message_id': msgId
            }));
        }
    };

    window.displayThreadParent = function (msgId) {
        const parentMsgElement = document.getElementById(`message-${msgId}`);
        if (!parentMsgElement) return;

        const parentContent = parentMsgElement.querySelector('.message-content').innerHTML;
        const parentUser = parentMsgElement.querySelector('.message-meta').innerText.split(':')[0]; // Naive parsing

        const container = document.getElementById('thread-messages');

        // Insert parent at top
        const parentDiv = document.createElement('div');
        parentDiv.style.borderBottom = '1px solid rgba(255,255,255,0.1)';
        parentDiv.style.marginBottom = '15px';
        parentDiv.style.paddingBottom = '15px';
        const parentHeader = document.createElement('div');
        parentHeader.style.cssText = 'font-size:0.9em; color:var(--text-soft); margin-bottom:5px;';
        const parentName = document.createElement('strong');
        parentName.textContent = parentUser;
        parentHeader.append(document.createTextNode('In reply to '), parentName, document.createTextNode(':'));
        const parentBody = document.createElement('div');
        parentBody.style.cssText = 'font-style:italic; color:var(--text-main);';
        parentBody.innerHTML = parentContent; // already rendered and sanitized message content
        parentDiv.append(parentHeader, parentBody);
        container.prepend(parentDiv);
    };

    // Auto-connect?
    // We export the function so the template can call it when ready.
    // This avoids race conditions where channelId might not be set yet.
    // But for convenience validation, we do a safe check.
    if (window.channelId && !window.chatSocket) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', window.connectWebSocket);
        } else {
            window.connectWebSocket();
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        // window.connectWebSocket(); // Removed as per instruction to disable auto-run in chat.js

        // Lift server-rendered pinned messages into the sticky top zone, then
        // show the latest messages at the bottom (pinned stays stuck on top).
        if (window.initPinnedZone) window.initPinnedZone();
        refreshDayDividers();
        if (window.initMentionAutocomplete) window.initMentionAutocomplete();
        if (window.initCommandAutocomplete) window.initCommandAutocomplete();
        const chatLogEl = document.querySelector('#chat-log');
        // Open at the latest message (bottom), including after images finish
        // loading. Exception: a #message-<id> deep link lands on that message.
        initChatScroll(chatLogEl);
        if (window.initLazyHistory) window.initLazyHistory();
        // Deep-link: if we arrived at #message-<id>, seek to it (overrides the
        // bottom/unread landing above). Also respond to later hash changes.
        jumpToMessageFromHash();
        window.addEventListener('hashchange', function () {
            if (/^#message-\d+$/.test(window.location.hash || '') && window.flackChatScroll) {
                window.flackChatScroll.releasePin();
            }
            jumpToMessageFromHash();
        });

        // Thread attachment button → file picker → upload as a thread reply.
        const threadFileTrigger = document.getElementById('thread-file-trigger');
        const threadFileInput = document.getElementById('thread-file-input');
        if (threadFileTrigger && threadFileInput) {
            threadFileTrigger.addEventListener('click', () => threadFileInput.click());
            threadFileInput.addEventListener('change', function () {
                if (this.files && this.files[0]) {
                    window.uploadThreadFile(this.files[0]);
                    this.value = '';
                }
            });
        }

        // Ctrl/Cmd + B / I formatting shortcuts for the thread reply input.
        const threadInputEl = document.getElementById('thread-input');
        if (threadInputEl) {
            threadInputEl.addEventListener('keydown', function (e) {
                if (!(e.ctrlKey || e.metaKey)) return;
                const k = e.key.toLowerCase();
                if (k === 'b') { e.preventDefault(); window.applyFormat('**', '**', 'thread-input'); }
                else if (k === 'i') { e.preventDefault(); window.applyFormat('*', '*', 'thread-input'); }
            });
        }

        const submitButton = document.querySelector('#chat-message-submit');
        const inputElement = document.querySelector('#chat-message-input');
        const fileUploadForm = document.querySelector('#file-upload-form');

        if (submitButton && inputElement) {
            submitButton.onclick = function (e) {
                const messageInputDom = document.querySelector('#chat-message-input');
                const message = inputElement.value;
                if (!message) return;

                if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
                    try {
                        window.chatSocket.send(JSON.stringify({
                            'command': 'new_message',
                            'message': message
                        }));
                        inputElement.value = '';
                        const picker = document.querySelector('emoji-picker');
                        if (picker) picker.style.display = 'none';
                    } catch (err) {
                        console.error("Failed to send message over socket:", err);
                        alert("Connection error. Please refresh.");
                    }
                } else {
                    console.error('Socket is not open. ReadyState: ' + (window.chatSocket ? window.chatSocket.readyState : 'undefined'));
                    alert("Connection lost. Reconnecting...");
                    window.connectWebSocket();
                }
            };

            inputElement.onkeyup = function (e) {
                if (e.key === 'Enter') {
                    // The @mention dropdown consumed this Enter to pick a name.
                    if (window._suppressEnterSend) { window._suppressEnterSend = false; return; }
                    submitButton.click();
                }
            };

            // Ctrl/Cmd + B / I for bold / italic on the selection.
            inputElement.addEventListener('keydown', function (e) {
                if (!(e.ctrlKey || e.metaKey)) return;
                const k = e.key.toLowerCase();
                if (k === 'b') { e.preventDefault(); window.applyFormat('**', '**'); }
                else if (k === 'i') { e.preventDefault(); window.applyFormat('*', '*'); }
            });

            let isTyping = false;
            let typingTimeout;
            inputElement.addEventListener('input', function () {
                if (!isTyping) {
                    isTyping = true;
                    if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
                        window.chatSocket.send(JSON.stringify({
                            'command': 'typing',
                            'message': ''
                        }));
                    }
                }
                clearTimeout(typingTimeout);
                typingTimeout = setTimeout(() => { isTyping = false; }, 1000);
            });
        }

        if (fileUploadForm) {
            fileUploadForm.onsubmit = function (e) {
                e.preventDefault();
                const formData = new FormData(fileUploadForm);
                fetch(fileUploadForm.action, {
                    method: 'POST',
                    body: formData,
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                })
                    .then(response => response.json())
                    .then(data => {
                        if (data.success) { fileUploadForm.reset(); if (window.showAttachmentError) window.showAttachmentError(''); }
                        else if (window.showAttachmentError) { window.showAttachmentError(data.error || 'Upload failed'); }
                        else { alert("Upload failed"); }
                    })
                    .catch(error => console.error('Error:', error));
            };

            // Paste, drag & drop and staging are handled by the attachment
            // preview module at the end of this file.
        }

        // Image Upload Button Handler
        const imageTrigger = document.querySelector('#image-upload-trigger');
        if (imageTrigger) {
            const hiddenInput = document.createElement('input');
            hiddenInput.type = 'file';
            hiddenInput.accept = 'image/*,application/pdf,text/plain';
            hiddenInput.hidden = true;
            document.body.appendChild(hiddenInput);

            imageTrigger.addEventListener('click', () => {
                hiddenInput.click();
            });

            hiddenInput.addEventListener('change', () => {
                if (hiddenInput.files && hiddenInput.files.length > 0) {
                    window.uploadFile(hiddenInput.files[0], true);
                    hiddenInput.value = ''; // Reset
                }
            });
        }

        const emojiTrigger = document.querySelector('#emoji-trigger');
        const emojiPopover = document.querySelector('#emoji-picker-popover');
        const emojiPicker = document.querySelector('emoji-picker');

        if (emojiTrigger && emojiPopover && emojiPicker) {
            emojiTrigger.addEventListener('click', () => {
                const isHidden = emojiPopover.style.display === 'none' || emojiPopover.style.display === '';
                emojiPopover.style.display = isHidden ? 'block' : 'none';
                if (isHidden) currentReactMsgId = null;
            });

            emojiPicker.addEventListener('emoji-click', event => {
                const emoji = event.detail.unicode;
                if (currentReactMsgId) {
                    window.addReaction(currentReactMsgId, emoji);
                    emojiPopover.style.display = 'none';
                    currentReactMsgId = null;
                } else if (inputElement) {
                    inputElement.value += emoji;
                    inputElement.focus();
                }
            });

            document.addEventListener('click', (e) => {
                if (!emojiTrigger.contains(e.target) && !emojiPopover.contains(e.target) && !e.target.closest('button[title="Add Reaction"]')) {
                    emojiPopover.style.display = 'none';
                }
            });
        }

        const threadEmojiTrigger = document.querySelector('#thread-emoji-trigger');
        const threadEmojiPopover = document.querySelector('#thread-emoji-picker-popover');
        if (threadEmojiTrigger && threadEmojiPopover) {
            const threadPicker = threadEmojiPopover.querySelector('emoji-picker');
            threadEmojiTrigger.addEventListener('click', (e) => {
                e.stopPropagation();
                const isHidden = threadEmojiPopover.style.display === 'none' || threadEmojiPopover.style.display === '';
                threadEmojiPopover.style.display = isHidden ? 'block' : 'none';
            });
            if (threadPicker) {
                threadPicker.addEventListener('emoji-click', event => {
                    const emoji = event.detail.unicode;
                    const threadInput = document.getElementById('thread-input');
                    if (threadInput) {
                        threadInput.value += emoji;
                        threadInput.focus();
                    }
                });
            }
            document.addEventListener('click', (e) => {
                if (!threadEmojiTrigger.contains(e.target) && !threadEmojiPopover.contains(e.target)) {
                    threadEmojiPopover.style.display = 'none';
                }
            });
        }

        // Apply markdown rendering to existing messages
        const messageElements = document.querySelectorAll('.message-content');

        messageElements.forEach((el, index) => {
            const originalText = el.innerText;
            const rendered = renderMarkdown(originalText);
            el.innerHTML = rendered;
        });

        document.querySelectorAll('.message-content').forEach(contentEl => {
            checkMentions(contentEl.innerText, contentEl.closest('.message'));
        });
        // Note: desktop-notification permission is requested app-wide from
        // global.js (on first click), so it isn't requested again here.
    });

    window.appendLinkPreview = function (msgId, data) {
        const msgElement = document.getElementById(`message-${msgId}`);
        if (!msgElement) return;

        const httpUrl = /^https?:\/\//i.test(data.url || '');

        // Check if preview already exists to avoid dupes.
        if (msgElement.querySelector(`.link-preview-card[data-url="${CSS.escape(data.url || '')}"]`)) return;

        const reactionsContainer = msgElement.querySelector('.reactions-container');

        const card = document.createElement('div');
        card.className = 'link-preview-card';
        card.dataset.url = data.url || '';
        card.style.cssText = "margin-top: 10px; border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; overflow: hidden; background: rgba(0,0,0,0.2); max-width: 400px; animation: fadeIn 0.5s;";

        // OG data is fetched from a remote (untrusted) page, so build the card with
        // DOM APIs + textContent — never innerHTML — to avoid XSS.
        const previewImageUrl = safePreviewImageUrl(data.image_url);
        if (previewImageUrl) {
            const img = document.createElement('img');
            img.setAttribute('src', previewImageUrl);
            img.alt = '';
            img.loading = 'lazy';
            img.referrerPolicy = 'no-referrer';
            img.style.cssText = 'display: block; width: 100%; height: 150px; object-fit: cover; object-position: center;';
            card.appendChild(img);
        }

        let domain = data.url || '';
        try { domain = new URL(data.url).hostname; } catch (e) { /* keep raw */ }

        const body = document.createElement('div');
        body.style.padding = '10px';

        const site = document.createElement('div');
        site.style.cssText = 'font-size: 0.8em; color: var(--text-soft); text-transform: uppercase; margin-bottom: 4px;';
        site.textContent = data.site_name || domain;

        const titleLink = document.createElement('a');
        titleLink.target = '_blank';
        titleLink.rel = 'noopener noreferrer';
        titleLink.href = httpUrl ? data.url : '#';  // only allow http(s) hrefs
        titleLink.style.cssText = 'font-weight: bold; color: var(--primary-color); display: block; margin-bottom: 4px; text-decoration: none;';
        titleLink.textContent = data.title || data.url || '';

        const desc = document.createElement('div');
        desc.style.cssText = 'font-size: 0.9em; color: var(--text-main);';
        desc.textContent = (data.description || '').substring(0, 100);

        body.appendChild(site);
        body.appendChild(titleLink);
        body.appendChild(desc);
        card.appendChild(body);

        if (reactionsContainer) {
            reactionsContainer.parentNode.insertBefore(card, reactionsContainer);
        } else {
            const contentEl = msgElement.querySelector('.message-content');
            if (contentEl) contentEl.parentNode.appendChild(card);
        }
    };
} // End valid chatJsLoaded block

// Live total-unread badge on "Back to Channels": counts new messages in other
// channels (the server skips the sender, muted channels and channels the user
// can't access).
function bumpBackUnreadBadge(channelId) {
    if (channelId === undefined || channelId === null) return;
    if (String(channelId) === String(window.channelId)) return;
    const badge = document.getElementById('back-unread-badge');
    if (!badge) return;
    const n = (parseInt(badge.textContent, 10) || 0) + 1;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.hidden = false;
}

// ===========================================================================
// Everyday chat polish (v0.3.0): attachment staging + preview, drop overlay,
// image lightbox, and delete confirmation. No inline handlers; everything is
// wired with addEventListener so it stays CSP-friendly.
// ===========================================================================

// --- Attachment staging -----------------------------------------------------
(function () {
    const MAX_BYTES = 10 * 1024 * 1024;
    const ALLOWED_EXT = ['pdf', 'png', 'jpg', 'jpeg', 'gif', 'txt'];
    const IMAGE_EXT = ['png', 'jpg', 'jpeg', 'gif'];
    let staged = null;       // File staged for the main composer
    let stagedUrl = null;    // object URL for the image thumbnail

    function extOf(name) {
        const parts = String(name || '').split('.');
        return parts.length > 1 ? parts.pop().toLowerCase() : '';
    }

    function formatSize(bytes) {
        if (bytes < 1024) return bytes + ' B';
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
        return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    }

    // Mirrors MessageForm.clean_attachment (extension allow-list, 10 MB cap).
    function validateFile(file) {
        if (!file) return 'No file selected.';
        const ext = extOf(file.name);
        if (!ALLOWED_EXT.includes(ext)) {
            return 'Unsupported file type' + (ext ? ' (.' + ext + ')' : '') +
                '. Allowed: pdf, png, jpg, jpeg, gif, txt.';
        }
        if (file.size > MAX_BYTES) {
            return 'File too large (' + formatSize(file.size) + '). Maximum size is 10 MB.';
        }
        return '';
    }
    window.validateAttachmentFile = validateFile;

    function showAttachmentError(msg) {
        const el = document.getElementById('attachment-error');
        if (!el) { if (window.showChatError) window.showChatError(msg); return; }
        el.textContent = msg;
        el.hidden = !msg;
    }
    window.showAttachmentError = showAttachmentError;

    function clearStaged() {
        if (stagedUrl) { URL.revokeObjectURL(stagedUrl); stagedUrl = null; }
        staged = null;
        const bar = document.getElementById('attachment-preview');
        if (bar) bar.hidden = true;
        const thumb = document.getElementById('attachment-preview-thumb');
        if (thumb) thumb.textContent = '';
    }

    function stageFile(file) {
        const err = validateFile(file);
        if (err) { showAttachmentError(err); return false; }
        showAttachmentError('');
        clearStaged();
        staged = file;
        const bar = document.getElementById('attachment-preview');
        const thumb = document.getElementById('attachment-preview-thumb');
        const name = document.getElementById('attachment-preview-name');
        const size = document.getElementById('attachment-preview-size');
        if (!bar || !thumb) return true;
        if (IMAGE_EXT.includes(extOf(file.name)) || (file.type || '').startsWith('image/')) {
            stagedUrl = URL.createObjectURL(file);
            const img = document.createElement('img');
            img.src = stagedUrl;
            img.alt = 'Preview of ' + file.name;
            thumb.appendChild(img);
        } else {
            const icon = document.createElement('span');
            icon.className = 'attachment-preview-icon';
            icon.setAttribute('aria-hidden', 'true');
            icon.textContent = extOf(file.name) === 'pdf' ? '📄' : '📃';
            thumb.appendChild(icon);
        }
        if (name) name.textContent = file.name || 'attachment';
        if (size) size.textContent = formatSize(file.size);
        bar.hidden = false;
        const input = document.getElementById('chat-message-input');
        if (input) input.focus();
        return true;
    }
    window.stageAttachment = stageFile;

    function csrfToken() {
        const el = document.querySelector('#file-upload-form [name=csrfmiddlewaretoken]') ||
            document.querySelector('[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }

    async function sendStaged() {
        if (!staged) return false;
        const file = staged;
        const input = document.getElementById('chat-message-input');
        const fd = new FormData();
        fd.append('channel', window.channelId);
        fd.append('content', input ? input.value : '');
        fd.append('attachment', file, file.name || 'attachment');
        fd.append('csrfmiddlewaretoken', csrfToken());
        try {
            const res = await fetch('/send_message/', {
                method: 'POST', body: fd, headers: { 'X-Requested-With': 'XMLHttpRequest' }
            });
            let data = {};
            try { data = await res.json(); } catch (e) { /* non-JSON error page */ }
            if (res.ok && data.success) {
                clearStaged();
                if (input) input.value = '';
                showAttachmentError('');
                return true;
            }
            showAttachmentError(data.error || (res.status === 429
                ? 'Sending too quickly. Please slow down.' : 'Upload failed. Please try again.'));
        } catch (e) {
            showAttachmentError('Upload failed. Please check your connection and try again.');
        }
        return false;
    }

    function hasFiles(dt) {
        return dt && dt.types && Array.prototype.indexOf.call(dt.types, 'Files') !== -1;
    }

    function initAttachments() {
        const input = document.getElementById('chat-message-input');
        const submit = document.getElementById('chat-message-submit');
        const removeBtn = document.getElementById('attachment-preview-remove');
        if (!input) return;

        if (removeBtn) removeBtn.addEventListener('click', function () {
            clearStaged();
            showAttachmentError('');
            input.focus();
        });

        // Send: when a file is staged, send it (with the typed text as caption)
        // over HTTP instead of the WebSocket text path. Capture phase runs
        // before the existing onclick send handler.
        function interceptSend(e) {
            if (!staged) return;
            e.preventDefault();
            e.stopImmediatePropagation();
            sendStaged();
        }
        if (submit) submit.addEventListener('click', interceptSend, true);
        input.addEventListener('keyup', function (e) {
            if (e.key !== 'Enter' || !staged) return;
            if (window._suppressEnterSend) { window._suppressEnterSend = false; return; }
            e.stopImmediatePropagation();
            sendStaged();
        }, true);

        // Paste: stage images/files from the clipboard; plain text pastes normally.
        input.addEventListener('paste', function (e) {
            const cd = e.clipboardData;
            if (!cd) return;
            const files = Array.from(cd.files || []);
            if (!files.length) return; // text paste: leave default behavior
            e.preventDefault();
            e.stopImmediatePropagation();
            stageFile(files[0]);
        }, true);

        // Drag & drop with a flicker-free overlay (drag depth counter).
        const overlay = document.getElementById('drop-overlay');
        let depth = 0;
        function showOverlay(on) {
            if (overlay) overlay.hidden = !on;
            document.body.classList.toggle('is-dragging-file', !!on);
        }
        window.addEventListener('dragenter', function (e) {
            if (!hasFiles(e.dataTransfer)) return;
            depth += 1;
            showOverlay(true);
        });
        window.addEventListener('dragover', function (e) {
            if (!hasFiles(e.dataTransfer)) return;
            e.preventDefault();
            try { e.dataTransfer.dropEffect = 'copy'; } catch (err) { /* ignore */ }
        });
        window.addEventListener('dragleave', function (e) {
            if (!hasFiles(e.dataTransfer)) return;
            depth = Math.max(0, depth - 1);
            if (depth === 0) showOverlay(false);
        });
        window.addEventListener('drop', function (e) {
            depth = 0;
            showOverlay(false);
            const files = e.dataTransfer && e.dataTransfer.files;
            if (!files || !files.length) return;
            e.preventDefault();
            stageFile(files[0]);
        });
        window.addEventListener('dragend', function () { depth = 0; showOverlay(false); });
    }

    // Image button / file form: stage instead of uploading immediately.
    window.uploadFile = function (file) {
        if (file) stageFile(file);
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAttachments);
    } else {
        initAttachments();
    }
})();

// --- Image lightbox ---------------------------------------------------------
(function () {
    let lastFocus = null;

    function open(url, filename, trigger) {
        const box = document.getElementById('image-lightbox');
        if (!box) { window.open(url, '_blank', 'noopener'); return; }
        const img = document.getElementById('lightbox-image');
        const cap = document.getElementById('lightbox-caption');
        const dl = document.getElementById('lightbox-download');
        img.src = url;
        img.alt = filename || 'Image attachment';
        cap.textContent = filename || '';
        dl.href = url;
        if (filename) dl.setAttribute('download', filename);
        lastFocus = trigger || document.activeElement;
        box.hidden = false;
        document.body.classList.add('lightbox-open');
        const closeBtn = document.getElementById('lightbox-close');
        if (closeBtn) closeBtn.focus();
    }

    function close() {
        const box = document.getElementById('image-lightbox');
        if (!box || box.hidden) return;
        box.hidden = true;
        document.body.classList.remove('lightbox-open');
        const img = document.getElementById('lightbox-image');
        if (img) img.removeAttribute('src');
        if (lastFocus && document.contains(lastFocus) && lastFocus.focus) lastFocus.focus();
        lastFocus = null;
    }
    window.closeImageLightbox = close;

    function filenameFromUrl(url) {
        try {
            const path = new URL(url, window.location.href).pathname;
            return decodeURIComponent(path.split('/').pop() || '');
        } catch (e) { return ''; }
    }

    document.addEventListener('click', function (e) {
        const link = e.target.closest && e.target.closest('a[data-lightbox], .message-image');
        if (link) {
            const a = link.closest('a') || link;
            const img = a.querySelector ? a.querySelector('img') : null;
            const url = a.getAttribute('href') || (img && img.getAttribute('src'));
            if (!url) return;
            e.preventDefault();
            open(url, a.getAttribute('data-filename') || (img && img.getAttribute('alt')) || filenameFromUrl(url), a);
            return;
        }
        if (e.target.closest && e.target.closest('[data-lightbox-close]')) {
            e.preventDefault();
            close();
        }
    });

    document.addEventListener('keydown', function (e) {
        const box = document.getElementById('image-lightbox');
        if (!box || box.hidden) return;
        if (e.key === 'Escape') { e.preventDefault(); close(); }
        if (e.key === 'Tab') {
            // Keep focus inside the dialog.
            const focusables = Array.from(box.querySelectorAll('a[href], button:not([disabled])'));
            if (!focusables.length) return;
            const first = focusables[0];
            const last = focusables[focusables.length - 1];
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        }
    });
})();

// --- Delete confirmation ----------------------------------------------------
(function () {
    let pendingId = null;
    let lastFocus = null;

    function dialog() { return document.getElementById('delete-dialog'); }

    function close() {
        const d = dialog();
        if (d) d.hidden = true;
        pendingId = null;
        if (lastFocus && document.contains(lastFocus) && lastFocus.focus) lastFocus.focus();
        lastFocus = null;
    }

    window.deleteMessage = function (id) {
        const d = dialog();
        if (!d) return;
        pendingId = id;
        lastFocus = document.activeElement;
        d.hidden = false;
        const cancel = document.getElementById('delete-cancel');
        if (cancel) cancel.focus();
    };

    function confirmDelete() {
        const id = pendingId;
        close();
        if (id === null) return;
        if (window.chatSocket && window.chatSocket.readyState === WebSocket.OPEN) {
            window.chatSocket.send(JSON.stringify({ 'command': 'delete_message', 'message_id': id }));
        } else if (window.showChatError) {
            window.showChatError('Connection lost. Reconnecting...');
        }
    }

    document.addEventListener('click', function (e) {
        const d = dialog();
        if (!d || d.hidden) return;
        if (e.target.closest && e.target.closest('[data-delete-cancel]')) { e.preventDefault(); close(); }
        else if (e.target.closest && e.target.closest('#delete-confirm')) { e.preventDefault(); confirmDelete(); }
    });
    document.addEventListener('keydown', function (e) {
        const d = dialog();
        if (!d || d.hidden) return;
        if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
})();
