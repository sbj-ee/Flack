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
