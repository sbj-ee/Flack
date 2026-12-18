import time

from django.contrib.auth.models import User

from .test_utils import PresenceTestCase
from .models import UserStatus
from .scheduler import reap_stale_presence

try:
    import redis
    _redis = redis.Redis(host='localhost', port=6379, db=0)
    _redis.ping()
except Exception:
    _redis = None


class PresenceReaperTests(PresenceTestCase):
    """The reaper expires connections that stop heartbeating, so a user who
    dropped uncleanly doesn't stay 'online' forever."""

    def setUp(self):
        super().setUp()
        if _redis is None:
            self.skipTest("Redis not available")
        self.r = _redis
        self.user = User.objects.create(username='ghost')
        UserStatus.objects.create(user=self.user, is_online=True)

    def _add_conn(self, conn, age_seconds):
        self.r.sadd(f'user_conns_{self.user.id}', conn)
        self.r.hset('conn_user', conn, self.user.id)
        self.r.zadd('conn_alive', {conn: time.time() - age_seconds})
        self.r.sadd('online_users', self.user.id)

    def test_stale_connection_reaped(self):
        self._add_conn('ghost.stale', age_seconds=999)
        reap_stale_presence()
        self.user.status.refresh_from_db()
        self.assertFalse(self.user.status.is_online)
        self.assertFalse(bool(self.r.sismember('online_users', self.user.id)))

    def test_fresh_connection_kept(self):
        self._add_conn('ghost.fresh', age_seconds=0)
        reap_stale_presence()
        self.assertTrue(bool(self.r.sismember('online_users', self.user.id)))

    def test_one_stale_one_fresh_stays_online(self):
        self._add_conn('ghost.stale', age_seconds=999)
        self._add_conn('ghost.fresh', age_seconds=0)
        reap_stale_presence()
        # A live connection remains, so the user is still online…
        self.assertTrue(bool(self.r.sismember('online_users', self.user.id)))
        # …but the dead connection was pruned.
        self.assertIsNone(self.r.zscore('conn_alive', 'ghost.stale'))


class PresenceTtlTests(PresenceTestCase):
    """Background tabs throttle JS timers to about 60s, so the reaper must
    tolerate more than 60s between heartbeats from a still-open socket."""

    def setUp(self):
        super().setUp()
        if _redis is None:
            self.skipTest("Redis not available")
        self.r = _redis
        self.user = User.objects.create(username='idler')
        UserStatus.objects.create(user=self.user, is_online=True)

    def _add_conn(self, conn, age_seconds):
        self.r.sadd('user_conns_%d' % self.user.id, conn)
        self.r.hset('conn_user', conn, self.user.id)
        self.r.zadd('conn_alive', {conn: time.time() - age_seconds})
        self.r.sadd('online_users', self.user.id)

    def test_ttl_is_longer_than_background_throttle(self):
        from . import consumers, scheduler
        self.assertGreaterEqual(consumers.PRESENCE_TTL_SECONDS, 120)
        self.assertEqual(consumers.PRESENCE_TTL_SECONDS, scheduler.PRESENCE_TTL_SECONDS)

    def test_connection_idle_70s_is_kept(self):
        self._add_conn('idler.bg', age_seconds=70)
        reap_stale_presence()
        self.assertTrue(bool(self.r.sismember('online_users', self.user.id)))
        self.user.status.refresh_from_db()
        self.assertTrue(self.user.status.is_online)

    def test_connection_idle_beyond_ttl_is_reaped(self):
        from .scheduler import PRESENCE_TTL_SECONDS
        self._add_conn('idler.dead', age_seconds=PRESENCE_TTL_SECONDS + 10)
        reap_stale_presence()
        self.assertFalse(bool(self.r.sismember('online_users', self.user.id)))


class PresenceHeartbeatTests(PresenceTestCase):
    """A heartbeat from a still-connected socket re-marks a reaped user online."""

    def setUp(self):
        super().setUp()
        consumers._redis_pool = None
        self.addCleanup(setattr, consumers, '_redis_pool', None)
        self.alice = User.objects.create_user('alice', password='pw')

    async def test_global_heartbeat_restores_reaped_user(self):
        from channels.db import database_sync_to_async
        comm = WebsocketCommunicator(application, 'ws/global/')
        comm.scope['user'] = self.alice
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await _drain(comm)

        def reap_now():
            # Simulate the reaper having expired this connection.
            _redis.srem('online_users', self.alice.id)
            for key in _redis.zrange('conn_alive', 0, -1):
                _redis.zadd('conn_alive', {key: time.time() - 9999})
            UserStatus.objects.filter(user=self.alice).update(is_online=False)

        if _redis is None:
            self.skipTest('Redis not available')
        await database_sync_to_async(reap_now)()
        await database_sync_to_async(reap_stale_presence)()
        online = await database_sync_to_async(lambda: bool(_redis.sismember('online_users', self.alice.id)))()
        self.assertFalse(online)

        await comm.send_json_to({'command': 'heartbeat'})
        msgs = await _drain(comm)
        online = await database_sync_to_async(lambda: bool(_redis.sismember('online_users', self.alice.id)))()
        self.assertTrue(online)
        statuses = [m for m in msgs if m.get('type') == 'user_status']
        self.assertTrue(any(m['user_id'] == self.alice.id and m['status'] == 'online' for m in statuses), msgs)
        await comm.disconnect()


class OwnPresenceDotTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.alice = User.objects.create_user('alice', password='pw')

    def _own_dot(self, html):
        m = re.search(r'<span class="presence-dot-overlay ([^"]*)" data-user-id="%d"' % self.alice.id, html)
        self.assertIsNotNone(m, html[:200])
        return m.group(1)

    def test_own_dot_reflects_offline_state(self):
        UserStatus.objects.update_or_create(user=self.alice, defaults={'is_online': False})
        if _redis is not None:
            _redis.srem('online_users', self.alice.id)
        html = _client_for(self.alice).get('/').content.decode()
        self.assertIn('status-offline', self._own_dot(html))

    def test_own_dot_reflects_online_state(self):
        if _redis is None:
            self.skipTest('Redis not available')
        _redis.sadd('online_users', self.alice.id)
        html = _client_for(self.alice).get('/').content.decode()
        self.assertIn('status-online', self._own_dot(html))

    def test_clients_send_heartbeat_when_tab_wakes(self):
        base = os.path.dirname(__file__)
        for name in ('global.js', 'chat.js'):
            with open(os.path.join(base, 'static', 'chat', name)) as fh:
                js = fh.read()
            self.assertIn("document.addEventListener('visibilitychange'", js, name)
            self.assertIn("window.addEventListener('focus'", js, name)

import os
import re

from channels.testing import WebsocketCommunicator
from django.test import Client

from asgi import application

from . import consumers
from .middleware import AGE_GATE_COOKIE


def _client_for(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


async def _drain(comm, timeout=0.4):
    import json
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out
