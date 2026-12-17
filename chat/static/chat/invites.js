// Admin invite panel: one-click "Copy Link" (no inline handlers, CSP-friendly).
(function () {
    'use strict';

    function fallbackCopy(input) {
        input.focus();
        input.select();
        try {
            return document.execCommand('copy');
        } catch (e) {
            return false;
        }
    }

    function setStatus(el, text) {
        if (el) {
            el.textContent = text;
        }
    }

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-copy-invite]');
        if (!button) {
            return;
        }
        var input = document.querySelector(button.getAttribute('data-copy-invite'));
        var status = document.querySelector(button.getAttribute('data-copy-status'));
        if (!input) {
            return;
        }
        if (navigator.clipboard && window.isSecureContext) {
            navigator.clipboard.writeText(input.value).then(function () {
                setStatus(status, 'Link copied.');
            }, function () {
                setStatus(status, fallbackCopy(input) ? 'Link copied.' : 'Press Ctrl+C to copy the selected link.');
            });
        } else {
            setStatus(status, fallbackCopy(input) ? 'Link copied.' : 'Press Ctrl+C to copy the selected link.');
        }
    });

    // Scroll the freshly created invite into view.
    var created = document.querySelector('[data-new-invite]');
    if (created && created.scrollIntoView) {
        created.scrollIntoView({ block: 'center' });
    }
}());
