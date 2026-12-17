"""Tests for live unread badges (PR #4).

- Per-channel / DM unread badges on the channel list, hidden for muted channels.
- "Back to Channels" total-unread badge, excluding the current and muted channels.
- channel_activity WebSocket events: delivered to authorized, non-muted users
  other than the sender; never to the sender, muted users, or users without
  access to a private / group / DM channel.
- Read state stays current for users viewing a room over the WebSocket.
"""
import json
import re
from datetime import timedelta

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import Group, User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from asgi import application

from .middleware import AGE_GATE_COOKIE
from .models import Channel, ChannelMute, ChannelReadState, Message
from .test_utils import PresenceTestCase, aclose
from .views import calculate_unread_counts


def _client(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


def _badge(html, channel_id):
    """Return (present, hidden, text) for a channel's unread badge."""
    m = re.search(
        r'<span class="unread-badge" data-unread-badge="%d"([^>]*)>(\d+)</span>' % channel_id,
        html,
    )
    if not m:
        return (False, None, None)
    return (True, 'hidden' in m.group(1), m.group(2))


def _back_badge(html):
    m = re.search(r'<span id="back-unread-badge" class="unread-badge"([^>]*)[^>]*>(\d+)</span>', html)
    assert m, 'back-unread-badge missing'
    return ('hidden' in m.group(1), m.group(2))


class BadgeFixtureMixin:
    def build(self):
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.carol = User.objects.create_user('carol', password='pw')
        self.general = Channel.objects.create(name='general')
        self.random = Channel.objects.create(name='random')
        self.group = Group.objects.create(name='team')
        self.alice.groups.add(self.group)
        self.bob.groups.add(self.group)
        self.team = Channel.objects.create(name='team-room', group=self.group)
        self.dm = Channel.objects.create(name='dm', is_private=True)
        self.dm.members.add(self.alice, self.bob)

    def unread(self, channel, sender, n):
        for i in range(n):
            Message.objects.create(channel=channel, user=sender, content='m%d' % i)


class ChannelListBadgeTests(BadgeFixtureMixin, PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.build()

    def test_channel_and_dm_badges_render_counts(self):
        self.unread(self.general, self.bob, 3)
        self.unread(self.dm, self.bob, 2)
        html = _client(self.alice).get(reverse('channel_list')).content.decode()
        self.assertIn('data-channel-id="%d"' % self.general.id, html)
        self.assertIn('data-channel-id="%d"' % self.dm.id, html)
        self.assertEqual(_badge(html, self.general.id), (True, False, '3'))
        self.assertEqual(_badge(html, self.dm.id), (True, False, '2'))
        # Zero unread: badge present but hidden.
        self.assertEqual(_badge(html, self.random.id), (True, True, '0'))

    def test_read_channel_badge_hidden(self):
        self.unread(self.general, self.bob, 1)
        ChannelReadState.objects.create(user=self.alice, channel=self.general,
                                        last_read_at=timezone.now())
        html = _client(self.alice).get(reverse('channel_list')).content.decode()
        self.assertEqual(_badge(html, self.general.id), (True, True, '0'))

    def test_muted_channel_and_dm_badges_hidden(self):
        self.unread(self.general, self.bob, 4)
        self.unread(self.dm, self.bob, 2)
        self.unread(self.random, self.bob, 1)
        ChannelMute.objects.create(user=self.alice, channel=self.general)
        ChannelMute.objects.create(user=self.alice, channel=self.dm)
        resp = _client(self.alice).get(reverse('channel_list'))
        html = resp.content.decode()
        self.assertEqual(_badge(html, self.general.id)[0], False)
        self.assertEqual(_badge(html, self.dm.id)[0], False)
        self.assertEqual(_badge(html, self.random.id), (True, False, '1'))
        # Muted channels are excluded from the total.
        self.assertEqual(resp.context['total_unread_count'], 1)

    def test_total_unread_excludes_muted(self):
        self.unread(self.general, self.bob, 2)
        self.unread(self.random, self.bob, 3)
        resp = _client(self.alice).get(reverse('channel_list'))
        self.assertEqual(resp.context['total_unread_count'], 5)
        ChannelMute.objects.create(user=self.alice, channel=self.random)
        resp = _client(self.alice).get(reverse('channel_list'))
        self.assertEqual(resp.context['total_unread_count'], 2)

    def test_requires_login(self):
        self.assertEqual(Client().get(reverse('channel_list')).status_code, 302)

    def test_calculate_unread_counts_unchanged_by_mute(self):
        # Muting affects badges/totals, not the raw per-channel calculation.
        self.unread(self.general, self.bob, 2)
        ChannelMute.objects.create(user=self.alice, channel=self.general)
        self.assertEqual(calculate_unread_counts(self.alice, [self.general])[self.general.id], 2)


class BackToChannelsBadgeTests(BadgeFixtureMixin, PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.build()

    def _room(self, user, channel):
        return _client(user).get(reverse('chat_room', args=[channel.id]))

    def test_back_badge_excludes_current_channel(self):
        self.unread(self.general, self.bob, 5)   # current room
        self.unread(self.random, self.bob, 2)
        self.unread(self.dm, self.bob, 1)
        resp = self._room(self.alice, self.general)
        self.assertEqual(resp.context['other_unread_count'], 3)
        self.assertEqual(_back_badge(resp.content.decode()), (False, '3'))

    def test_back_badge_hidden_when_zero(self):
        self.unread(self.general, self.bob, 5)
        resp = self._room(self.alice, self.general)
        self.assertEqual(resp.context['other_unread_count'], 0)
        self.assertEqual(_back_badge(resp.content.decode())[0], True)

    def test_back_badge_excludes_muted_channels(self):
        self.unread(self.random, self.bob, 2)
        self.unread(self.dm, self.bob, 4)
        ChannelMute.objects.create(user=self.alice, channel=self.dm)
        resp = self._room(self.alice, self.general)
        self.assertEqual(resp.context['other_unread_count'], 2)
        self.assertEqual(_back_badge(resp.content.decode()), (False, '2'))

    def test_back_badge_excludes_inaccessible_channels(self):
        private_dm = Channel.objects.create(name='dm2', is_private=True)
        private_dm.members.add(self.bob, self.carol)
        self.unread(private_dm, self.bob, 3)
        other_group = Group.objects.create(name='other')
        secret = Channel.objects.create(name='secret', group=other_group)
        self.unread(secret, self.bob, 3)
        resp = self._room(self.alice, self.general)
        self.assertEqual(resp.context['other_unread_count'], 0)

    def test_visiting_room_clears_its_unread(self):
        self.unread(self.random, self.bob, 2)
        self._room(self.alice, self.random)
        resp = self._room(self.alice, self.general)
        self.assertEqual(resp.context['other_unread_count'], 0)

    def test_templates_use_bumped_cache_busters_and_scripts(self):
        html = self._room(self.alice, self.general).content.decode()
        self.assertIn('chat/chat.js?v=33', html)
        self.assertIn('chat/global.js?v=13', html)
        self.assertIn('chat/style.css?v=28', html)


# --- WebSocket channel_activity --------------------------------------------

async def _connect(user, path):
    comm = WebsocketCommunicator(application, path)
    comm.scope['user'] = user
    connected, _ = await comm.connect()
    assert connected, path
    return comm


async def _drain(comm, timeout=0.4):
    """Collect all JSON messages arriving within timeout windows."""
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out


def _activity(msgs):
    return [m for m in msgs if m.get('type') == 'channel_activity']


class ChannelActivityWebSocketTests(BadgeFixtureMixin, PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.build()

    async def _scenario(self, listener, listener_path, sender_action):
        """Connect listener (+ sender socket handled by sender_action)."""
        comm = await _connect(listener, listener_path)
        try:
            await _drain(comm, 0.2)  # presence chatter
            await sender_action()
            return _activity(await _drain(comm))
        finally:
            await aclose(comm)

    async def _ws_send(self, sender, channel, text='hello there'):
        comm = await _connect(sender, 'ws/chat/%d/' % channel.id)
        try:
            await comm.send_json_to({'command': 'new_message', 'message': text})
            await _drain(comm, 0.3)
        finally:
            await aclose(comm)

    async def test_global_socket_receives_activity(self):
        got = await self._scenario(self.alice, 'ws/global/',
                                   lambda: self._ws_send(self.bob, self.general))
        self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.general.id}])

    async def test_chat_socket_receives_activity_for_other_channel(self):
        got = await self._scenario(self.alice, 'ws/chat/%d/' % self.random.id,
                                   lambda: self._ws_send(self.bob, self.general))
        self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.general.id}])

    async def test_dm_activity_reaches_dm_member(self):
        got = await self._scenario(self.alice, 'ws/global/',
                                   lambda: self._ws_send(self.bob, self.dm))
        self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.dm.id}])

    async def test_group_activity_reaches_group_member(self):
        got = await self._scenario(self.alice, 'ws/global/',
                                   lambda: self._ws_send(self.bob, self.team))
        self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.team.id}])

    async def test_sender_does_not_receive_own_activity(self):
        listener = await _connect(self.bob, 'ws/global/')
        sender = await _connect(self.bob, 'ws/chat/%d/' % self.general.id)
        try:
            await _drain(listener, 0.2)
            await sender.send_json_to({'command': 'new_message', 'message': 'mine'})
            self.assertEqual(_activity(await _drain(sender)), [])
            self.assertEqual(_activity(await _drain(listener)), [])
        finally:
            await aclose(sender)
            await aclose(listener)
        self.assertEqual(await database_sync_to_async(Message.objects.count)(), 1)

    async def test_muted_user_does_not_receive_activity(self):
        await database_sync_to_async(ChannelMute.objects.create)(user=self.alice, channel=self.general)
        for path in ('ws/global/', 'ws/chat/%d/' % self.random.id):
            got = await self._scenario(self.alice, path,
                                       lambda: self._ws_send(self.bob, self.general))
            self.assertEqual(got, [], path)

    async def test_non_member_gets_no_dm_activity(self):
        for path in ('ws/global/', 'ws/chat/%d/' % self.general.id):
            got = await self._scenario(self.carol, path,
                                       lambda: self._ws_send(self.bob, self.dm))
            self.assertEqual(got, [], path)

    async def test_non_group_member_gets_no_group_activity(self):
        for path in ('ws/global/', 'ws/chat/%d/' % self.general.id):
            got = await self._scenario(self.carol, path,
                                       lambda: self._ws_send(self.bob, self.team))
            self.assertEqual(got, [], path)

    async def test_removed_group_member_gets_no_group_activity(self):
        await database_sync_to_async(self.alice.groups.remove)(self.group)
        got = await self._scenario(self.alice, 'ws/global/',
                                   lambda: self._ws_send(self.bob, self.team))
        self.assertEqual(got, [])

    async def test_http_send_message_emits_activity(self):
        from django.test import AsyncClient  # noqa: F401  (sync client via sync_to_async)

        def post():
            c = _client(self.bob)
            return c.post(reverse('send_message'), {'channel': self.general.id, 'content': 'via http'}).status_code

        async def action():
            status = await database_sync_to_async(post)()
            assert status == 200, status

        for path in ('ws/global/', 'ws/chat/%d/' % self.random.id):
            got = await self._scenario(self.alice, path, action)
            self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.general.id}], path)

    async def test_http_send_message_activity_filtered(self):
        def post():
            return _client(self.bob).post(reverse('send_message'),
                                          {'channel': self.dm.id, 'content': 'dm http'}).status_code

        async def action():
            assert await database_sync_to_async(post)() == 200

        got = await self._scenario(self.carol, 'ws/global/', action)
        self.assertEqual(got, [])
        await database_sync_to_async(ChannelMute.objects.create)(user=self.alice, channel=self.dm)
        got = await self._scenario(self.alice, 'ws/global/', action)
        self.assertEqual(got, [])

    async def test_scheduled_message_emits_activity(self):
        from .scheduler import send_scheduled_message
        from .models import ScheduledMessage

        def fire():
            sm = ScheduledMessage.objects.create(
                channel=self.general, user=self.bob, content='later',
                scheduled_for=timezone.now() - timedelta(seconds=1),
            )
            send_scheduled_message(sm.id)

        got = await self._scenario(self.alice, 'ws/global/',
                                   lambda: database_sync_to_async(fire)())
        self.assertEqual(got, [{'type': 'channel_activity', 'channel_id': self.general.id}])

    async def test_viewing_room_keeps_read_state_current(self):
        viewer = await _connect(self.alice, 'ws/chat/%d/' % self.general.id)
        try:
            await self._ws_send(self.bob, self.general, 'seen live')
            await _drain(viewer)
        finally:
            await aclose(viewer)

        def counts():
            return calculate_unread_counts(self.alice, [self.general])[self.general.id]
        self.assertEqual(await database_sync_to_async(counts)(), 0)

    async def test_not_viewing_room_leaves_unread(self):
        await self._ws_send(self.bob, self.general, 'not seen')

        def counts():
            return calculate_unread_counts(self.alice, [self.general])[self.general.id]
        self.assertEqual(await database_sync_to_async(counts)(), 1)
