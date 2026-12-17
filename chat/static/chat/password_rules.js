// Live password-requirements checklist + focus/scroll on validation errors.
// Rules mirror the server-side AUTH_PASSWORD_VALIDATORS.
(function () {
    var CHECKS = {
        length: function (v) { return v.length >= 8; },
        letter: function (v) { return /[A-Za-z]/.test(v); },
        number: function (v) { return /\d/.test(v); },
        special: function (v) { return /[^A-Za-z0-9]/.test(v); }
    };

    function updateList(list, input) {
        var value = input.value || '';
        var items = list.querySelectorAll('li[data-rule]');
        for (var i = 0; i < items.length; i++) {
            var rule = items[i].getAttribute('data-rule');
            var check = CHECKS[rule];
            if (!check) continue;
            items[i].classList.remove('rule-met', 'rule-unmet');
            if (value.length === 0) continue; // neutral until typing starts
            items[i].classList.add(check(value) ? 'rule-met' : 'rule-unmet');
        }
    }

    function init() {
        var lists = document.querySelectorAll('[data-password-rules-for]');
        for (var i = 0; i < lists.length; i++) {
            (function (list) {
                var input = document.getElementById(list.getAttribute('data-password-rules-for'));
                if (!input) return;
                input.addEventListener('input', function () { updateList(list, input); });
                updateList(list, input);
            })(lists[i]);
        }

        // After a server-side validation error: bring the alert into view and
        // put the cursor in the password field so a new password can be typed.
        var alertBox = document.querySelector('[data-password-error]');
        if (alertBox && alertBox.scrollIntoView) {
            alertBox.scrollIntoView({ block: 'center' });
        }
        var focusTarget = document.querySelector('[data-password-focus]');
        if (focusTarget) {
            try { focusTarget.focus({ preventScroll: true }); } catch (e) { focusTarget.focus(); }
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
