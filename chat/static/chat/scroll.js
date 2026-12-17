// scroll.js - reliable "stick to latest message" behaviour for Flack chat
// rooms and DMs (v0.4.2).
//
// The chat log (#chat-log) is the scroll container. This module keeps it
// pinned to the newest message (just above the composer) while the user is
// following the conversation, without yanking them down while they read
// older history:
//   * initial load lands at the latest message, and stays there while images
//     / attachments / link previews finish loading and grow the log,
//   * once the user scrolls up, growth and new messages no longer move the
//     view; new messages instead raise a small "Jump to latest" button,
//   * a new message auto-scrolls if the user is near the bottom or sent it,
//   * loading older history (prepend) keeps the message being read in place.
//
// Pure helpers are exported for Node unit tests (chat/js_tests/).
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (root) root.FlackScroll = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
    'use strict';

    const NEAR_BOTTOM_PX = 100;

    function distanceFromBottom(m) {
        return Math.max(0, m.scrollHeight - m.scrollTop - m.clientHeight);
    }

    function isNearBottom(m, threshold) {
        const t = (typeof threshold === 'number') ? threshold : NEAR_BOTTOM_PX;
        return distanceFromBottom(m) <= t;
    }

    // Should a newly arrived message scroll the log to the bottom?
    function shouldAutoScroll(nearBottom, isSelf) {
        return !!nearBottom || !!isSelf;
    }

    // createController({ log, threshold, jumpButton, win })
    function createController(opts) {
        const o = opts || {};
        const log = o.log;
        const threshold = (typeof o.threshold === 'number') ? o.threshold : NEAR_BOTTOM_PX;
        const jumpButton = o.jumpButton || null;
        const win = o.win || (typeof window !== 'undefined' ? window : null);

        let pinned = true;          // follow the bottom as content grows
        let userScrolledUp = false; // user intentionally left the bottom
        let jumpVisible = false;
        let unreadBelow = 0;

        function nearBottom() {
            return isNearBottom(log, threshold);
        }

        function setJump(visible, count) {
            jumpVisible = !!visible;
            if (!jumpButton) return;
            jumpButton.hidden = !visible;
            if (visible) {
                const n = count || 0;
                jumpButton.textContent = n > 0 ? ('↓ ' + n + ' new · Jump to latest') : '↓ Jump to latest';
            }
        }

        function toBottom() {
            log.scrollTop = log.scrollHeight;
        }

        function pin() {
            pinned = true;
            userScrolledUp = false;
            unreadBelow = 0;
            toBottom();
            setJump(false);
        }

        function unpin() {
            pinned = false;
            userScrolledUp = true;
        }

        // Scroll events: only treat the view as "left the bottom" when the
        // user did it. Content growth never fires scroll by itself in a way
        // that moves scrollTop, and our own scrolls are flagged.
        function onScroll() {
            if (nearBottom()) {
                pinned = true;
                userScrolledUp = false;
                unreadBelow = 0;
                setJump(false);
                return;
            }
            // Anything that leaves the view away from the bottom (wheel, keys,
            // touch, scrollbar drag) means the reader moved up. Our own
            // scrolls always land at the bottom, so they are handled above.
            unpin();
        }

        // Content grew or shrank (image loaded, preview appended, resize...).
        function onContentChanged() {
            if (pinned) toBottom();
        }

        // A message was appended to the log.
        // info: { self: bool }
        function onNewMessage(info) {
            const self = !!(info && info.self);
            if (self || pinned || nearBottom()) {
                pin();
                return 'scrolled';
            }
            unreadBelow += 1;
            setJump(true, unreadBelow);
            return 'jump-shown';
        }

        function jumpToLatest() {
            pin();
        }

        // Deep link / unread divider landing: the view is intentionally not at
        // the bottom, so don't fight it with later image loads.
        function releasePin() {
            unpin();
        }

        // Prepending older history changes scrollHeight; the caller restores
        // the anchor. Afterwards re-evaluate whether we're near the bottom.
        function afterPrepend() {
            if (nearBottom()) { pinned = true; userScrolledUp = false; setJump(false); }
        }

        function attach() {
            log.addEventListener('scroll', onScroll, { passive: true });
            // Images load asynchronously; 'load' doesn't bubble, so listen in
            // the capture phase. Errors also change layout (broken image icon).
            log.addEventListener('load', onContentChanged, true);
            log.addEventListener('error', onContentChanged, true);
            if (win && typeof win.ResizeObserver === 'function') {
                const ro = new win.ResizeObserver(onContentChanged);
                ro.observe(log);
                // Observe the log's content wrapper children lazily via a
                // mutation observer: newly added messages may contain images.
                if (typeof win.MutationObserver === 'function') {
                    const mo = new win.MutationObserver(function (records) {
                        records.forEach(function (r) {
                            Array.prototype.forEach.call(r.addedNodes || [], function (n) {
                                if (n.nodeType === 1) {
                                    try { ro.observe(n); } catch (e) { /* ignore */ }
                                }
                            });
                        });
                        onContentChanged();
                    });
                    mo.observe(log, { childList: true, subtree: true });
                }
            }
            if (win) {
                win.addEventListener('resize', onContentChanged);
                win.addEventListener('load', onContentChanged);
            }
            if (jumpButton) {
                jumpButton.addEventListener('click', function (e) {
                    e.preventDefault();
                    jumpToLatest();
                });
            }
        }

        return {
            attach: attach,
            pin: pin,
            unpin: unpin,
            releasePin: releasePin,
            onScroll: onScroll,
            onContentChanged: onContentChanged,
            onNewMessage: onNewMessage,
            jumpToLatest: jumpToLatest,
            afterPrepend: afterPrepend,
            isPinned: function () { return pinned; },
            userScrolledUp: function () { return userScrolledUp; },
            isJumpVisible: function () { return jumpVisible; },
            nearBottom: nearBottom
        };
    }

    return {
        NEAR_BOTTOM_PX: NEAR_BOTTOM_PX,
        distanceFromBottom: distanceFromBottom,
        isNearBottom: isNearBottom,
        shouldAutoScroll: shouldAutoScroll,
        createController: createController
    };
});
