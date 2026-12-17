"""Shared test helpers."""
from django.test import TestCase


def flush_presence_redis():
    """Remove presence state (`online_users` + `user_conns_*`) from Redis.

    Those sets are global and survive across tests on a shared Redis, while test
    DB ids get recycled — so without this a WS/presence test can leak an "online"
    entry that makes a later test observe a stale status. No-op when Redis isn't
    running (presence then falls back to the DB).
    """
    try:
        import redis
        r = redis.Redis(host='localhost', port=6379, db=0)
        keys = list(r.scan_iter('user_conns_*')) + ['online_users', 'conn_alive', 'conn_user']
        r.delete(*keys)
    except Exception:
        pass


def flush_throttle_redis():
    """Clear IP-based throttle counters (registration + login lockout) from Redis.

    These keys are global and survive across tests on a shared Redis (the test
    client always reports IP 127.0.0.1), so without this the registration
    throttle can trip mid-suite and make a later registration test see a 200
    re-render instead of the expected redirect. No-op when Redis isn't running
    (the throttle then fails open).
    """
    try:
        import redis
        r = redis.Redis(host='localhost', port=6379, db=0)
        keys = list(r.scan_iter('register_attempts_*')) + list(r.scan_iter('login_fails_*'))
        if keys:
            r.delete(*keys)
    except Exception:
        pass


def reset_channel_layers():
    """Drop cached channel-layer backends so each test builds a fresh one.

    channels_redis binds an asyncio.Lock and connection pools to the event loop
    that first used the layer. Django runs each async test on a *new* event
    loop, so a `RedisChannelLayer` cached (as a module-level singleton via
    `get_channel_layer()`) from an earlier test carries a Lock bound to a dead
    loop — the next async test then fails with "bound to a different event
    loop". Clearing the manager's cache forces a fresh, correctly-bound layer
    per test. No-op if channels isn't importable.
    """
    try:
        from channels.layers import channel_layers
        channel_layers.backends = {}
    except Exception:
        pass


async def aclose(communicator):
    """Disconnect a WebsocketCommunicator, tolerating the StopConsumer/teardown
    race the in-memory channels test transport can raise (a harness artifact, not
    a production issue)."""
    try:
        await communicator.disconnect()
    except Exception:
        pass


class PresenceTestCase(TestCase):
    """TestCase that isolates Redis presence state around each test.

    Subclasses that override setUp must call super().setUp().
    """
    def setUp(self):
        super().setUp()
        flush_presence_redis()
        self.addCleanup(flush_presence_redis)
        # Ensure async tests don't reuse a channel layer bound to a prior
        # (now-closed) event loop. See reset_channel_layers.
        reset_channel_layers()
        self.addCleanup(reset_channel_layers)



def enable_registration(testcase):
    """Open self-registration for one test (it is closed by default).

    Points APP_SETTINGS_PATH at a temp JSON file with registration_enabled=true
    (other toggles keep their defaults) and undoes it on cleanup, so the test
    doesn't depend on a developer's local app_settings.json.
    """
    import json
    import os
    import tempfile
    from django.test import override_settings
    from chat import app_settings

    fd, path = tempfile.mkstemp(suffix='.json')
    with os.fdopen(fd, 'w') as fh:
        json.dump({'registration_enabled': True}, fh)
    override = override_settings(APP_SETTINGS_PATH=path)
    override.enable()
    app_settings._cache.update(path=None, mtime=None, data=None)

    def _undo():
        override.disable()
        app_settings._cache.update(path=None, mtime=None, data=None)
        os.remove(path)
    testcase.addCleanup(_undo)
