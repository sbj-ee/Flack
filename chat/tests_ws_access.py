"""Tests for WebSocket channel access control (ChatConsumer.connect).

These guard against a regression where any authenticated user could connect
to any channel by id, bypassing the group / DM restrictions enforced by the
HTTP views.
"""
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User, Group
from .models import Channel
from .test_utils import PresenceTestCase, aclose
from asgi import application


async def try_connect(user, channel_id):
    """Attempt a WS connect as ``user``; return whether it was accepted."""
    communicator = WebsocketCommunicator(application, f"ws/chat/{channel_id}/")
    communicator.scope["user"] = user
    connected, _ = await communicator.connect()
    if connected:
        await aclose(communicator)
    return connected


class WebSocketChannelAccessTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.member = User.objects.create_user(username='member', password='pw')
        self.outsider = User.objects.create_user(username='outsider', password='pw')

        # Group-restricted channel.
        self.group = Group.objects.create(name='team')
        self.member.groups.add(self.group)
        self.group_channel = Channel.objects.create(name='team-room', group=self.group)

        # Public channel (no group, not private).
        self.public_channel = Channel.objects.create(name='general')

        # Private DM between member and a third user.
        self.dm_partner = User.objects.create_user(username='partner', password='pw')
        self.dm = Channel.objects.create(name='dm', is_private=True)
        self.dm.members.add(self.member, self.dm_partner)

    async def test_public_channel_allows_any_authenticated_user(self):
        self.assertTrue(await try_connect(self.outsider, self.public_channel.id))

    async def test_group_member_can_connect(self):
        self.assertTrue(await try_connect(self.member, self.group_channel.id))

    async def test_non_group_member_rejected(self):
        self.assertFalse(await try_connect(self.outsider, self.group_channel.id))

    async def test_dm_member_can_connect(self):
        self.assertTrue(await try_connect(self.member, self.dm.id))

    async def test_non_dm_member_rejected(self):
        self.assertFalse(await try_connect(self.outsider, self.dm.id))

    async def test_nonexistent_channel_rejected(self):
        self.assertFalse(await try_connect(self.member, 999999))
