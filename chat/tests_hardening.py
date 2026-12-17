"""Tests for the hardening items: pin authorization, mid-session WS access
re-check, and the single-query unread counts."""
import time

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User, Group
from django.test import TestCase
from django.utils import timezone

from asgi import application
from .models import Channel, Message, ChannelReadState
from .test_utils import PresenceTestCase, aclose
from .views import calculate_unread_counts


@database_sync_to_async
def _is_pinned(msg_id):
    return Message.objects.get(id=msg_id).is_pinned


@database_sync_to_async
def _msg_count(channel_id):
    return Message.objects.filter(channel_id=channel_id).count()


class PinAuthorizationTests(PresenceTestCase):
    async def _setup(self, **user_kwargs):
        user = await database_sync_to_async(User.objects.create_user)(
            username=user_kwargs.pop('username'), password='pw', **user_kwargs
        )
        channel = await database_sync_to_async(Channel.objects.create)(name='general')
        msg = await database_sync_to_async(Message.objects.create)(
            channel=channel, user=user, content='pin me'
        )
        return user, channel, msg

    async def test_regular_user_cannot_pin(self):
        user, channel, msg = await self._setup(username='reg')
        comm = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await comm.send_json_to({'command': 'pin_message', 'message_id': msg.id})
        # Send a follow-up that *does* echo, so we know the pin was processed first.
        await comm.send_json_to({'command': 'new_message', 'message': 'after'})
        while True:
            r = await comm.receive_json_from(timeout=5)
            if r.get('type') == 'new_message':
                break
        self.assertFalse(await _is_pinned(msg.id))
        await aclose(comm)

    async def test_superuser_can_pin(self):
        user, channel, msg = await self._setup(username='boss', is_superuser=True, is_staff=True)
        comm = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await comm.send_json_to({'command': 'pin_message', 'message_id': msg.id})
        while True:
            r = await comm.receive_json_from(timeout=5)
            if r.get('type') == 'message_pinned':
                self.assertTrue(r['is_pinned'])
                break
        self.assertTrue(await _is_pinned(msg.id))
        await aclose(comm)


class MidSessionAccessTests(PresenceTestCase):
    async def test_group_removal_blocks_further_messages(self):
        group = await database_sync_to_async(Group.objects.create)(name='team')
        user = await database_sync_to_async(User.objects.create_user)(username='m', password='pw')
        await database_sync_to_async(user.groups.add)(group)
        channel = await database_sync_to_async(Channel.objects.create)(name='team-room', group=group)

        comm = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)  # member can connect

        # Revoke access mid-session, then try to post.
        await database_sync_to_async(user.groups.clear)()
        await comm.send_json_to({'command': 'new_message', 'message': 'should be blocked'})
        # The consumer closes the socket; the message must not be saved.
        await comm.receive_output(timeout=5)  # drains the close frame
        self.assertEqual(await _msg_count(channel.id), 0)


class UnreadCountTests(TestCase):
    def test_single_query_counts(self):
        u = User.objects.create_user(username='u', password='pw')
        c1 = Channel.objects.create(name='c1')
        c2 = Channel.objects.create(name='c2')
        for i in range(3):
            Message.objects.create(channel=c1, user=u, content=f'm{i}')
        Message.objects.create(channel=c2, user=u, content='before')
        time.sleep(0.01)
        ChannelReadState.objects.create(user=u, channel=c2, last_read_at=timezone.now())
        time.sleep(0.01)
        Message.objects.create(channel=c2, user=u, content='after')

        counts = calculate_unread_counts(u, [c1, c2])
        self.assertEqual(counts[c1.id], 3)   # never read -> all
        self.assertEqual(counts[c2.id], 1)   # only the message after last_read
        self.assertEqual(calculate_unread_counts(u, []), {})
