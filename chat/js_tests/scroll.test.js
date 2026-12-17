// Node unit tests for scroll.js (run: node --test chat/js_tests/*.test.js)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const S = require(path.join(__dirname, '..', 'static', 'chat', 'scroll.js'));

class Target {
    constructor() { this.listeners = {}; }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    fire(type, ev) { (this.listeners[type] || []).slice().forEach((f) => f(ev || {})); }
}

// Minimal stand-in for #chat-log: clamps scrollTop like a real element.
class FakeLog extends Target {
    constructor(scrollHeight, clientHeight) {
        super();
        this._scrollHeight = scrollHeight;
        this.clientHeight = clientHeight;
        this._top = 0;
    }
    get scrollHeight() { return this._scrollHeight; }
    set scrollHeight(v) { this._scrollHeight = v; this.scrollTop = this._top; }
    get scrollTop() { return this._top; }
    set scrollTop(v) { this._top = Math.max(0, Math.min(v, this._scrollHeight - this.clientHeight)); }
    get maxTop() { return this._scrollHeight - this.clientHeight; }
    grow(px) { this.scrollHeight = this._scrollHeight + px; }
}

class FakeButton extends Target {
    constructor() { super(); this.hidden = true; this.textContent = ''; }
}

function setup(scrollHeight = 3000, clientHeight = 500) {
    const log = new FakeLog(scrollHeight, clientHeight);
    const jump = new FakeButton();
    const ctl = S.createController({ log, jumpButton: jump, win: null });
    ctl.attach();
    return { log, jump, ctl };
}

function userScrollTo(log, top) {
    log.scrollTop = top;
    log.fire('scroll');
}

test('helpers: distanceFromBottom / isNearBottom / shouldAutoScroll', () => {
    assert.equal(S.NEAR_BOTTOM_PX, 100);
    assert.equal(S.distanceFromBottom({ scrollHeight: 1000, scrollTop: 400, clientHeight: 500 }), 100);
    assert.equal(S.isNearBottom({ scrollHeight: 1000, scrollTop: 400, clientHeight: 500 }), true);
    assert.equal(S.isNearBottom({ scrollHeight: 1000, scrollTop: 399, clientHeight: 500 }), false);
    assert.equal(S.isNearBottom({ scrollHeight: 1000, scrollTop: 300, clientHeight: 500 }, 200), true);
    assert.equal(S.shouldAutoScroll(true, false), true);
    assert.equal(S.shouldAutoScroll(false, true), true);
    assert.equal(S.shouldAutoScroll(false, false), false);
});

test('initial load pins to the latest message (bottom)', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    assert.equal(log.scrollTop, log.maxTop);
    assert.equal(ctl.isPinned(), true);
    assert.equal(jump.hidden, true);
});

test('image-load re-pin keeps the bottom while the user has not scrolled up', async () => {
    const { log, ctl } = setup();
    ctl.pin();
    log.grow(300); // an attachment image finishes loading
    log.fire('load');
    assert.equal(log.scrollTop, log.maxTop);
    log.grow(120); // link preview appended
    ctl.onContentChanged();
    assert.equal(log.scrollTop, log.maxTop);
    await new Promise((r) => setTimeout(r, 5));
    log.fire('scroll'); // our own programmatic scroll event must not unpin
    assert.equal(ctl.isPinned(), true);
});

test('does not fight the user after a manual scroll-up', () => {
    const { log, ctl } = setup();
    ctl.pin();
    userScrollTo(log, 800);
    assert.equal(ctl.isPinned(), false);
    assert.equal(ctl.userScrolledUp(), true);
    log.grow(400); // late image load above/below
    log.fire('load');
    ctl.onContentChanged();
    assert.equal(log.scrollTop, 800);
});

test('new message near the bottom auto-scrolls', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    userScrollTo(log, log.maxTop - 60); // within ~100px of the bottom
    assert.equal(ctl.onNewMessage({ self: false }), 'scrolled');
    assert.equal(log.scrollTop, log.maxTop);
    assert.equal(jump.hidden, true);
});

test('new message while reading history shows "Jump to latest" and does not move the view', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    userScrollTo(log, 500);
    log.grow(80);
    assert.equal(ctl.onNewMessage({ self: false }), 'jump-shown');
    assert.equal(log.scrollTop, 500);
    assert.equal(jump.hidden, false);
    assert.match(jump.textContent, /Jump to latest/);
    assert.match(jump.textContent, /1 new/);
    log.grow(80);
    ctl.onNewMessage({ self: false });
    assert.match(jump.textContent, /2 new/);
    assert.equal(log.scrollTop, 500);
});

test('own message always jumps to the bottom, even from history', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    userScrollTo(log, 500);
    log.grow(60);
    ctl.onNewMessage({ self: false });
    assert.equal(jump.hidden, false);
    log.grow(60);
    assert.equal(ctl.onNewMessage({ self: true }), 'scrolled');
    assert.equal(log.scrollTop, log.maxTop);
    assert.equal(jump.hidden, true);
});

test('"Jump to latest" click scrolls to the bottom and clears the button', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    userScrollTo(log, 500);
    log.grow(80);
    ctl.onNewMessage({ self: false });
    assert.equal(jump.hidden, false);
    let prevented = false;
    jump.fire('click', { preventDefault() { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(log.scrollTop, log.maxTop);
    assert.equal(jump.hidden, true);
    assert.equal(ctl.isPinned(), true);
});

test('scrolling back to the bottom clears "Jump to latest" and re-pins', () => {
    const { log, jump, ctl } = setup();
    ctl.pin();
    userScrollTo(log, 500);
    log.grow(80);
    ctl.onNewMessage({ self: false });
    assert.equal(jump.hidden, false);
    userScrollTo(log, log.maxTop - 20);
    assert.equal(jump.hidden, true);
    assert.equal(ctl.isPinned(), true);
    log.grow(200);
    log.fire('load');
    assert.equal(log.scrollTop, log.maxTop);
});

test('#message-<id> deep link: released pin is preserved when images load', () => {
    const { log, ctl } = setup();
    // chat.js lands on the deep-linked message, then releases the pin.
    ctl.releasePin();
    log.scrollTop = 900;
    log.grow(500); // images around the target finish loading
    log.fire('load');
    ctl.onContentChanged();
    assert.equal(log.scrollTop, 900);
    assert.equal(ctl.isPinned(), false);
});

test('short logs that fit without scrolling stay pinned', () => {
    const { log, ctl } = setup(400, 500);
    ctl.pin();
    assert.equal(ctl.nearBottom(), true);
    log.grow(50);
    log.fire('scroll');
    assert.equal(ctl.isPinned(), true);
});
