"""Tests for the 21+ age gate: registration birth-date validation and the
site-entry splash gate middleware.
"""
from datetime import date

from django.test import TestCase
from django.contrib.auth.models import User
from django.urls import reverse

from .forms import RegistrationForm
from .middleware import AGE_GATE_COOKIE
from .test_utils import enable_registration, flush_throttle_redis


def _reg_data(birth_date, ack=True):
    return {
        'username': 'newbie',
        'password1': 'SuperSecret123!',
        'password2': 'SuperSecret123!',
        'birth_date': birth_date.isoformat(),
        'gender': 'F',
        'city': 'Madison',
        'state': 'WI',
        'age_acknowledgment': 'on' if ack else '',
    }


class RegistrationAgeTests(TestCase):
    def setUp(self):
        flush_throttle_redis()
        enable_registration(self)

    def test_under_21_rejected(self):
        under = date(date.today().year - 18, 1, 1)
        form = RegistrationForm(data=_reg_data(under))
        self.assertFalse(form.is_valid())
        self.assertIn('birth_date', form.errors)

    def test_future_birth_date_rejected(self):
        future = date(date.today().year + 1, 1, 1)
        form = RegistrationForm(data=_reg_data(future))
        self.assertFalse(form.is_valid())
        self.assertIn('birth_date', form.errors)

    def test_missing_acknowledgment_rejected(self):
        form = RegistrationForm(data=_reg_data(date(1990, 1, 1), ack=False))
        self.assertFalse(form.is_valid())
        self.assertIn('age_acknowledgment', form.errors)

    def test_registration_success_saves_birth_date(self):
        # Must pass the gate to reach the (anonymous) register POST.
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        birth = date(1990, 1, 1)
        resp = self.client.post(reverse('register'), _reg_data(birth))
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username='newbie')
        self.assertEqual(user.status.birth_date, birth)
        self.assertEqual(user.status.gender, 'F')
        self.assertEqual(user.status.city, 'Madison')
        self.assertEqual(user.status.state, 'WI')

    def test_gender_required(self):
        data = _reg_data(date(1990, 1, 1))
        data['gender'] = ''
        form = RegistrationForm(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('gender', form.errors)

    def test_invalid_gender_rejected(self):
        data = _reg_data(date(1990, 1, 1))
        data['gender'] = 'X'
        form = RegistrationForm(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('gender', form.errors)

    def test_city_and_state_required(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        data = _reg_data(date(1990, 1, 1))
        data['city'] = ''
        data['state'] = ''
        form = RegistrationForm(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('city', form.errors)
        self.assertIn('state', form.errors)


class AgeGateMiddlewareTests(TestCase):
    def test_anonymous_redirected_to_gate(self):
        resp = self.client.get(reverse('login'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('age_gate'), resp['Location'])

    def test_gate_page_itself_accessible(self):
        resp = self.client.get(reverse('age_gate'))
        self.assertEqual(resp.status_code, 200)

    def test_confirm_sets_cookie_and_allows_entry(self):
        resp = self.client.post(
            reverse('age_gate'), {'confirm': 'yes', 'next': reverse('login')}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], reverse('login'))
        self.assertEqual(self.client.cookies[AGE_GATE_COOKIE].value, '1')
        # The login page is now reachable.
        self.assertEqual(self.client.get(reverse('login')).status_code, 200)

    def test_decline_shows_blocked_message(self):
        resp = self.client.post(reverse('age_gate'), {'confirm': 'no'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Access Restricted')
        self.assertNotIn(AGE_GATE_COOKIE, resp.cookies)

    def test_authenticated_user_not_gated(self):
        User.objects.create_user(username='u', password='pw')
        self.client.login(username='u', password='pw')
        resp = self.client.get(reverse('channel_list'))
        self.assertEqual(resp.status_code, 200)
