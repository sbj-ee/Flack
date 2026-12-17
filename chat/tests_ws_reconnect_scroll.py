"""WebSocket auto-reconnect + presence re-sync and reliable auto-scroll (v0.5.1)."""
import json
import os
import re

from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client

from asgi import application

from .models import Channel
from . import consumers
from .test_utils import PresenceTestCase, aclose

BASE = settings.BASE_DIR


def _read(*parts):
    with open(os.path.join(BASE, *parts)) as fh:
        return fh.read()


class TemplateAndCacheBusterTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('alice', password='pw')
        self.other = User.objects.create_user('bob', password='pw')
        self.channel = Channel.objects.create(name='general')
        self.dm = Channel.objects.create(name='dm-alice-bob', is_private=True)
        self.dm.members.add(self.user, self.other)
        self.client = Client()
        self.client.force_login(self.user)

    def test_version_bumped(self):
        self.assertEqual(_read('VERSION').strip(), '0.5.1')

    def test_base_loads_reconnect_before_global(self):
        html = self.client.get('/').content.decode()
        self.assertIn('chat/reconnect.js?v=1', html)
        self.assertIn('chat/global.js?v=13', html)
        self.assertIn('chat/style.css?v=28', html)
        self.assertLess(html.index('chat/reconnect.js'), html.index('chat/global.js'))

    def _room(self, channel):
        resp = self.client.get(f'/chat/{channel.id}/')
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_room_loads_reconnect_and_scroll_before_chat_js(self):
        for ch in (self.channel, self.dm):
            html = self._room(ch)
            self.assertIn('chat/reconnect.js?v=1', html)
            self.assertIn('chat/scroll.js?v=1', html)
            self.assertIn('chat/chat.js?v=33', html)
            self.assertLess(html.index('chat/scroll.js'), html.index('chat/chat.js?v=33'))

    def test_room_wraps_chat_log_for_jump_button(self):
        html = self._room(self.channel)
        self.assertRegex(html, r'<div class="chat-log-wrap">\s*<div id="chat-log"')

    def test_style_version_matches_pwa(self):
        from chat import pwa
        self.assertEqual(pwa.STYLE_VERSION, '28')
        self.assertIn('?v=28', _read('chat', 'templates', 'chat', 'offline.html'))

    def test_new_markup_is_csp_safe(self):
        # Banner and jump button are created by JS with classes only.
        for name in ('reconnect.js', 'scroll.js'):
            src = _read('chat', 'static', 'chat', name)
            self.assertNotIn('.style.', src, name)
            self.assertNotIn('cssText', src, name)
            self.assertNotIn('setAttribute(\'style\'', src, name)
        reconnect = _read('chat', 'static', 'chat', 'reconnect.js')
        self.assertIn("el.className = 'reconnect-banner'", reconnect)
        chat = _read('chat', 'static', 'chat', 'chat.js')
        self.assertIn("jump.className = 'jump-to-latest'", chat)
        css = _read('chat', 'static', 'chat', 'style.css')
        for sel in ('.reconnect-banner', '.jump-to-latest', '.chat-log-wrap', '.container.chat-page'):
            self.assertIn(sel, css)

    def test_clients_use_reconnect_module_and_drop_fixed_retries(self):
        g = _read('chat', 'static', 'chat', 'global.js')
        c = _read('chat', 'static', 'chat', 'chat.js')
        self.assertIn('FlackReconnect.createReconnector', g)
        self.assertIn('FlackReconnect.createReconnector', c)
        self.assertNotIn('setTimeout(connectGlobalSocket, 3000)', g)
        self.assertNotIn('Reconnecting in 2 seconds', c)
        self.assertIn("command: 'presence_sync'", g)
        self.assertIn("command: 'presence_sync'", c)

    def test_chat_opens_at_latest_not_unread_divider(self):
        c = _read('chat', 'static', 'chat', 'chat.js')
        self.assertIn('initChatScroll(chatLogEl)', c)
        self.assertNotIn("unreadDivider.scrollIntoView", c)


async def _drain(comm, timeout=0.3):
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out


class PresenceSnapshotTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        # consumers.get_redis() caches an async Redis client bound to the event
        # loop that created it; each async test runs on a new loop, so drop the
        # cached client (otherwise presence writes fail with a closed-loop error
        # when this module runs after other WS tests).
        consumers._redis_pool = None
        self.addCleanup(setattr, consumers, '_redis_pool', None)
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.channel = Channel.objects.create(name='general')

    async def _connect(self, path, user):
        comm = WebsocketCommunicator(application, path)
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        return comm

    async def _snapshot(self, comm):
        await comm.send_json_to({'command': 'presence_sync'})
        for msg in await _drain(comm):
            if msg.get('type') == 'presence_snapshot':
                return msg
        self.fail('no presence_snapshot received')

    async def test_chat_socket_presence_sync_lists_online_users(self):
        a = await self._connect(f'ws/chat/{self.channel.id}/', self.alice)
        b = await self._connect(f'ws/chat/{self.channel.id}/', self.bob)
        snap = await self._snapshot(a)
        self.assertIn(self.alice.id, snap['online_user_ids'])
        self.assertIn(self.bob.id, snap['online_user_ids'])
        await aclose(a)
        await aclose(b)

    async def test_global_socket_presence_sync(self):
        g = await self._connect('ws/global/', self.alice)
        snap = await self._snapshot(g)
        self.assertIn(self.alice.id, snap['online_user_ids'])
        await aclose(g)

    async def test_reconnect_resyncs_presence_after_drop(self):
        b = await self._connect(f'ws/chat/{self.channel.id}/', self.bob)
        a = await self._connect(f'ws/chat/{self.channel.id}/', self.alice)
        await _drain(a)
        # Simulate the drop (e.g. flack-web restart) and the client's reconnect.
        await aclose(a)
        a2 = await self._connect(f'ws/chat/{self.channel.id}/', self.alice)
        snap = await self._snapshot(a2)
        self.assertIn(self.alice.id, snap['online_user_ids'])
        self.assertIn(self.bob.id, snap['online_user_ids'])
        # The reconnected user's own status is broadcast as online.
        await aclose(a2)
        await aclose(b)

    async def test_presence_sync_on_global_reconnect(self):
        g = await self._connect('ws/global/', self.alice)
        await aclose(g)
        g2 = await self._connect('ws/global/', self.alice)
        snap = await self._snapshot(g2)
        self.assertIn(self.alice.id, snap['online_user_ids'])
        await aclose(g2)
