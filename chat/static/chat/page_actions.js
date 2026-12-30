// Page configuration and delegated handlers for controls that used to use
// inline scripts and on* attributes. Inline script is blocked by the
// Content-Security-Policy, so every handler lives in this file.
(function () {
    function applyConfig() {
    const cfg = document.getElementById('flack-chat-config');
    if (cfg) {
        window.channelId = Number(cfg.dataset.channelId);
        window.currentUser = cfg.dataset.currentUser || '';
        window.currentUserId = Number(cfg.dataset.currentUserId);
        window.isSuperuser = cfg.dataset.isSuperuser === 'true';
        window.isMod = cfg.dataset.isMod === 'true';
        window.userTimezone = cfg.dataset.userTimezone || '';
    }
    }
    applyConfig();

    function messageIdFrom(el) {
        const holder = el.closest('[id^="message-"], [id^="thread-message-"]');
        if (el.dataset.messageId) return Number(el.dataset.messageId);
        if (!holder) return null;
        const m = /^(?:thread-)?message-([0-9]+)$/.exec(holder.id);
        return m ? Number(m[1]) : null;
    }

    document.addEventListener('click', function (event) {
        const el = event.target.closest('[data-action]');
        if (!el) return;
        const action = el.dataset.action;
        const id = el.dataset.messageId ? Number(el.dataset.messageId) : messageIdFrom(el);
        switch (action) {
            case 'toggle-mute':
                if (window.toggleMute) window.toggleMute();
                break;
            case 'format':
                if (window.applyFormat) window.applyFormat(el.dataset.prefix, el.dataset.suffix, el.dataset.input || undefined);
                break;
            case 'markdown-help': {
                const pop = document.getElementById('markdown-help-popover');
                if (pop) pop.style.display = pop.style.display === 'none' ? 'block' : 'none';
                break;
            }
            case 'close-thread':
                if (window.closeThread) window.closeThread();
                break;
            case 'send-reply':
                if (window.sendReply) window.sendReply();
                break;
            case 'reaction-picker':
                if (window.toggleReactionPicker) window.toggleReactionPicker(event, id);
                break;
            case 'open-thread':
                if (window.openThread) window.openThread(event, id);
                break;
            case 'copy-link':
                if (window.copyMessageLink) window.copyMessageLink(id);
                break;
            case 'bookmark':
                if (window.toggleBookmark) window.toggleBookmark(id);
                break;
            case 'pin':
                if (window.togglePin) window.togglePin(id);
                break;
            case 'edit':
                if (window.editMessage) window.editMessage(id);
                break;
            case 'delete':
                if (window.deleteMessage) window.deleteMessage(id);
                break;
            case 'edit-reply':
                if (window.editThreadMessage) window.editThreadMessage(id);
                break;
            case 'delete-reply':
                if (window.deleteThreadMessage) window.deleteThreadMessage(id);
                break;
            case 'open-dm-modal':
                if (window.openDmModal) window.openDmModal();
                break;
            case 'close-dm-modal': {
                const modal = document.getElementById('dm-modal');
                if (modal) modal.style.display = 'none';
                break;
            }
            case 'select-preset':
                if (window.selectPreset) window.selectPreset(el.dataset.preset);
                break;
            case 'clear-avatar':
                if (window.clearAvatarSelection) window.clearAvatarSelection();
                break;
            case 'open-password-modal': {
                const modal = document.getElementById('password-modal');
                if (modal) modal.classList.add('active');
                break;
            }
            case 'close-password-modal': {
                const modal = document.getElementById('password-modal');
                if (modal) modal.classList.remove('active');
                break;
            }
            case 'close-password-overlay':
                if (event.target === el) el.classList.remove('active');
                break;
            case 'confirm-delete-channel':
                if (confirm('Are you sure you want to delete this channel?')) {
                    const form = document.getElementById('delete-channel-form');
                    if (form) form.submit();
                }
                break;
            case 'open-user-modal':
                if (window.openUserModal) window.openUserModal(el);
                break;
            case 'close-user-modal':
                if (window.closeModal) window.closeModal();
                break;
            default:
                break;
        }
    });

    document.addEventListener('submit', function (event) {
        const form = event.target;
        if (form && form.dataset && form.dataset.confirm) {
            if (!confirm(form.dataset.confirm)) event.preventDefault();
        }
    });

    document.addEventListener('change', function (event) {
        const el = event.target;
        if (el && el.dataset && el.dataset.action === 'submit-form' && el.form) {
            el.form.submit();
        }
    });

    document.addEventListener('DOMContentLoaded', function () {
        applyConfig();
        if (window.connectWebSocket && window.channelId) {
            window.connectWebSocket(window.channelId);
        }
    });
})();
