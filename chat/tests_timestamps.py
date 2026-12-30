from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.test import TestCase

from .templatetags.chat_extras import msg_time, msg_time_full, day_key


class MessageTimeFilterTests(TestCase):
    def test_today_shows_time_only(self):
        now = datetime.now().replace(hour=15, minute=42, second=0, microsecond=0)
        out = msg_time(now)
        # No month name when the message is from today.
        self.assertNotRegex(out, r'[A-Za-z]{3} \d')
        self.assertIn(':42', out)
        self.assertTrue(out.endswith('AM') or out.endswith('PM'))

    def test_earlier_this_year_shows_month_day(self):
        now = datetime.now()
        # Pick a date earlier this year that isn't today.
        target = now.replace(month=1, day=2, hour=9, minute=5, second=0, microsecond=0)
        if target.date() == now.date():
            target = target.replace(day=3)
        out = msg_time(target)
        self.assertIn('Jan 2', out.replace('Jan 3', 'Jan 2'))
        self.assertNotIn(str(now.year), out)  # year omitted for same-year

    def test_prior_year_shows_year(self):
        old = datetime.now().replace(year=datetime.now().year - 1, month=6, day=9)
        out = msg_time(old)
        self.assertIn(str(datetime.now().year - 1), out)

    def test_full_is_verbose(self):
        dt = datetime(2025, 6, 9, 15, 42)
        out = msg_time_full(dt)
        self.assertIn('2025', out)
        self.assertIn('June', out)
        self.assertIn('at', out)

    def test_empty_value_is_blank(self):
        self.assertEqual(msg_time(None), '')
        self.assertEqual(msg_time_full(None), '')


class TimezoneConversionTests(TestCase):
    # 02:00 UTC on Jun 9 is still Jun 8 (21:00) in Chicago (UTC-5 in summer).
    AWARE = datetime(2025, 6, 9, 2, 0, tzinfo=dt_timezone.utc)

    def test_day_key_differs_by_timezone(self):
        self.assertEqual(day_key(self.AWARE, 'UTC'), '2025-06-09')
        self.assertEqual(day_key(self.AWARE, 'America/Chicago'), '2025-06-08')

    def test_msg_time_full_differs_by_timezone(self):
        utc = msg_time_full(self.AWARE, 'UTC')
        chi = msg_time_full(self.AWARE, 'America/Chicago')
        self.assertIn('2:00 AM', utc)
        self.assertIn('9:00 PM', chi)

    def test_bad_timezone_falls_back(self):
        # An invalid zone name should not raise — just render without converting.
        self.assertTrue(day_key(self.AWARE, 'Not/AZone'))


class _FakeRedis:
    """Minimal Redis stand-in supporting the incr/expire used by the throttle."""
    def __init__(self):
        self.store = {}
    def incr(self, key):
        self.store[key] = self.store.get(key, 0) + 1
        return self.store[key]
    def expire(self, key, ttl):
        return True

    def eval(self, script, numkeys, *args):
        keys, window = args[:numkeys], args[numkeys]
        result = []
        for key in keys:
            new_key = key not in self.store
            count = self.incr(key)
            if new_key:
                self.expire(key, window)
            result.append(count)
        return result


class RegistrationThrottleTests(TestCase):
    def test_register_allowed_blocks_after_limit(self):
        from . import limits
        fake = _FakeRedis()
        with patch.object(limits, '_login_redis', return_value=fake):
            results = [limits.register_allowed('1.2.3.4') for _ in range(limits.REGISTER_MAX_ATTEMPTS + 2)]
        # First REGISTER_MAX_ATTEMPTS allowed, the rest blocked.
        self.assertTrue(all(results[:limits.REGISTER_MAX_ATTEMPTS]))
        self.assertFalse(results[limits.REGISTER_MAX_ATTEMPTS])
        self.assertFalse(results[-1])

    def test_register_fails_open_without_redis(self):
        from . import limits
        with patch.object(limits, '_login_redis', return_value=None):
            self.assertTrue(limits.register_allowed('1.2.3.4'))

    def test_register_allowed_per_ip(self):
        from . import limits
        fake = _FakeRedis()
        with patch.object(limits, '_login_redis', return_value=fake):
            for _ in range(limits.REGISTER_MAX_ATTEMPTS + 1):
                limits.register_allowed('9.9.9.9')
            # A different IP is unaffected.
            self.assertTrue(limits.register_allowed('8.8.8.8'))
