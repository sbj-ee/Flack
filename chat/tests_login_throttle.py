from django.test import TestCase, Client
from django.contrib.auth.models import User

from . import limits
from .test_utils import flush_throttle_redis
from .middleware import AGE_GATE_COOKIE

GOOD = 'GoodPass1!'   # pragma: allowlist secret
WRONG = 'nope-wrong'  # pragma: allowlist secret
TEST_IP = '127.0.0.1'


class LoginThrottleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='lockme')
        self.user.set_password(GOOD)
        self.user.save()
        self.client = Client()
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        flush_throttle_redis()
        self.addCleanup(flush_throttle_redis)

    def _attempt(self, password):
        return self.client.post('/login/', {'username': 'lockme', 'password': password})

    def test_locks_out_after_max_failures(self):
        if limits._login_redis() is None:
            self.skipTest("Redis not available")
        for _ in range(limits.LOGIN_MAX_ATTEMPTS):
            self._attempt(WRONG)
        self.assertTrue(limits.is_login_locked(TEST_IP, 'lockme'))
        # Even the correct password is now blocked.
        resp = self._attempt(GOOD)
        self.assertEqual(resp.status_code, 200)  # re-renders login, not a 302 redirect
        self.assertContains(resp, 'Too many failed login attempts')

    def test_successful_login_clears_counter(self):
        if limits._login_redis() is None:
            self.skipTest("Redis not available")
        for _ in range(3):
            self._attempt(WRONG)
        resp = self._attempt(GOOD)
        self.assertEqual(resp.status_code, 302)  # logged in
        self.assertFalse(limits.is_login_locked(TEST_IP, 'lockme'))

    def test_helpers_fail_open_without_ip(self):
        self.assertFalse(limits.is_login_locked(None))
        self.assertEqual(limits.login_lockout_remaining(None), 0)
