// Node tests for 0.8.0 client-side rendering (run: node --test chat/js_tests/*.test.js)
// Uses headless Chrome when it is installed; otherwise the tests are skipped.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const staticDir = path.join(__dirname, '..', 'static', 'chat');
const fileUrl = (p) => 'file://' + p;

function findChrome() {
    const candidates = [
        process.env.CHROME_BIN,
        '/usr/bin/google-chrome',
        '/usr/bin/google-chrome-stable',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser',
    ].filter(Boolean);
    return candidates.find((c) => fs.existsSync(c)) || null;
}

function page() {
    const markup = '<' + 'b>x<' + '/b>';
    return `<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body>
<div id="chat-log"></div>
<div id="thread-messages"></div>
<ul id="dm-list"></ul>
<script src="${fileUrl(path.join(staticDir, 'vendor/marked-18.4.2/marked.umd.js'))}"></script>
<script src="${fileUrl(path.join(staticDir, 'vendor/dompurify-3.5.1/purify.min.js'))}"></script>
<script>
window.channelId = 1;
window.currentUser = 'alice';
window.currentUserId = 1;
window.isSuperuser = false;
window.isMod = false;
</script>
<script src="${fileUrl(path.join(staticDir, 'reconnect.js'))}"></script>
<script src="${fileUrl(path.join(staticDir, 'scroll.js'))}"></script>
<script src="${fileUrl(path.join(staticDir, 'chat.js'))}"></script>
<script src="${fileUrl(path.join(staticDir, 'global.js'))}"></script>
<pre id="results"></pre>
<script>
const results = {};
const markup = ${JSON.stringify(markup)};
try {
  createMessageElement({
    id: 11, user: markup, user_id: 2, message: 'hello', timestamp: '2026-12-30T12:00:00Z',
    attachment: { name: markup + '.txt', url: '/media/attachments/a.txt' }
  });
  const msg = document.getElementById('message-11');
  results.authorText = msg.querySelector('.user-hover').textContent;
  results.authorElements = msg.querySelectorAll('b').length;
  results.attachmentText = Array.from(msg.querySelectorAll('a')).map(a => a.textContent).join('|');

  createMessageElement({
    id: 12, user: 'bob', user_id: 3, message: 'pic', timestamp: '2026-12-30T12:00:00Z',
    attachment: { name: 'pic.png', url: 'java' + 'script:void(0)' }
  });
  const bad = document.getElementById('message-12');
  results.badAttachmentUrls = Array.from(bad.querySelectorAll('a, img')).map(el => el.getAttribute('href') || el.getAttribute('src') || '');

  handleCommandResponse({ command: markup, message: 'done', success: true });
  const cmd = document.querySelector('.command-response');
  results.commandText = cmd.textContent;
  results.commandElements = cmd.querySelectorAll('b').length;

  const links = document.createElement('div');
  links.innerHTML = renderMarkdown('[link](https://example.com)');
  results.linkRel = links.querySelector('a').getAttribute('rel');

  const classes = document.createElement('div');
  classes.innerHTML = DOMPurify.sanitize('<span class="evil">x</span><code class="language-js other">y</code><pre class="language-python">z</pre>');
  results.spanClass = classes.querySelector('span').getAttribute('class');
  results.codeClass = classes.querySelector('code').getAttribute('class');
  results.preClass = classes.querySelector('pre').getAttribute('class');

  window.appendThreadMessage({
    id: 21, user: markup, user_id: 4, message: 'reply', timestamp: '2026-12-30T12:01:00Z', parent_id: 11
  });
  const thread = document.getElementById('thread-message-21');
  results.threadAuthor = thread.querySelector('.thread-message-user').textContent;
  results.threadElements = thread.querySelectorAll('b').length;

  window.displayThreadParent(11);
  const parentName = document.querySelector('#thread-messages strong');
  results.parentName = parentName ? parentName.textContent : null;
  results.parentElements = document.querySelectorAll('#thread-messages b').length;

  window.appendLinkPreview(11, { url: 'https://example.com/', title: 'Example', image_url: 'https://example.com/i.png' });
  const img = document.querySelector('#message-11 .link-preview-card img');
  results.previewTag = img ? img.tagName : null;
  results.previewSrc = img ? img.getAttribute('src') : null;
  window.appendLinkPreview(12, { url: 'https://example.org/', title: 'Other', image_url: 'java' + 'script:void(0)' });
  const other = document.querySelector('#message-12 .link-preview-card');
  results.rejectedPreviewImages = other ? other.querySelectorAll('img').length : -1;

  handleChannelCreated({ channel_id: 9, created_by: markup, created_by_id: 5, is_dm: true });
  const dm = document.querySelector('#dm-list li');
  results.dmName = dm ? dm.querySelector('a').textContent : null;
  results.dmElements = dm ? dm.querySelectorAll('b').length : -1;
} catch (e) {
  results.error = String(e && e.stack || e);
}
document.getElementById('results').textContent = JSON.stringify(results);
</script>
</body></html>`;
}

function runPage(chrome) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'flack-m5-'));
    const file = path.join(dir, 'page.html');
    fs.writeFileSync(file, page());
    const run = spawnSync(chrome, [
        '--headless=new', '--disable-gpu', '--no-sandbox', '--allow-file-access-from-files',
        '--virtual-time-budget=4000', '--dump-dom', fileUrl(file),
    ], { encoding: 'utf8', timeout: 60000 });
    const match = /<pre id="results">([\s\S]*?)<\/pre>/.exec(run.stdout || '');
    assert.ok(match, 'browser did not write results: ' + (run.stderr || '').slice(-400));
    const decoded = match[1].replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
    return JSON.parse(decoded);
}

const chrome = findChrome();

test('chat rendering treats names, commands, and attachments as text', { skip: !chrome && 'Chrome is not installed' }, () => {
    const r = runPage(chrome);
    assert.equal(r.error, undefined, r.error);
    const markup = '<' + 'b>x<' + '/b>';
    assert.equal(r.authorText, markup);
    assert.equal(r.authorElements, 0);
    assert.ok(r.attachmentText.includes(markup), r.attachmentText);
    assert.ok(r.badAttachmentUrls.every((u) => !/^java/i.test(u)), r.badAttachmentUrls.join('|'));
    assert.ok(r.commandText.includes(markup), r.commandText);
    assert.equal(r.commandElements, 0);
    assert.equal(r.threadAuthor, markup);
    assert.equal(r.threadElements, 0);
    assert.ok(r.parentName && r.parentName.startsWith(markup), r.parentName);
    assert.equal(r.parentElements, 0);
    assert.equal(r.dmName && r.dmName.trim(), markup);
    assert.equal(r.dmElements, 0);
});

test('markdown sanitizer limits classes and sets link rel', { skip: !chrome && 'Chrome is not installed' }, () => {
    const r = runPage(chrome);
    assert.equal(r.error, undefined, r.error);
    assert.equal(r.linkRel, 'noopener noreferrer');
    assert.equal(r.spanClass, null);
    assert.equal(r.codeClass, 'language-js');
    assert.equal(r.preClass, 'language-python');
});

test('link previews render http(s) images with img', { skip: !chrome && 'Chrome is not installed' }, () => {
    const r = runPage(chrome);
    assert.equal(r.error, undefined, r.error);
    assert.equal(r.previewTag, 'IMG');
    assert.equal(r.previewSrc, 'https://example.com/i.png');
    assert.equal(r.rejectedPreviewImages, 0);
});
