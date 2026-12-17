// Node unit tests for reconnect.js (run: node --test chat/js_tests/)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const R = require(path.join(__dirname, '..', 'static', 'chat', 'reconnect.js'));

// ---- fakes -------------------------------------------------------------
class FakeClock {
    constructor() { this.t = 0; this.next = 1; this.timers = new Map(); }
    setTimeout = (fn, ms) => { const id = this.next++; this.timers.set(id, { fn, at: this.t + ms }); return id; };
    clearTimeout = (id) => { this.timers.delete(id); };
    pending() { return this.timers.size; }
    advance(ms) {
        const end = this.t + ms;
        for (;;) {
            let best = null;
            for (const [id, tm] of this.timers) {
                if (tm.at <= end && (best === null || tm.at < this.timers.get(best).at)) best = id;
            }
            if (best === null) break;
            const tm = this.timers.get(best);
            this.timers.delete(best);
            this.t = tm.at;
            tm.fn();
        }
        this.t = end;
    }
}

class FakeTarget {
    constructor() { this.listeners = {}; }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) {
        this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn);
    }
    fire(type, ev) { (this.listeners[type] || []).slice().forEach((f) => f(ev || {})); }
    count() { return Object.values(this.listeners).reduce((a, l) => a + l.length, 0); }
}

class FakeSocket {
    constructor() { this.readyState = 0; this.sent = []; this.closed = null; FakeSocket.all.push(this); }
    send(d) { this.sent.push(d); }
    close(code) { this.closed = code === undefined ? 1005 : code; this.readyState = 3; }
    open() { this.readyState = 1; if (this.onopen) this.onopen({}); }
    serverClose(code) { this.readyState = 3; if (this.onclose) this.onclose({ code }); }
    message(obj) { if (this.onmessage) this.onmessage({ data: JSON.stringify(obj) }); }
}
FakeSocket.all = [];

function setup(extra) {
    FakeSocket.all = [];
    const clock = new FakeClock();
    const win = new FakeTarget();
    const doc = new FakeTarget();
    doc.visibilityState = 'visible';
    const bannerState = { shown: 0, hidden: 0, visible: false };
    const banner = {
        show() { bannerState.shown++; bannerState.visible = true; },
        hide() { bannerState.hidden++; bannerState.visible = false; },
    };
    const events = { opens: [], messages: [], downs: [], stops: [] };
    const rc = R.createReconnector(Object.assign({
        connect: () => new FakeSocket(),
        setTimeout: clock.setTimeout,
        clearTimeout: clock.clearTimeout,
        random: () => 0.5, // zero jitter
        win, doc, banner,
        onOpen: (s, info) => events.opens.push(info.reconnected),
        onMessage: (e) => events.messages.push(JSON.parse(e.data)),
        onDown: (c) => events.downs.push(c),
        onStop: (r) => events.stops.push(r),
    }, extra || {}));
    return { clock, win, doc, bannerState, events, rc };
}

const flush = () => new Promise((r) => setImmediate(r));

// ---- backoff -----------------------------------------------------------
test('backoff schedule doubles: 1s, 2s, 4s, 8s, 16s, then caps at 30s', () => {
    const noJitter = () => 0.5;
    const got = [0, 1, 2, 3, 4, 5, 6, 10].map((n) => R.backoffDelay(n, {}, noJitter));
    assert.deepEqual(got, [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
});

test('jitter stays within +/-30% and never exceeds the 30s cap', () => {
    for (let n = 0; n < 8; n++) {
        const nominal = Math.min(30000, 1000 * Math.pow(2, n));
        for (const r of [0, 0.1, 0.25, 0.5, 0.75, 0.9, 0.999999]) {
            const d = R.backoffDelay(n, {}, () => r);
            assert.ok(d >= Math.max(100, nominal * 0.7) - 1, 'attempt ' + n + ' r=' + r + ' d=' + d);
            assert.ok(d <= Math.min(30000, nominal * 1.3) + 1, 'attempt ' + n + ' r=' + r + ' d=' + d);
            assert.ok(d <= 30000);
        }
    }
    assert.equal(R.backoffDelay(5, {}, () => 0.999999), 30000);
});

test('shouldReconnect: auth codes, intentional close and unloading do not retry', () => {
    assert.equal(R.shouldReconnect({ code: 1006 }), true);
    assert.equal(R.shouldReconnect({ code: 1011 }), true);
    assert.equal(R.shouldReconnect({ code: 1001 }), true);
    assert.equal(R.shouldReconnect({ code: 1000 }), true); // server-side normal close, not navigating
    assert.equal(R.shouldReconnect({ code: 4401 }), false);
    assert.equal(R.shouldReconnect({ code: 4403 }), false);
    assert.equal(R.shouldReconnect({ code: 1006, unloading: true }), false);
    assert.equal(R.shouldReconnect({ code: 1000, unloading: true }), false);
    assert.equal(R.shouldReconnect({ code: 1006, intentional: true }), false);
});

// ---- reconnector -------------------------------------------------------
test('reconnects with increasing backoff after unexpected closes', () => {
    const { clock, rc } = setup();
    rc.start();
    assert.equal(FakeSocket.all.length, 1);
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(1006);
    assert.equal(rc.hasPendingRetry(), true);
    clock.advance(999);
    assert.equal(FakeSocket.all.length, 1);
    clock.advance(1);
    assert.equal(FakeSocket.all.length, 2);
    // Fails before opening -> next delay 2s, then 4s
    FakeSocket.all[1].serverClose(1006);
    clock.advance(1999);
    assert.equal(FakeSocket.all.length, 2);
    clock.advance(1);
    assert.equal(FakeSocket.all.length, 3);
    FakeSocket.all[2].serverClose(1006);
    clock.advance(3999);
    assert.equal(FakeSocket.all.length, 3);
    clock.advance(1);
    assert.equal(FakeSocket.all.length, 4);
});

test('backoff is capped at 30s across many failures', () => {
    const { clock, rc } = setup();
    rc.start();
    let created = 1;
    for (let i = 0; i < 12; i++) {
        FakeSocket.all[FakeSocket.all.length - 1].serverClose(1006);
        clock.advance(30000);
        assert.equal(FakeSocket.all.length, created + 1);
        created++;
    }
    FakeSocket.all[FakeSocket.all.length - 1].serverClose(1006);
    clock.advance(29999);
    assert.equal(FakeSocket.all.length, created);
    clock.advance(1);
    assert.equal(FakeSocket.all.length, created + 1);
});

test('auth close codes 4401/4403 stop reconnecting', () => {
    for (const code of [4401, 4403]) {
        const { clock, rc, events } = setup();
        rc.start();
        FakeSocket.all[0].open();
        FakeSocket.all[0].serverClose(code);
        clock.advance(120000);
        assert.equal(FakeSocket.all.length, 1, 'code ' + code);
        assert.equal(rc.isStopped(), true);
        assert.deepEqual(events.stops, ['auth']);
    }
});

test('beforeunload / pagehide stop reconnecting; bfcache restore reconnects', () => {
    const { clock, win, rc } = setup();
    rc.start();
    FakeSocket.all[0].open();
    win.fire('beforeunload');
    FakeSocket.all[0].serverClose(1006);
    clock.advance(120000);
    assert.equal(FakeSocket.all.length, 1);

    const b = setup();
    b.rc.start();
    FakeSocket.all[0].open();
    b.win.fire('pagehide', { persisted: true });
    FakeSocket.all[0].serverClose(1006);
    b.clock.advance(120000);
    assert.equal(FakeSocket.all.length, 1);
    b.win.fire('pageshow', { persisted: true });
    assert.equal(FakeSocket.all.length, 2);
    assert.equal(b.rc.isUnloading(), false);
});

test('explicit stop (logout) prevents reconnect and removes listeners', () => {
    const { clock, win, doc, rc } = setup();
    rc.start();
    FakeSocket.all[0].open();
    assert.equal(rc.listenersBound(), true);
    rc.stop(false);
    FakeSocket.all[0].serverClose(1000);
    clock.advance(120000);
    win.fire('online');
    assert.equal(FakeSocket.all.length, 1);
    assert.equal(win.count() + doc.count(), 0);
});

test('window "online" retries immediately and resets backoff', () => {
    const { clock, win, rc } = setup();
    rc.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(1006);
    clock.advance(1000);
    FakeSocket.all[1].serverClose(1006);
    clock.advance(2000);
    FakeSocket.all[2].serverClose(1006); // next delay would be 4s
    assert.equal(FakeSocket.all.length, 3);
    win.fire('online');
    assert.equal(FakeSocket.all.length, 4); // immediate
    assert.equal(rc.hasPendingRetry(), false); // old timer cancelled
    FakeSocket.all[3].serverClose(1006);
    clock.advance(1000); // backoff restarted at 1s
    assert.equal(FakeSocket.all.length, 5);
});

test('visibilitychange to visible retries immediately; hidden does nothing', () => {
    const { clock, doc, rc } = setup();
    rc.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(1006);
    doc.visibilityState = 'hidden';
    doc.fire('visibilitychange');
    assert.equal(FakeSocket.all.length, 1);
    doc.visibilityState = 'visible';
    doc.fire('visibilitychange');
    assert.equal(FakeSocket.all.length, 2);
    // While connected, visibility changes do not open extra sockets.
    FakeSocket.all[1].open();
    doc.fire('visibilitychange');
    assert.equal(FakeSocket.all.length, 2);
    clock.advance(60000);
    assert.equal(FakeSocket.all.length, 2);
});

test('clean reconnect: no duplicate sockets, timers, or message delivery', () => {
    const { clock, rc, events, win } = setup();
    rc.start();
    rc.start(); // idempotent: an in-flight socket is not duplicated
    assert.equal(FakeSocket.all.length, 1);
    const first = FakeSocket.all[0];
    first.open();
    first.serverClose(1006);
    clock.advance(1000);
    const second = FakeSocket.all[1];
    second.open();
    // Late events from the old socket are detached/ignored.
    assert.equal(first.onclose, null);
    second.message({ type: 'notification' });
    assert.equal(events.messages.length, 1);
    assert.deepEqual(events.opens, [false, true]);
    // Only the stable timer remains pending while connected.
    assert.equal(clock.pending(), 1);
    // Repeated online events while open never create sockets.
    win.fire('online');
    win.fire('online');
    assert.equal(FakeSocket.all.length, 2);
});

test('banner shows only after ~2.5s disconnected and clears on reconnect', () => {
    const { clock, rc, bannerState } = setup();
    rc.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(1006);
    clock.advance(1000);
    FakeSocket.all[1].serverClose(1006); // brief blip retries
    clock.advance(1400);
    assert.equal(bannerState.visible, false);
    clock.advance(200);
    assert.equal(bannerState.visible, true);
    assert.equal(bannerState.shown, 1);
    clock.advance(600);
    FakeSocket.all[2].open();
    assert.equal(bannerState.visible, false);
});

test('brief blip that reconnects within 2.5s never shows the banner', () => {
    const { clock, rc, bannerState } = setup();
    rc.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(1006);
    clock.advance(1000);
    FakeSocket.all[1].open();
    clock.advance(10000);
    assert.equal(bannerState.shown, 0);
});

test('banner is not shown after an auth close', () => {
    const { clock, rc, bannerState } = setup();
    rc.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].serverClose(4401);
    clock.advance(10000);
    assert.equal(bannerState.shown, 0);
});

test('failed handshake + logged-out session stops retrying', async () => {
    const { clock, rc, events } = setup({ checkSession: () => Promise.resolve(false) });
    rc.start();
    FakeSocket.all[0].serverClose(1006); // never opened
    await flush();
    clock.advance(120000);
    assert.equal(FakeSocket.all.length, 1);
    assert.deepEqual(events.stops, ['logged-out']);
});

test('failed handshake while server is restarting keeps retrying', async () => {
    const { clock, rc } = setup({ checkSession: () => Promise.resolve(true) });
    rc.start();
    FakeSocket.all[0].serverClose(1006);
    await flush();
    clock.advance(1000);
    assert.equal(FakeSocket.all.length, 2);
});

test('sessionChecker treats login redirect as logged out, network error as still valid', async () => {
    const mk = (impl) => R.sessionChecker({ fetch: impl, location: { href: 'https://chat.example.com/' } });
    assert.equal(await mk(async () => ({ status: 200, redirected: true, url: 'https://chat.example.com/login/?next=/' }))(), false);
    assert.equal(await mk(async () => ({ status: 200, redirected: false, url: 'https://chat.example.com/' }))(), true);
    assert.equal(await mk(async () => { throw new Error('down'); })(), true);
});
