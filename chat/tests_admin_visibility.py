"""Admins (is_superuser) see and can use every non-DM channel/group (v0.4.1).

Admins (superusers) should see all non-DM channels. A superuser who is not a
member of a group (e.g. a newly created 'Engineering' group) must still see
that group's channels in the sidebar, open and post in them, search them,
view their /media/ attachments, and get live updates, unread badges and
notifications for them.

DMs stay private: an admin's Direct Messages list only shows DMs the admin
is a member of, and an admin cannot open, search or receive notifications
for a DM between two other users.

Regular non-member users keep the old restrictions.
"""
import io
import json
import os
import shutil
import tempfile

from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from asgi import application

from .middleware import AGE_GATE_COOKIE
from .models import Channel, ChannelMute, FileAttachment, Message
from .notifications import channel_audience, message_recipients
from .permissions import user_can_access_channel
from .search import accessible_channels, search_messages
from .test_utils import PresenceTestCase, aclose


def _client(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


async def _connect(user, path):
    comm = WebsocketCommunicator(application, path)
    comm.scope['user'] = user
    connected, code = await comm.connect()
    return comm, connected


async def _drain(comm, timeout=0.4):
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (2, 2), 'blue').save(buf, format='PNG')
    return buf.getvalue()


class AdminVisibilityFixture(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('root_admin', '', 'Adm1n!pass')  # pragma: allowlist secret
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.carol = User.objects.create_user('carol', password='pw')
        self.staff = User.objects.create_user('staffer', password='pw', is_staff=True)

        self.general = Channel.objects.create(name='general')

        # Group 'Engineering' with a channel; the admin is NOT a member.
        self.eng = Group.objects.create(name='Engineering')
        self.alice.groups.add(self.eng)
        self.eng_room = Channel.objects.create(name='engineering-room', group=self.eng)
        # Private channel that belongs to a group (non-DM).
        self.eng_private = Channel.objects.create(
            name='engineering-private', group=self.eng, is_private=True)

        # DM between alice and bob (admin not a member).
        self.dm_ab = Channel.objects.create(name='DM: alice & bob', is_private=True)
        self.dm_ab.members.add(self.alice, self.bob)
        # DM between admin and carol.
        self.dm_admin = Channel.objects.create(name='DM: root_admin & carol', is_private=True)
        self.dm_admin.members.add(self.admin, self.carol)


class AdminPermissionHelperTests(AdminVisibilityFixture):
    def test_admin_can_access_group_channels_without_membership(self):
        self.assertFalse(self.admin.groups.filter(id=self.eng.id).exists())
        self.assertTrue(user_can_access_channel(self.admin, self.eng_room))
        self.assertTrue(user_can_access_channel(self.admin, self.eng_private))
        self.assertTrue(user_can_access_channel(self.admin, self.general))

    def test_admin_cannot_access_others_dm(self):
        self.assertFalse(user_can_access_channel(self.admin, self.dm_ab))
        self.assertTrue(user_can_access_channel(self.admin, self.dm_admin))

    def test_regular_non_member_still_denied(self):
        for u in (self.bob, self.carol, self.staff):
            self.assertFalse(user_can_access_channel(u, self.eng_room), u)
            self.assertFalse(user_can_access_channel(u, self.eng_private), u)
        self.assertTrue(user_can_access_channel(self.alice, self.eng_room))
        self.assertFalse(user_can_access_channel(self.carol, self.dm_ab))

    def test_anonymous_denied(self):
        from django.contrib.auth.models import AnonymousUser
        self.assertFalse(user_can_access_channel(AnonymousUser(), self.eng_room))
        self.assertFalse(user_can_access_channel(AnonymousUser(), self.general))

    def test_search_scope(self):
        ids = set(accessible_channels(self.admin).values_list('id', flat=True))
        self.assertIn(self.eng_room.id, ids)
        self.assertIn(self.eng_private.id, ids)
        self.assertIn(self.dm_admin.id, ids)
        self.assertNotIn(self.dm_ab.id, ids)
        bob_ids = set(accessible_channels(self.bob).values_list('id', flat=True))
        self.assertNotIn(self.eng_room.id, bob_ids)

    def test_notification_audience_includes_admin(self):
        ids = set(channel_audience(self.eng_room).values_list('id', flat=True))
        self.assertIn(self.admin.id, ids)
        self.assertIn(self.alice.id, ids)
        self.assertNotIn(self.bob.id, ids)
        dm_ids = set(channel_audience(self.dm_ab).values_list('id', flat=True))
        self.assertEqual(dm_ids, {self.alice.id, self.bob.id})


class AdminSidebarTests(AdminVisibilityFixture):
    def _channels(self, user):
        resp = _client(user).get(reverse('channel_list'))
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_admin_sees_group_channels_in_channel_list(self):
        resp = self._channels(self.admin)
        ids = {c.id for c in resp.context['channels']}
        self.assertIn(self.eng_room.id, ids)
        self.assertIn(self.eng_private.id, ids)
        self.assertIn(self.general.id, ids)
        html = resp.content.decode()
        self.assertIn('engineering-room', html)

    def test_newly_created_group_channel_shows_for_admin(self):
        new_group = Group.objects.create(name='Platform')
        new_chan = Channel.objects.create(name='platform-room', group=new_group)
        ids = {c.id for c in self._channels(self.admin).context['channels']}
        self.assertIn(new_chan.id, ids)

    def test_admin_dm_sidebar_only_own_dms(self):
        resp = self._channels(self.admin)
        dm_ids = {c.id for c in resp.context['dms']}
        self.assertEqual(dm_ids, {self.dm_admin.id})
        channel_ids = {c.id for c in resp.context['channels']}
        self.assertNotIn(self.dm_ab.id, channel_ids)
        self.assertNotIn(self.dm_admin.id, channel_ids)

    def test_regular_non_member_does_not_see_group_channel(self):
        for u in (self.bob, self.staff):
            ids = {c.id for c in self._channels(u).context['channels']}
            self.assertNotIn(self.eng_room.id, ids, u)
            self.assertNotIn(self.eng_private.id, ids, u)

    def test_chat_room_sidebar_for_admin(self):
        resp = _client(self.admin).get(reverse('chat_room', args=[self.general.id]))
        ids = {c.id for c in resp.context['channels']}
        self.assertIn(self.eng_room.id, ids)
        self.assertEqual({c.id for c in resp.context['dms']}, {self.dm_admin.id})

    def test_quick_switcher_for_admin(self):
        data = _client(self.admin).get(reverse('quick_switch_channels')).json()['channels']
        ids = {i['id'] for i in data}
        self.assertIn(self.eng_room.id, ids)
        self.assertIn(self.dm_admin.id, ids)
        self.assertNotIn(self.dm_ab.id, ids)
        bob = _client(self.bob).get(reverse('quick_switch_channels')).json()['channels']
        self.assertNotIn(self.eng_room.id, {i['id'] for i in bob})

    def test_admin_group_dashboard_creation_then_channel(self):
        c = _client(self.admin)
        resp = c.post(reverse('admin_group_action'), {'action': 'create', 'group_name': 'Engineering2'})
        self.assertEqual(resp.status_code, 302)
        g = Group.objects.get(name='Engineering2')
        chan = Channel.objects.create(name='eng2-room', group=g)
        ids = {ch.id for ch in self._channels(self.admin).context['channels']}
        self.assertIn(chan.id, ids)
        other_admin = User.objects.create_superuser('root2', '', 'Adm1n!pass')  # pragma: allowlist secret
        ids = {ch.id for ch in self._channels(other_admin).context['channels']}
        self.assertIn(chan.id, ids)


class AdminAccessTests(AdminVisibilityFixture):
    def test_admin_can_open_group_channel(self):
        for ch in (self.eng_room, self.eng_private):
            resp = _client(self.admin).get(reverse('chat_room', args=[ch.id]))
            self.assertEqual(resp.status_code, 200)
            self.assertTemplateUsed(resp, 'chat/chat_room.html')

    def test_regular_non_member_cannot_open_group_channel(self):
        resp = _client(self.bob).get(reverse('chat_room', args=[self.eng_room.id]))
        self.assertRedirects(resp, reverse('channel_list'))

    def test_admin_cannot_open_others_dm(self):
        resp = _client(self.admin).get(reverse('chat_room', args=[self.dm_ab.id]))
        self.assertRedirects(resp, reverse('channel_list'))

    def test_admin_can_post_over_http(self):
        resp = _client(self.admin).post(reverse('send_message'), {
            'channel': self.eng_room.id, 'content': 'hello from admin'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(Message.objects.filter(
            channel=self.eng_room, user=self.admin, content='hello from admin').exists())

    def test_regular_non_member_cannot_post_over_http(self):
        resp = _client(self.bob).post(reverse('send_message'), {
            'channel': self.eng_room.id, 'content': 'intruder'})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Message.objects.filter(content='intruder').exists())

    def test_admin_can_load_older_and_mute(self):
        c = _client(self.admin)
        resp = c.get(reverse('load_older_messages', args=[self.eng_room.id]), {'before': 10**9})
        self.assertEqual(resp.status_code, 200)
        resp = c.post(reverse('toggle_mute', args=[self.eng_room.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(ChannelMute.objects.filter(user=self.admin, channel=self.eng_room).exists())
        self.assertEqual(
            _client(self.bob).get(reverse('load_older_messages', args=[self.eng_room.id]),
                                  {'before': 10**9}).status_code, 403)

    def test_admin_can_fetch_thread_replies(self):
        parent = Message.objects.create(channel=self.eng_room, user=self.alice, content='p')
        Message.objects.create(channel=self.eng_room, user=self.alice, content='r', parent=parent)
        resp = _client(self.admin).get(reverse('get_replies', args=[parent.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()['replies']), 1)
        self.assertEqual(
            _client(self.bob).get(reverse('get_replies', args=[parent.id])).status_code, 403)


class AdminSearchBookmarkTests(AdminVisibilityFixture):
    def setUp(self):
        super().setUp()
        self.msg = Message.objects.create(
            channel=self.eng_room, user=self.alice, content='zorptastic plan')
        self.dm_msg = Message.objects.create(
            channel=self.dm_ab, user=self.alice, content='zorptastic secret')

    def test_admin_search_finds_group_messages(self):
        ids = set(search_messages(self.admin, 'zorptastic').values_list('id', flat=True))
        self.assertIn(self.msg.id, ids)
        self.assertNotIn(self.dm_msg.id, ids)
        html = _client(self.admin).get(reverse('search_messages'), {'q': 'zorptastic'}).content.decode()
        self.assertIn('<mark>zorptastic</mark> plan', html)
        self.assertNotIn('<mark>zorptastic</mark> secret', html)

    def test_regular_non_member_search_excludes_group(self):
        ids = set(search_messages(self.bob, 'zorptastic').values_list('id', flat=True))
        self.assertNotIn(self.msg.id, ids)

    def test_admin_bookmarks_in_group_channel_visible(self):
        from .models import MessageBookmark
        MessageBookmark.objects.create(user=self.admin, message=self.msg)
        html = _client(self.admin).get(reverse('bookmarks')).content.decode()
        self.assertIn('zorptastic plan', html)


class AdminMediaTests(AdminVisibilityFixture):
    def setUp(self):
        super().setUp()
        self.media_root = tempfile.mkdtemp(prefix='flack-admin-media-')
        self.addCleanup(shutil.rmtree, self.media_root)
        ov = override_settings(MEDIA_ROOT=self.media_root, USE_X_ACCEL_REDIRECT=False)
        ov.enable()
        self.addCleanup(ov.disable)
        os.makedirs(os.path.join(self.media_root, 'attachments'))
        with open(os.path.join(self.media_root, 'attachments', 'eng.png'), 'wb') as fh:
            fh.write(_png())
        msg = Message.objects.create(channel=self.eng_room, user=self.alice, content='file')
        FileAttachment.objects.create(message=msg, file='attachments/eng.png')

    def test_admin_can_view_group_attachment(self):
        resp = _client(self.admin).get('/media/attachments/eng.png')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b''.join(resp.streaming_content), _png())

    def test_regular_non_member_cannot_view_group_attachment(self):
        self.assertEqual(_client(self.bob).get('/media/attachments/eng.png').status_code, 404)

    def test_member_can_view_group_attachment(self):
        self.assertEqual(_client(self.alice).get('/media/attachments/eng.png').status_code, 200)


class AdminWebSocketTests(AdminVisibilityFixture):
    async def test_admin_can_connect_and_post_over_ws(self):
        comm, ok = await _connect(self.admin, 'ws/chat/%d/' % self.eng_room.id)
        self.assertTrue(ok)
        try:
            await _drain(comm, 0.2)
            await comm.send_json_to({'command': 'new_message', 'message': 'ws admin post'})
            msgs = await _drain(comm, 0.5)
        finally:
            await aclose(comm)
        from channels.db import database_sync_to_async
        exists = await database_sync_to_async(
            Message.objects.filter(channel=self.eng_room, content='ws admin post').exists)()
        self.assertTrue(exists, msgs)

    async def test_regular_non_member_ws_rejected(self):
        comm, ok = await _connect(self.bob, 'ws/chat/%d/' % self.eng_room.id)
        self.assertFalse(ok)

    async def test_admin_ws_rejected_for_others_dm(self):
        comm, ok = await _connect(self.admin, 'ws/chat/%d/' % self.dm_ab.id)
        self.assertFalse(ok)

    async def _post_from_alice(self, channel):
        comm, ok = await _connect(self.alice, 'ws/chat/%d/' % channel.id)
        assert ok
        try:
            await _drain(comm, 0.2)
            await comm.send_json_to({'command': 'new_message', 'message': 'live update'})
            await _drain(comm, 0.4)
        finally:
            await aclose(comm)

    async def _listen(self, listener, channel, path='ws/global/'):
        comm, ok = await _connect(listener, path)
        assert ok
        try:
            await _drain(comm, 0.2)
            await self._post_from_alice(channel)
            return await _drain(comm, 0.6)
        finally:
            await aclose(comm)

    async def test_admin_gets_live_unread_activity_for_group_channel(self):
        got = await self._listen(self.admin, self.eng_room)
        acts = [m for m in got if m.get('type') == 'channel_activity']
        self.assertEqual([a['channel_id'] for a in acts], [self.eng_room.id], got)

    async def test_admin_gets_notification_for_group_channel(self):
        got = await self._listen(self.admin, self.eng_room)
        notes = [m for m in got if m.get('type') == 'notification']
        self.assertEqual(len(notes), 1, got)
        self.assertEqual(notes[0]['channel_id'], self.eng_room.id)

    async def test_admin_gets_live_room_message(self):
        comm, ok = await _connect(self.admin, 'ws/chat/%d/' % self.eng_room.id)
        self.assertTrue(ok)
        try:
            await _drain(comm, 0.2)
            await self._post_from_alice(self.eng_room)
            got = await _drain(comm, 0.6)
        finally:
            await aclose(comm)
        self.assertTrue(any('live update' in json.dumps(m) for m in got), got)

    async def test_regular_non_member_gets_no_activity_or_notification(self):
        got = await self._listen(self.bob, self.eng_room)
        self.assertFalse([m for m in got if m.get('type') in ('channel_activity', 'notification')], got)

    async def test_admin_gets_nothing_for_others_dm(self):
        comm, ok = await _connect(self.admin, 'ws/global/')
        self.assertTrue(ok)
        try:
            await _drain(comm, 0.2)
            sender, ok = await _connect(self.bob, 'ws/chat/%d/' % self.dm_ab.id)
            assert ok
            await _drain(sender, 0.2)
            await sender.send_json_to({'command': 'new_message', 'message': 'private'})
            await _drain(sender, 0.4)
            await aclose(sender)
            got = await _drain(comm, 0.6)
        finally:
            await aclose(comm)
        self.assertFalse([m for m in got if m.get('type') in ('channel_activity', 'notification')], got)

    async def test_muted_admin_gets_no_activity_or_notification(self):
        from channels.db import database_sync_to_async
        await database_sync_to_async(ChannelMute.objects.create)(
            user=self.admin, channel=self.eng_room)
        got = await self._listen(self.admin, self.eng_room)
        self.assertFalse([m for m in got if m.get('type') in ('channel_activity', 'notification')], got)


class AdminUnreadBadgeTests(AdminVisibilityFixture):
    def test_admin_unread_badge_counts_group_channel(self):
        for i in range(3):
            Message.objects.create(channel=self.eng_room, user=self.alice, content='m%d' % i)
        Message.objects.create(channel=self.dm_ab, user=self.alice, content='dm')
        resp = _client(self.admin).get(reverse('channel_list'))
        self.assertEqual(resp.context['unread_counts'].get(self.eng_room.id), 3)
        self.assertEqual(resp.context['total_unread_count'], 3)

    def test_muted_group_channel_excluded_from_admin_total(self):
        Message.objects.create(channel=self.eng_room, user=self.alice, content='m')
        ChannelMute.objects.create(user=self.admin, channel=self.eng_room)
        resp = _client(self.admin).get(reverse('channel_list'))
        self.assertEqual(resp.context['total_unread_count'], 0)

    def test_regular_non_member_has_no_badge_for_group_channel(self):
        Message.objects.create(channel=self.eng_room, user=self.alice, content='m')
        resp = _client(self.bob).get(reverse('channel_list'))
        self.assertNotIn(self.eng_room.id, resp.context['unread_counts'])
        self.assertEqual(resp.context['total_unread_count'], 0)


class AdminRecipientTests(AdminVisibilityFixture):
    def test_message_recipients_include_admin_and_respect_mute(self):
        msg = Message.objects.create(channel=self.eng_room, user=self.alice, content='hi')
        ids = {u.id for u, _ in message_recipients(msg)}
        self.assertIn(self.admin.id, ids)
        self.assertNotIn(self.bob.id, ids)
        ChannelMute.objects.create(user=self.admin, channel=self.eng_room)
        ids = {u.id for u, _ in message_recipients(msg)}
        self.assertNotIn(self.admin.id, ids)


class VersionTests(AdminVisibilityFixture):
    def test_version_is_0_4_1(self):
        from django.conf import settings
        with open(os.path.join(settings.BASE_DIR, 'VERSION')) as fh:
            self.assertEqual(fh.read().strip(), '0.6.0')
