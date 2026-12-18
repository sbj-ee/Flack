"""Notification tests for direct messages and new channel messages (PR #8).

Covers every message-creation path (WebSocket new_message, slash-command
broadcasts, HTTP send_message with attachments, scheduled messages), one
notification per message when a channel message or DM also @mentions the
recipient, channel mute and do-not-disturb suppression, sender
self-suppression, and access control for private/group/DM channels.
"""
import io
import json
import os
from datetime import timedelta

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from asgi import application

from .middleware import AGE_GATE_COOKIE
from .models import Channel, ChannelMute, Message, ScheduledMessage, UserStatus
from .test_utils import PresenceTestCase, aclose


def _client(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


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


def _notifs(msgs):
    return [m for m in msgs if m.get('type') == 'notification']


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (2, 2), 'red').save(buf, format='PNG')
    buf.seek(0)
    buf.name = 'pic.png'
    return buf


class NotificationFixture(PresenceTestCase):
    def setUp(self):
        super().setUp()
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

    # --- actions (bob is the sender unless stated) ---
    async def _ws_send(self, channel, text, sender=None):
        comm = await _connect(sender or self.bob, 'ws/chat/%d/' % channel.id)
        try:
            await _drain(comm, 0.2)
            await comm.send_json_to({'command': 'new_message', 'message': text})
            await _drain(comm, 0.3)
        finally:
            await aclose(comm)

    def _http_send(self, channel, text='', attachment=False, sender=None):
        data = {'channel': channel.id, 'content': text}
        if attachment:
            data['attachment'] = _png()
        resp = _client(sender or self.bob).post(reverse('send_message'), data)
        assert resp.status_code == 200, resp.status_code

    def _scheduled(self, channel, text, sender=None):
        from .scheduler import send_scheduled_message
        sm = ScheduledMessage.objects.create(
            channel=channel, user=sender or self.bob, content=text,
            scheduled_for=timezone.now() - timedelta(seconds=1),
        )
        send_scheduled_message(sm.id)
        sm.refresh_from_db()
        assert sm.status == 'sent', sm.status

    async def _listen(self, listener, action, path='ws/global/'):
        """Run action while listener is connected; return notification events."""
        comm = await _connect(listener, path)
        try:
            await _drain(comm, 0.2)
            result = action()
            if hasattr(result, '__await__'):
                await result
            return _notifs(await _drain(comm))
        finally:
            await aclose(comm)

    def _dnd(self, user):
        UserStatus.objects.update_or_create(user=user, defaults={'do_not_disturb': True})


class DirectMessageNotificationTests(NotificationFixture):
    async def test_dm_over_websocket(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.dm, 'hi alice'))
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]['kind'], 'dm')
        self.assertTrue(got[0]['is_dm'])
        self.assertEqual(got[0]['channel_id'], self.dm.id)
        self.assertEqual(got[0]['sender'], 'bob')
        self.assertEqual(got[0]['content'], 'hi alice')
        self.assertTrue(got[0]['message_id'])

    async def test_dm_over_websocket_on_chat_socket_of_other_channel(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.dm, 'hi'),
                                 path='ws/chat/%d/' % self.general.id)
        self.assertEqual([n['kind'] for n in got], ['dm'])

    async def test_dm_over_http_with_attachment(self):
        got = await self._listen(
            self.alice,
            lambda: database_sync_to_async(self._http_send)(self.dm, '', attachment=True))
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]['kind'], 'dm')
        self.assertRegex(got[0]['content'], r'^Sent a file: pic.*.png$')

    async def test_dm_over_http_text(self):
        got = await self._listen(
            self.alice, lambda: database_sync_to_async(self._http_send)(self.dm, 'http dm'))
        self.assertEqual([n['kind'] for n in got], ['dm'])

    async def test_dm_scheduled(self):
        got = await self._listen(
            self.alice, lambda: database_sync_to_async(self._scheduled)(self.dm, 'later dm'))
        self.assertEqual([n['kind'] for n in got], ['dm'])
        self.assertEqual(got[0]['content'], 'later dm')

    async def test_dm_slash_command_broadcast(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.dm, '/me waves'))
        self.assertEqual([n['kind'] for n in got], ['dm'])

    async def test_dm_with_mention_is_one_notification(self):
        for action in (lambda: self._ws_send(self.dm, 'hey @alice'),
                       lambda: database_sync_to_async(self._http_send)(self.dm, 'hey @alice'),
                       lambda: database_sync_to_async(self._scheduled)(self.dm, 'hey @alice')):
            got = await self._listen(self.alice, action)
            self.assertEqual(len(got), 1, got)
            self.assertEqual(got[0]['kind'], 'mention')

    async def test_dm_sender_not_notified(self):
        got = await self._listen(self.bob, lambda: self._ws_send(self.dm, 'mine'))
        self.assertEqual(got, [])

    async def test_dm_muted_suppressed(self):
        await database_sync_to_async(ChannelMute.objects.create)(user=self.alice, channel=self.dm)
        for action in (lambda: self._ws_send(self.dm, 'hi'),
                       lambda: database_sync_to_async(self._scheduled)(self.dm, 'hi')):
            self.assertEqual(await self._listen(self.alice, action), [])

    async def test_dm_dnd_suppressed(self):
        await database_sync_to_async(self._dnd)(self.alice)
        for action in (lambda: self._ws_send(self.dm, 'hi'),
                       lambda: database_sync_to_async(self._http_send)(self.dm, 'hi'),
                       lambda: database_sync_to_async(self._scheduled)(self.dm, 'hi')):
            self.assertEqual(await self._listen(self.alice, action), [])

    async def test_non_member_gets_no_dm_notification(self):
        self.assertEqual(await self._listen(self.carol, lambda: self._ws_send(self.dm, 'secret')), [])

    async def test_removed_dm_member_gets_nothing(self):
        await database_sync_to_async(self.dm.members.remove)(self.alice)
        self.assertEqual(await self._listen(self.alice, lambda: self._ws_send(self.dm, 'secret')), [])

    async def test_non_member_mentioned_in_dm_gets_nothing(self):
        # @carol in a DM she isn't part of must not leak the DM to her.
        self.assertEqual(await self._listen(self.carol, lambda: self._ws_send(self.dm, '@carol hi')), [])


class ChannelMessageNotificationTests(NotificationFixture):
    async def test_channel_message_over_websocket(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.general, 'hello all'))
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]['kind'], 'message')
        self.assertFalse(got[0]['is_dm'])
        self.assertEqual(got[0]['channel_name'], 'general')
        self.assertEqual(got[0]['channel_id'], self.general.id)

    async def test_channel_message_while_in_other_channel(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.general, 'hello'),
                                 path='ws/chat/%d/' % self.random.id)
        self.assertEqual([n['kind'] for n in got], ['message'])

    async def test_channel_message_over_http_attachment(self):
        got = await self._listen(
            self.alice,
            lambda: database_sync_to_async(self._http_send)(self.general, '', attachment=True))
        self.assertEqual([n['kind'] for n in got], ['message'])

    async def test_channel_message_scheduled(self):
        got = await self._listen(
            self.alice, lambda: database_sync_to_async(self._scheduled)(self.general, 'later'))
        self.assertEqual([n['kind'] for n in got], ['message'])

    async def test_channel_slash_command_broadcast(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.general, '/me waves'))
        self.assertEqual([n['kind'] for n in got], ['message'])

    async def test_channel_mention_is_one_notification(self):
        for action in (lambda: self._ws_send(self.general, 'hey @alice'),
                       lambda: database_sync_to_async(self._http_send)(self.general, 'hey @alice'),
                       lambda: database_sync_to_async(self._scheduled)(self.general, 'hey @alice')):
            got = await self._listen(self.alice, action)
            self.assertEqual(len(got), 1, got)
            self.assertEqual(got[0]['kind'], 'mention')
        # Others in the channel still get the plain channel-message notification.
        got = await self._listen(self.carol, lambda: self._ws_send(self.general, 'hey @alice'))
        self.assertEqual([n['kind'] for n in got], ['message'])

    async def test_sender_not_notified_of_own_channel_message(self):
        self.assertEqual(await self._listen(self.bob, lambda: self._ws_send(self.general, 'mine')), [])
        self.assertEqual(
            await self._listen(self.bob, lambda: self._ws_send(self.general, 'mine @bob')), [])

    async def test_muted_channel_suppresses_notification_and_badge(self):
        await database_sync_to_async(ChannelMute.objects.create)(user=self.alice, channel=self.general)
        comm = await _connect(self.alice, 'ws/global/')
        try:
            await _drain(comm, 0.2)
            await self._ws_send(self.general, 'muted')
            msgs = await _drain(comm)
        finally:
            await aclose(comm)
        self.assertEqual(_notifs(msgs), [])
        self.assertEqual([m for m in msgs if m.get('type') == 'channel_activity'], [])

    async def test_dnd_suppresses_notification_but_not_badge(self):
        await database_sync_to_async(self._dnd)(self.alice)
        comm = await _connect(self.alice, 'ws/global/')
        try:
            await _drain(comm, 0.2)
            await self._ws_send(self.general, 'dnd')
            msgs = await _drain(comm)
        finally:
            await aclose(comm)
        self.assertEqual(_notifs(msgs), [])
        # Existing semantics: DND silences notifications; unread badges still update.
        self.assertEqual([m['channel_id'] for m in msgs if m.get('type') == 'channel_activity'],
                         [self.general.id])

    async def test_group_channel_members_only(self):
        got = await self._listen(self.alice, lambda: self._ws_send(self.team, 'team msg'))
        self.assertEqual([n['kind'] for n in got], ['message'])
        self.assertEqual(await self._listen(self.carol, lambda: self._ws_send(self.team, 'team msg')), [])
        self.assertEqual(
            await self._listen(self.carol, lambda: self._ws_send(self.team, '@carol team')), [])

    async def test_removed_group_member_gets_nothing(self):
        await database_sync_to_async(self.alice.groups.remove)(self.group)
        self.assertEqual(await self._listen(self.alice, lambda: self._ws_send(self.team, 'team')), [])

    async def test_inactive_user_not_notified(self):
        from .notifications import message_recipients
        await database_sync_to_async(User.objects.filter(id=self.carol.id).update)(is_active=False)

        def recipients():
            m = Message.objects.create(channel=self.general, user=self.bob, content='x')
            return sorted(u.username for u, _ in message_recipients(m))
        self.assertEqual(await database_sync_to_async(recipients)(), ['alice'])


class NotificationVersionTests(NotificationFixture):
    def test_version_is_0_4_0(self):
        with open(os.path.join(settings.BASE_DIR, 'VERSION')) as fh:
            self.assertEqual(fh.read().strip(), '0.7.0')
        if not os.environ.get('FLACK_VERSION'):
            self.assertEqual(self.client.get('/health/').json()['version'], '0.7.0')

    def test_cache_busters(self):
        html = _client(self.alice).get(reverse('chat_room', args=[self.general.id])).content.decode()
        self.assertIn('chat/chat.js?v=34', html)
        self.assertIn('chat/global.js?v=14', html)
        self.assertIn('chat/style.css?v=28', html)

    def test_client_uses_shared_handler(self):
        base = os.path.join(settings.BASE_DIR, 'chat', 'static', 'chat')
        with open(os.path.join(base, 'global.js')) as fh:
            g = fh.read()
        with open(os.path.join(base, 'chat.js')) as fh:
            c = fh.read()
        self.assertIn('window.handleFlackNotification = handle;', g)
        self.assertIn('window.handleFlackNotification(data);', c)
        self.assertIn('!document.hidden', g)
