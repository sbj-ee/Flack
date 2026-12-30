// Node unit tests for reaction and hover card rendering (run: node --test chat/js_tests/*.test.js)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = (name) => fs.readFileSync(path.join(__dirname, '..', 'static', 'chat', name), 'utf8');
function between(src, start, end) {
    const a = src.indexOf(start);
    const b = src.indexOf(end, a + start.length);
    assert.ok(a >= 0 && b > a, start);
    return src.slice(a, b);
}

class Node {
    constructor(tag, text) {
        this.tag = tag;
        this.nodeText = text || '';
        this.children = [];
        this.dataset = {};
        this.attrs = {};
        this.style = {};
        this.className = '';
        this.parent = null;
    }
    get classList() {
        const self = this;
        return {
            add(c) { self.className += ' ' + c; },
            contains(c) { return self.className.split(' ').includes(c); },
        };
    }
    get textContent() {
        return this.tag === '#text' ? this.nodeText : this.children.map(c => c.textContent).join('');
    }
    set textContent(v) {
        this.children = [];
        this.appendChild(new Node('#text', String(v)));
    }
    set innerHTML(v) { throw new Error('Unexpected HTML assignment'); }
    set innerText(v) { this.textContent = v; }
    get innerText() { return this.textContent; }
    appendChild(c) {
        if (c.tag === '#fragment') {
            for (const child of c.children.slice()) this.appendChild(child);
            return c;
        }
        c.parent = this;
        this.children.push(c);
        return c;
    }
    replaceChildren(...cs) {
        this.children = [];
        cs.forEach(c => this.appendChild(c));
    }
    setAttribute(k, v) { this.attrs[k] = v; }
    querySelector(sel) {
        for (const c of this.children) {
            if (sel === '.count' && c.classList.contains('count')) return c;
            const found = c.querySelector(sel);
            if (found) return found;
        }
        return null;
    }
    closest(sel) {
        for (let n = this; n; n = n.parent) {
            if (sel === '.reactions-container' && n.classList.contains('reactions-container')) return n;
            if (sel === '.reactions-container .reaction-badge' && n.classList.contains('reaction-badge')) {
                if (n.parent && n.parent.closest('.reactions-container')) return n;
            }
        }
        return null;
    }
    all(tag) {
        let out = this.tag === tag ? [this] : [];
        for (const c of this.children) out = out.concat(c.all(tag));
        return out;
    }
    addEventListener() {}
}

function setup() {
    const container = new Node('div');
    container.className = 'reactions-container';
    container.id = 'reactions-5';
    const listeners = {};
    const document = {
        body: new Node('body'),
        createElement: (tag) => new Node(tag),
        createTextNode: (text) => new Node('#text', text),
        createDocumentFragment: () => new Node('#fragment'),
        getElementById: (id) => id === container.id ? container : null,
        addEventListener: (type, fn) => { listeners[type] = fn; },
    };
    const sent = [];
    const window = { currentUserId: 1, currentUser: 'alice' };
    window.addReaction = (id, emoji) => sent.push(['add', id, emoji]);
    window.removeReaction = (id, emoji) => sent.push(['remove', id, emoji]);
    const chat = read('chat.js');
    const global = read('global.js');
    const ctx = vm.createContext({ document, window, setTimeout, clearTimeout });
    vm.runInContext(
        between(chat, 'window.handleReactionClick = function', '// Ensure we don') +
        '\n' + between(chat, "    document.addEventListener('click', function (event) {", '    // Chat-room socket'),
        ctx);
    vm.runInContext(between(chat, 'function checkMentions', '// Wrap the current selection'), ctx);
    return { ctx, document, window, container, listeners, sent, global };
}

test('live reactions render as text and delegated clicks toggle them', () => {
    const t = setup();
    const text = '<b>x</b>';
    t.window.updateReactionUI(5, text, 'add', 2);
    assert.equal(t.container.children.length, 1);
    const badge = t.container.children[0];
    assert.equal(badge.textContent, text + '1');
    assert.equal(badge.all('b').length, 0);
    assert.equal(badge.onclick, undefined);

    const count = badge.querySelector('.count');
    t.listeners.click({ target: count });
    badge.classList.add('user-reacted');
    t.listeners.click({ target: count });
    assert.deepEqual(t.sent, [['add', 5, text], ['remove', 5, text]]);
});

test('hover card builds its content from DOM nodes', () => {
    const t = setup();
    vm.runInContext(between(t.global, '    function render(d) {', '    function position(target) {'), t.ctx);
    const render = vm.runInContext('render', t.ctx);

    const card = new Node('div');
    card.replaceChildren(render({
        username: '<b>x</b>', initial: '<', avatar_url: '',
        is_superuser: true, online: true,
        status_emoji: '🌴', status_message: '<b>y</b>', member_since: 'Dec 2026',
    }));
    assert.equal(card.all('b').length, 0);
    assert.equal(card.all('img').length, 0);
    assert.ok(card.textContent.includes('<b>x</b>'));
    assert.ok(card.textContent.includes('ADMIN'));
    assert.ok(card.textContent.includes('<b>y</b>'));
    assert.ok(card.textContent.includes('Member since Dec 2026'));

    card.replaceChildren(render({
        username: 'bob', avatar_url: '/static/chat/images/avatars/alien_blue.png',
        is_staff: true, online: false, member_since: 'Jan 2026',
    }));
    const images = card.all('img');
    assert.equal(images.length, 1);
    assert.equal(images[0].attrs.src, '/static/chat/images/avatars/alien_blue.png');
    assert.ok(card.textContent.includes('MOD'));
    assert.ok(card.textContent.includes('Offline'));
});

test('mention detection matches username punctuation literally', () => {
    const t = setup();
    const classes = new Set();
    const message = { classList: { add: (c) => classes.add(c) } };
    t.window.currentUser = 'a.b';
    t.ctx.checkMentions('hello @axb', message);
    assert.equal(classes.size, 0);
    t.ctx.checkMentions('hello @a.b', message);
    assert.equal(classes.size, 1);
});
