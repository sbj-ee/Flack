"""Local-time timestamp tests (v0.4.1).

Server-rendered timestamps are <time class="local-time"> elements carrying an
ISO-8601 UTC datetime attribute plus a UTC fallback; WebSocket/JSON payloads
carry ISO-8601 UTC timestamps; and the shared browser formatter in global.js
renders both the same way in the viewer's timezone (checked with Node under
TZ=America/Chicago and TZ=UTC).
"""
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone as dt_timezone

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from asgi import application

from .middleware import AGE_GATE_COOKIE
from .models import Channel, Message, MessageBookmark, ScheduledMessage, UserStatus
from .templatetags.chat_extras import iso_utc, utc_datetime, utc_full, utc_time
from .test_utils import PresenceTestCase, aclose

TIME_RE = re.compile(r'<time\b[^>]*class="[^"]*\blocal-time\b[^"]*"[^>]*>', re.I)
DT_RE = re.compile(r'datetime="([^"]+)"')
ISO_UTC_RE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00$')

WHEN = datetime(2026, 12, 17, 18, 41, tzinfo=dt_timezone.utc)


def _client(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


def _time_tags(html):
    return TIME_RE.findall(html)


class UtcFilterTests(TestCase):
    def test_iso_utc_is_utc_with_offset(self):
        self.assertEqual(iso_utc(WHEN), '2026-12-17T18:41:00+00:00')
        chicago = WHEN.astimezone(dt_timezone(timedelta(hours=-6)))
        self.assertEqual(iso_utc(chicago), '2026-12-17T18:41:00+00:00')

    def test_iso_utc_treats_naive_as_current_timezone(self):
        naive = datetime(2026, 12, 17, 12, 41)  # America/Chicago default
        with timezone.override('America/Chicago'):
            self.assertEqual(iso_utc(naive), '2026-12-17T18:41:00+00:00')

    def test_utc_fallbacks_are_labeled(self):
        self.assertEqual(utc_time(WHEN), '6:41 PM UTC')
        self.assertEqual(utc_datetime(WHEN), 'Dec 17, 2026, 6:41 PM UTC')
        self.assertEqual(utc_full(WHEN), 'Thursday, December 17, 2026 at 6:41 PM UTC')


class RenderedTimeElementTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.general = Channel.objects.create(name='general')
        self.msg = Message.objects.create(channel=self.general, user=self.bob, content='hello world')
        Message.objects.filter(id=self.msg.id).update(timestamp=WHEN)
        self.msg.refresh_from_db()
        self.pinned = Message.objects.create(
            channel=self.general, user=self.bob, content='pinned note', is_pinned=True)
        MessageBookmark.objects.create(user=self.alice, message=self.msg)

    def _assert_tags(self, html, minimum=1):
        tags = _time_tags(html)
        self.assertGreaterEqual(len(tags), minimum, html[:500])
        for tag in tags:
            m = DT_RE.search(tag)
            self.assertIsNotNone(m, tag)
            self.assertRegex(m.group(1), ISO_UTC_RE, tag)
            self.assertIn('data-time-format=', tag)
            self.assertIn('title="', tag)
        return tags

    def test_chat_room_history_and_pinned(self):
        html = _client(self.alice).get(reverse('chat_room', args=[self.general.id])).content.decode()
        tags = self._assert_tags(html, 2)
        self.assertIn('datetime="2026-12-17T18:41:00+00:00"', ''.join(tags))
        self.assertIn('>6:41 PM UTC</time>', html)

    def test_older_history_partial(self):
        newer = Message.objects.create(channel=self.general, user=self.bob, content='newer')
        resp = _client(self.alice).get(
            reverse('load_older_messages', args=[self.general.id]) + '?before=%d' % newer.id)
        self.assertEqual(resp.status_code, 200)
        self._assert_tags(resp.json()['html'], 1)

    def test_search_results(self):
        html = _client(self.alice).get(reverse('search_messages') + '?q=hello').content.decode()
        tags = self._assert_tags(html, 1)
        self.assertTrue(any('data-time-format="datetime"' in t for t in tags), tags)
        self.assertIn('Dec 17, 2026, 6:41 PM UTC', html)
        self.assertNotIn('2026 18:41<', html)

    def test_bookmarks(self):
        html = _client(self.alice).get(reverse('bookmarks')).content.decode()
        self._assert_tags(html, 1)
        self.assertIn('6:41 PM UTC', html)

    def test_admin_dashboard(self):
        admin = User.objects.create_superuser('adm', '', 'Adm1n!pass')  # pragma: allowlist secret
        User.objects.filter(id=self.bob.id).update(last_login=WHEN)
        html = _client(admin).get(reverse('custom_admin')).content.decode()
        tags = self._assert_tags(html, 1)
        self.assertTrue(any('datetime="2026-12-17T18:41:00+00:00"' in t for t in tags), tags)
        self.assertIn('data-last-login="2026-12-17T18:41:00+00:00"', html)
        self.assertRegex(html, r'data-joined="\d{4}-\d{2}-\d{2}T[^"]+\+00:00"')

    def test_base_exposes_profile_timezone_and_assets(self):
        UserStatus.objects.update_or_create(user=self.alice, defaults={'timezone': 'America/Denver'})
        html = _client(self.alice).get(reverse('channel_list')).content.decode()
        self.assertIn('data-user-timezone="America/Denver"', html)
        self.assertIn('chat/global.js?v=15', html)
        room = _client(self.alice).get(reverse('chat_room', args=[self.general.id])).content.decode()
        self.assertIn('chat/chat.js?v=35', room)

    def test_version_is_0_4_0(self):
        with open(os.path.join(settings.BASE_DIR, 'VERSION')) as fh:
            self.assertEqual(fh.read().strip(), '0.7.1')
        if not os.environ.get('FLACK_VERSION'):
            self.assertEqual(self.client.get('/health/').json()['version'], '0.7.1')


async def _connect(user, path):
    comm = WebsocketCommunicator(application, path)
    comm.scope['user'] = user
    connected, _ = await comm.connect()
    assert connected, path
    return comm


async def _drain(comm, timeout=0.4):
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out


class PayloadTimestampTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.general = Channel.objects.create(name='general')

    async def _chat_messages(self, action):
        listener = await _connect(self.alice, 'ws/chat/%d/' % self.general.id)
        try:
            await _drain(listener, 0.2)
            result = action()
            if hasattr(result, '__await__'):
                await result
            return [m for m in await _drain(listener) if 'timestamp' in m and 'id' in m]
        finally:
            await aclose(listener)

    async def test_ws_new_message_timestamp_is_utc_iso(self):
        async def send():
            sender = await _connect(self.bob, 'ws/chat/%d/' % self.general.id)
            try:
                await sender.send_json_to({'command': 'new_message', 'message': 'live'})
                await _drain(sender, 0.3)
            finally:
                await aclose(sender)
        msgs = await self._chat_messages(send)
        self.assertTrue(msgs, msgs)
        for m in msgs:
            self.assertRegex(m['timestamp'], ISO_UTC_RE)

    async def test_http_send_message_broadcast_timestamp_is_utc_iso(self):
        def post():
            r = _client(self.bob).post(reverse('send_message'),
                                       {'channel': self.general.id, 'content': 'via http'})
            assert r.status_code == 200
        msgs = await self._chat_messages(lambda: database_sync_to_async(post)())
        self.assertTrue(msgs, msgs)
        for m in msgs:
            self.assertRegex(m['timestamp'], ISO_UTC_RE)

    async def test_scheduled_message_timestamp_is_utc_iso(self):
        from .scheduler import send_scheduled_message

        def fire():
            sm = ScheduledMessage.objects.create(
                channel=self.general, user=self.bob, content='later',
                scheduled_for=timezone.now() - timedelta(seconds=1))
            send_scheduled_message(sm.id)
        msgs = await self._chat_messages(lambda: database_sync_to_async(fire)())
        self.assertTrue(msgs, msgs)
        for m in msgs:
            self.assertRegex(m['timestamp'], ISO_UTC_RE)

    def test_thread_replies_timestamp_is_utc_iso(self):
        parent = Message.objects.create(channel=self.general, user=self.bob, content='parent')
        reply = Message.objects.create(channel=self.general, user=self.alice, content='reply', parent=parent)
        Message.objects.filter(id=reply.id).update(timestamp=WHEN)
        resp = _client(self.alice).get(reverse('get_replies', args=[parent.id]))
        self.assertEqual(resp.status_code, 200)
        replies = resp.json()['replies']
        self.assertEqual(replies[0]['timestamp'], '2026-12-17T18:41:00+00:00')


class SlashCommandTimeTests(TestCase):
    def test_scheduled_list_uses_profile_timezone_or_utc(self):
        from .commands import _format_for_user
        bob = User.objects.create_user('bob', password='pw')
        self.assertEqual(_format_for_user(WHEN, bob, 'scheduled_list'), '6:41 PM, Dec 17 UTC')
        UserStatus.objects.update_or_create(user=bob, defaults={'timezone': 'America/Chicago'})
        self.assertEqual(_format_for_user(WHEN, bob, 'scheduled_list'), '12:41 PM, Dec 17')


NODE_HARNESS = r'''
// Freeze the clock so these fixed December 17 timestamps remain "today".
class FixedDate extends Date {
  constructor(...args) {
    if (args.length === 0) super('2026-12-17T20:00:00+00:00');
    else super(...args);
  }
  static now() { return Date.parse('2026-12-17T20:00:00+00:00'); }
}
globalThis.Date = FixedDate;
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('// Local-time rendering for <time');
if (start < 0) { console.error('formatter not found'); process.exit(2); }
const end = src.indexOf('\n})();', start) + 5;
const code = src.slice(start, end);

function makeTime(iso, fmt, text) {
  const attrs = { datetime: iso, 'data-time-format': fmt, title: 'server' };
  return {
    attrs, textContent: text, className: 'message-time local-time',
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    setAttribute(k, v) { attrs[k] = String(v); },
    matches(sel) { return sel.indexOf('time.local-time') === 0; },
    querySelector() { return null; },
  };
}
const serverTime = makeTime('2026-12-17T18:41:00+00:00', 'smart', '6:41 PM UTC');
const serverDateTime = makeTime('2026-12-17T18:41:00+00:00', 'datetime', 'Dec 17, 2026, 6:41 PM UTC');
const message = {
  attrs: { 'data-day': '2026-12-17' },
  getAttribute(k) { return this.attrs[k]; },
  setAttribute(k, v) { this.attrs[k] = v; },
  querySelector() { return serverTime; },
};
global.document = {
  readyState: 'complete',
  documentElement: { getAttribute: () => '' },
  addEventListener() {},
  querySelectorAll(sel) {
    if (sel.indexOf('time.local-time') === 0) return [serverTime, serverDateTime];
    if (sel.indexOf('.message[data-day]') === 0) return [message];
    return [];
  },
  createElement() { return makeTime('', 'smart', ''); },
};
global.window = global;
eval(code);

const iso = '2026-12-17T18:41:00+00:00';
const live = window.formatLocalTimestamp(iso, 'smart');
const liveEl = window.localTimeElement(iso, 'smart', 'message-time');
console.log(JSON.stringify({
  hydratedSmart: serverTime.textContent,
  hydratedSmartTitle: serverTime.attrs.title,
  hydratedDatetime: serverDateTime.textContent,
  live: live.text,
  liveTitle: live.full,
  liveElement: liveEl.textContent,
  liveElementDatetime: liveEl.attrs.datetime,
  dayKey: message.attrs['data-day'],
  naiveTreatedAsUtc: window.formatLocalTimestamp('2026-12-17 18:41:00', 'time').text,
  time: window.formatLocalTimestamp(iso, 'time').text,
  date: window.formatLocalTimestamp(iso, 'date').text,
}));
'''


class NodeLocalTimeFormatterTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.node = shutil.which('node')

    def _run(self, tz):
        if not self.node:
            self.skipTest('node is not installed')
        base = settings.BASE_DIR
        harness = os.path.join(base, 'chat', 'testdata', '_local_time_harness.js')
        os.makedirs(os.path.dirname(harness), exist_ok=True)
        with open(harness, 'w') as fh:
            fh.write(NODE_HARNESS)
        self.addCleanup(lambda: os.path.exists(harness) and os.remove(harness))
        env = dict(os.environ, TZ=tz)
        out = subprocess.run(
            [self.node, harness, os.path.join(base, 'chat', 'static', 'chat', 'global.js')],
            capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_chicago_renders_local_time_identically(self):
        r = self._run('America/Chicago')
        self.assertEqual(r['hydratedSmart'], '12:41 PM')
        self.assertEqual(r['live'], '12:41 PM')
        self.assertEqual(r['liveElement'], '12:41 PM')
        self.assertEqual(r['hydratedDatetime'], 'Dec 17, 2026, 12:41 PM')
        self.assertEqual(r['naiveTreatedAsUtc'], '12:41 PM')
        self.assertEqual(r['time'], '12:41 PM')
        self.assertEqual(r['dayKey'], '2026-12-17')
        self.assertIn('12:41 PM', r['hydratedSmartTitle'])
        self.assertEqual(r['hydratedSmartTitle'], r['liveTitle'])

    def test_utc_renders_utc_time_identically(self):
        r = self._run('UTC')
        self.assertEqual(r['hydratedSmart'], '6:41 PM')
        self.assertEqual(r['live'], '6:41 PM')
        self.assertEqual(r['liveElement'], '6:41 PM')
        self.assertEqual(r['hydratedDatetime'], 'Dec 17, 2026, 6:41 PM')

    def test_hydrated_and_live_match_in_both_zones(self):
        for tz in ('America/Chicago', 'UTC', 'Asia/Tokyo'):
            r = self._run(tz)
            self.assertEqual(r['hydratedSmart'], r['live'], tz)
            self.assertEqual(r['hydratedSmart'], r['liveElement'], tz)
