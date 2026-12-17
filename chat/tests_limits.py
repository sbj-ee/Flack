from channels.testing import WebsocketCommunicator
from channels.db import database_sync_to_async
from django.contrib.auth.models import User
from django.test import TestCase, Client

from asgi import application
from .test_utils import PresenceTestCase, aclose
from .models import Channel, Message
from . import limits


def _flush_rate(uid):
    try:
        import redis
        redis.Redis(host='localhost', port=6379, db=0).delete(f'rate_msg_{uid}')
    except Exception:
        pass


class RateLimitUnitTests(TestCase):
    def setUp(self):
        try:
            import redis
            self.r = redis.Redis(host='localhost', port=6379, db=0)
            self.r.ping()
        except Exception:
            self.skipTest("Redis not available")
        self.uid = 987654
        self.r.delete(f'rate_msg_{self.uid}')
        self.addCleanup(lambda: self.r.delete(f'rate_msg_{self.uid}'))

    def test_allows_up_to_max_then_blocks(self):
        for _ in range(limits.RATE_LIMIT_MAX):
            self.assertTrue(limits.check_rate_sync(self.r, self.uid))
        self.assertFalse(limits.check_rate_sync(self.r, self.uid))

    def test_fails_open_without_redis(self):
        self.assertTrue(limits.check_rate_sync(None, self.uid))


class HttpLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='hu')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.force_login(self.user)
        _flush_rate(self.user.id)
        self.addCleanup(lambda: _flush_rate(self.user.id))

    def test_oversized_content_rejected(self):
        self.client.post('/send_message/', {
            'channel': self.channel.id,
            'content': 'x' * (limits.MAX_MESSAGE_LENGTH + 1),
        })
        self.assertFalse(Message.objects.filter(channel=self.channel).exists())

    def test_rate_limit_returns_429(self):
        statuses = []
        for _ in range(limits.RATE_LIMIT_MAX + 3):
            statuses.append(
                self.client.post('/send_message/',
                                 {'channel': self.channel.id, 'content': 'hi'}).status_code
            )
        self.assertIn(429, statuses)


class WsLimitTests(PresenceTestCase):
    async def test_oversized_message_rejected(self):
        user = await database_sync_to_async(User.objects.create)(username='wsu')
        channel = await database_sync_to_async(Channel.objects.create)(name='wsc')
        await database_sync_to_async(channel.members.add)(user)

        comm = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)

        await comm.send_json_to({
            'command': 'new_message',
            'message': 'x' * (limits.MAX_MESSAGE_LENGTH + 1),
        })
        resp = await comm.receive_json_from()
        self.assertEqual(resp.get('type'), 'error')

        count = await database_sync_to_async(
            Message.objects.filter(channel=channel).count
        )()
        self.assertEqual(count, 0)
        await aclose(comm)
