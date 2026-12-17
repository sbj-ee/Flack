"""Tests that key user/security events are logged to `flack.events`."""
from datetime import date

from django.test import TestCase
from django.contrib.auth.models import User
from django.urls import reverse

from .middleware import AGE_GATE_COOKIE
from .test_utils import enable_registration, flush_throttle_redis


def _logged(cm, action):
    return any(f'action={action}' in line for line in cm.output)


class EventLoggingTests(TestCase):
    def setUp(self):
        flush_throttle_redis()
        enable_registration(self)

    def test_registration_logs_event(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        data = {
            'username': 'newbie', 'password1': 'SuperSecret123!',
            'password2': 'SuperSecret123!', 'birth_date': date(1990, 1, 1).isoformat(),
            'gender': 'M', 'city': 'Madison', 'state': 'WI', 'age_acknowledgment': 'on',
        }
        with self.assertLogs('flack.events', level='INFO') as cm:
            self.client.post(reverse('register'), data)
        self.assertTrue(_logged(cm, 'user_registered'))

    def test_age_gate_confirm_and_decline_logged(self):
        with self.assertLogs('flack.events', level='INFO') as cm:
            self.client.post(reverse('age_gate'), {'confirm': 'yes', 'next': '/'})
        self.assertTrue(_logged(cm, 'age_gate_confirmed'))

        # Fresh client without the cookie to decline.
        self.client.cookies.clear()
        with self.assertLogs('flack.events', level='INFO') as cm:
            self.client.post(reverse('age_gate'), {'confirm': 'no'})
        self.assertTrue(_logged(cm, 'age_gate_declined'))

    def test_login_logged(self):
        User.objects.create_user(username='alice', password='pw')
        with self.assertLogs('flack.events', level='INFO') as cm:
            self.client.login(username='alice', password='pw')
        self.assertTrue(_logged(cm, 'login'))
