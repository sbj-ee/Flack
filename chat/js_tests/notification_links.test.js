// Node unit tests for notification links in global.js (run: node --test chat/js_tests/)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'chat', 'global.js'), 'utf8');

function setup() {
    const toasts = [];
    const notifications = [];
    function element() {
        return {
            style: {}, dataset: {}, children: [], listeners: {},
            appendChild(child) { this.children.push(child); },
            addEventListener(name, fn) { this.listeners[name] = fn; },
            setAttribute() {},
            remove() {},
            classList: { add() {}, remove() {} },
        };
    }
    const container = element();
    container.appendChild = function (child) { toasts.push(child); };
    const document = {
        hidden: true,
        createElement: element,
        createTextNode: element,
        querySelector: () => null,
        getElementById: () => container,
        body: element(),
    };
    const window = {
        location: { href: 'https://chat.example.com/', origin: 'https://chat.example.com' },
        focus() {},
    };
    function Notification() { notifications.push(this); }
    Notification.permission = 'granted';
    window.Notification = Notification;
    window.flackNotify = { notify() {} };
    const context = {
        window, document, URL, Notification,
        setTimeout() {}, clearTimeout() {},
    };
    vm.createContext(context);
    const start = source.indexOf('// Only navigate to notification links on this site.');
    const end = source.indexOf('// Global notifications/presence socket');
    assert.ok(start >= 0 && end > start);
    vm.runInContext(source.slice(start, source.indexOf('// Escape text for safe insertion')) + String.fromCharCode(10) + source.slice(source.lastIndexOf('(function () {', source.indexOf('const seen = new Set();')), end), context);
    const secondStart = source.indexOf('function showGlobalToast(data)');
    assert.ok(secondStart >= 0);
    // Load the two functions by finding the end of showGlobalToast.
    const second = source.slice(secondStart);
    const secondEnd = second.indexOf("\n}\n");
    assert.ok(secondEnd >= 0);
    context.describe = () => ({});
    vm.runInContext('function escapeHtml(s) { return String(s); }\n' + second.slice(0, secondEnd + 3), context);
    return { context, window, toasts, notifications };
}

const origin = 'https://chat.example.com';
const fallback = origin + '/chat/4/#message-9';

test('notification links allow relative and absolute same-origin URLs', () => {
    const { context } = setup();
    assert.equal(
        context.flackNotificationLink({ link: '/search/?q=hello#top', channel_id: 4, message_id: 9 }),
        origin + '/search/?q=hello#top',
    );
    assert.equal(
        context.flackNotificationLink({ link: origin + '/bookmarks/', channel_id: 4, message_id: 9 }),
        origin + '/bookmarks/',
    );
});

test('notification links fall back to the channel for other destinations', () => {
    const { context } = setup();
    const links = [
        'https://other.example.com/page',
        '//other.example.com/page',
        String.fromCharCode(47, 92) + 'other.example.com/page',
        'http://chat.example.com/page',
        'https://chat.example.com:8443/page',
        'https://user' + String.fromCharCode(64) + 'chat.example.com/page',
        'mailto:someone@example.com',
        'file:///tmp/example',
        'http://[invalid',
        { href: '/bookmarks/' },
    ];
    for (const link of links) {
        assert.equal(
            context.flackNotificationLink({ link, channel_id: 4, message_id: 9 }),
            fallback,
            String(link),
        );
    }
    assert.equal(context.flackNotificationLink({ channel_id: 4, message_id: 9 }), fallback);
});

test('desktop and in-app notifications use only same-origin links', () => {
    const env = setup();
    env.window.handleFlackNotification({
        kind: 'message', sender: 'alice', content: 'hello', channel_id: 4, message_id: 9,
        link: 'https://other.example.com/page',
    });
    assert.equal(env.notifications.length, 1);
    env.notifications[0].onclick.call({ close() {} });
    assert.equal(env.window.location.href, fallback);

    env.window.location.href = origin + '/';
    env.toasts[0].listeners.click();
    assert.equal(env.window.location.href, fallback);
});

test('legacy toast uses only same-origin links', () => {
    const env = setup();
    env.context.showGlobalToast({
        title: 'Notice', content: 'hello', channel_id: 4, message_id: 9,
        link: 'https://other.example.com/page',
    });
    const outer = env.toasts[0];
    const toast = outer.onclick ? outer : env.toasts[env.toasts.length - 1];
    toast.onclick();
    assert.equal(env.window.location.href, fallback);
});
