from datetime import date

from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .middleware import AGE_GATE_COOKIE
from .test_utils import enable_registration, flush_throttle_redis


class PasswordValidatorTests(TestCase):
    def test_rejects_weak_passwords(self):
        # too short / no letter / no number / no special, respectively
        for bad in ['Ab1!', 'password!', '12345678!', 'NoSpecial123']:
            with self.assertRaises(ValidationError):
                validate_password(bad)

    def test_accepts_strong_password(self):
        validate_password('Str0ng!pass')  # 8+ chars, letter, number, special


class RegistrationPasswordTests(TestCase):
    def setUp(self):
        flush_throttle_redis()
        enable_registration(self)

    def _data(self, pw):
        return {
            'username': 'pwuser',
            'password1': pw,  # pragma: allowlist secret
            'password2': pw,
            'birth_date': date(1990, 1, 1).isoformat(),
            'gender': 'M', 'city': 'Madison', 'state': 'WI',
            'age_acknowledgment': 'on',
        }

    def test_registration_rejects_password_without_special(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        self.client.post('/register/', self._data('SuperSecret123'))  # pragma: allowlist secret
        self.assertFalse(User.objects.filter(username='pwuser').exists())

    def test_registration_accepts_compliant_password(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self.client.post('/register/', self._data('SuperSecret123!'))  # pragma: allowlist secret
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(username='pwuser').exists())


class AdminPasswordTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create(username='padmin', is_superuser=True, is_staff=True)
        self.target = User.objects.create(username='ptarget')
        self.target.set_unusable_password()
        self.target.save()
        self.client = Client()
        self.client.force_login(self.admin)

    def test_reset_rejects_weak_password(self):
        before = User.objects.get(id=self.target.id).password
        self.client.post('/custom_admin/action/', {
            'action': 'reset_password', 'user_id': self.target.id, 'new_password': 'weak',  # pragma: allowlist secret
        })
        self.assertEqual(User.objects.get(id=self.target.id).password, before)

    def test_reset_accepts_strong_password(self):
        self.client.post('/custom_admin/action/', {
            'action': 'reset_password', 'user_id': self.target.id, 'new_password': 'Str0ng!pass',  # pragma: allowlist secret
        })
        self.assertTrue(User.objects.get(id=self.target.id).check_password('Str0ng!pass'))
