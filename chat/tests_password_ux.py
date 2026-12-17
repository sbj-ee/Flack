"""Tests for password-validation UX on user creation (PR #5) and the app version display.

Covers:
- admin dashboard "Create New User": rules shown up front, prominent error
  banner with the exact unmet requirements, invalid password field marked,
  username kept for retry, success on retry with a valid password;
- admin "Reset" password: inline error next to that user's form;
- registration: banner, password field marked invalid, other fields kept;
- VERSION file / APP_VERSION shown in the footer and in /health/.
"""
import os
import re

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .middleware import AGE_GATE_COOKIE
from .test_utils import enable_registration, flush_throttle_redis

NO_NUMBER = 'This password must contain at least one number.'
RULES = ['At least 8 characters', 'At least one letter', 'At least one number',
         'At least one special character']


def _login(client, user):
    client.force_login(user)
    client.cookies[AGE_GATE_COOKIE] = '1'


def _create_form(html):
    i = html.index('id="create-user-form"')
    return html[i:html.index('</form>', i)]


class AdminCreateUserPasswordUxTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('adm', '', 'Adm1n!pass')  # pragma: allowlist secret
        _login(self.client, self.admin)
        self.url = reverse('admin_action')

    def _create(self, username, password):
        return self.client.post(self.url, {
            'action': 'create_user', 'new_username': username, 'new_password': password,
        })

    def test_rules_shown_up_front(self):
        html = self.client.get(reverse('custom_admin')).content.decode()
        form = _create_form(html)
        self.assertIn('data-password-rules-for="create-user-password"', form)
        for rule in RULES:
            self.assertIn(rule, form)
        self.assertIn('password_rules.js', html)
        self.assertNotIn('data-password-error', form)

    def test_missing_number_shows_banner_and_keeps_username(self):
        resp = self._create('grok', 'NoNumber!here')
        self.assertEqual(resp.status_code, 200)  # re-rendered, not redirected
        self.assertFalse(User.objects.filter(username='grok').exists())
        form = _create_form(resp.content.decode())
        self.assertIn('role="alert"', form)
        self.assertIn('data-password-error', form)
        self.assertIn(NO_NUMBER, form)
        self.assertIn("password doesn't meet the requirements", form)
        self.assertIn('value="grok"', form)
        self.assertRegex(form, r'id="create-user-password"[^>]*aria-invalid="true"')
        self.assertRegex(form, r'id="create-user-password"[^>]*data-password-focus')
        # Password itself is never echoed back.
        self.assertNotIn('NoNumber!here', form)
        # Submit button is not disabled.
        self.assertNotRegex(form, r'<button type="submit"[^>]*disabled')

    def test_multiple_unmet_rules_all_listed(self):
        form = _create_form(self._create('grok', 'abc').content.decode())
        self.assertIn('This password is too short.', form)
        self.assertIn(NO_NUMBER, form)
        self.assertIn('at least one special character', form)

    def test_missing_letter_and_special(self):
        form = _create_form(self._create('grok', '12345678').content.decode())
        self.assertIn('at least one letter', form)
        self.assertIn('at least one special character', form)

    def test_retry_with_valid_password_succeeds(self):
        self._create('grok', 'NoNumber!here')
        resp = self._create('grok', 'HasNumb3r!')
        self.assertRedirects(resp, reverse('custom_admin'), fetch_redirect_response=False)
        user = User.objects.get(username='grok')
        self.assertTrue(user.check_password('HasNumb3r!'))
        html = self.client.get(reverse('custom_admin')).content.decode()
        self.assertIn('User grok created', html)

    def test_duplicate_username_keeps_username_and_shows_error(self):
        form = _create_form(self._create('adm', 'Good1!pass').content.decode())
        self.assertIn('Username already exists', form)
        self.assertIn('value="adm"', form)
        self.assertRegex(form, r'id="create-user-username"[^>]*aria-invalid="true"')

    def test_missing_fields(self):
        form = _create_form(self._create('', '').content.decode())
        self.assertIn('Username and password required', form)

    def test_username_is_escaped(self):
        form = _create_form(self._create('"><script>x', 'NoNumber!here').content.decode())
        self.assertNotIn('<script>x', form)


class AdminResetPasswordUxTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('adm', '', 'Adm1n!pass')  # pragma: allowlist secret
        self.target = User.objects.create_user('target', password='Orig1!pass')  # pragma: allowlist secret
        _login(self.client, self.admin)

    def test_rules_listed_for_reset(self):
        html = self.client.get(reverse('custom_admin')).content.decode()
        self.assertIn('data-password-rules-for="reset-password-%d"' % self.target.id, html)

    def test_reset_weak_password_shows_inline_error(self):
        resp = self.client.post(reverse('admin_action'), {
            'action': 'reset_password', 'user_id': self.target.id, 'new_password': 'NoNumber!',
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('Could not reset the password for target', html)
        self.assertIn(NO_NUMBER, html)
        self.assertRegex(html, r'id="reset-password-%d"[^>]*aria-invalid="true"' % self.target.id)
        self.assertTrue(User.objects.get(id=self.target.id).check_password('Orig1!pass'))

    def test_reset_retry_succeeds(self):
        self.client.post(reverse('admin_action'), {
            'action': 'reset_password', 'user_id': self.target.id, 'new_password': 'NoNumber!',
        })
        resp = self.client.post(reverse('admin_action'), {
            'action': 'reset_password', 'user_id': self.target.id, 'new_password': 'NewNumb3r!',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.get(id=self.target.id).check_password('NewNumb3r!'))


class RegistrationPasswordUxTests(TestCase):
    def setUp(self):
        flush_throttle_redis()
        self.addCleanup(flush_throttle_redis)
        enable_registration(self)
        self.client.cookies[AGE_GATE_COOKIE] = '1'

    def _data(self, p1, p2=None):
        return {
            'username': 'newbie', 'password1': p1, 'password2': p2 or p1,
            'birth_date': '1980-01-01', 'gender': 'M', 'city': 'Springfield',
            'state': 'IL', 'age_acknowledgment': 'on',
        }

    def _banner(self, html):
        i = html.index('id="register-error"')
        return html[i:html.index('</div>', i)]

    def test_rules_checklist_shown(self):
        html = self.client.get(reverse('register')).content.decode()
        self.assertIn('data-password-rules-for="id_password1"', html)
        for rule in RULES:
            self.assertIn(rule, html)
        self.assertIn('password_rules.js', html)

    def test_missing_number_banner_and_invalid_field(self):
        resp = self.client.post(reverse('register'), self._data('NoNumber!here'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        banner = self._banner(html)
        self.assertIn(NO_NUMBER, banner)
        self.assertIn("password doesn't meet the requirements", banner)
        self.assertRegex(html, r'id="id_password1"[^>]*aria-invalid="true"')
        self.assertRegex(html, r'id="id_password1"[^>]*data-password-focus')
        # Other fields preserved.
        self.assertIn('value="newbie"', html)
        self.assertIn('value="1980-01-01"', html)
        self.assertIn('value="Springfield"', html)
        self.assertIn('<option value="IL" selected>', html)
        # Username no longer steals focus after a failed submit.
        self.assertNotRegex(html, r'name="username"[^>]*autofocus')
        self.assertNotIn('NoNumber!here', html)

    def test_short_password_lists_requirement(self):
        banner = self._banner(self.client.post(reverse('register'), self._data('Sh0!')).content.decode())
        self.assertIn('too short', banner)

    def test_mismatch_reported(self):
        banner = self._banner(self.client.post(
            reverse('register'), self._data('Good1!pass', 'Good1!other')).content.decode())
        self.assertIn('match', banner)

    def test_retry_with_valid_password_succeeds(self):
        self.client.post(reverse('register'), self._data('NoNumber!here'))
        resp = self.client.post(reverse('register'), self._data('HasNumb3r!'))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(username='newbie').exists())


class ChangePasswordRulesTests(TestCase):
    def test_change_password_modal_lists_rules(self):
        user = User.objects.create_user('alice', password='Orig1!pass')  # pragma: allowlist secret
        _login(self.client, user)
        html = self.client.get(reverse('profile_settings')).content.decode()
        self.assertIn('data-password-rules-for="id_new_password1"', html)


class AppVersionTests(TestCase):
    LABEL = '<span class="app-version" aria-label="Flack version">v%s</span>'

    def _file_version(self):
        with open(os.path.join(settings.BASE_DIR, 'VERSION')) as fh:
            return fh.read().strip()

    def _assert_inside_card(self, html, url):
        """The version label is inside .container and nothing version-related
        is rendered outside it (e.g. a body-level footer)."""
        label = self.LABEL % settings.APP_VERSION
        self.assertIn(label, html, url)
        self.assertNotIn('<footer class="app-version"', html, url)
        start = html.index('<div class="container')
        end = html.rindex('</body>')
        self.assertNotIn('app-version', html[:start], url)
        inside = html[start:end]
        self.assertEqual(inside.count('class="app-version"'), 1, url)
        # Nothing after the container closes except whitespace.
        tail = html[html.rindex('</div>') + len('</div>'):end]
        self.assertEqual(tail.strip(), '', url)

    def test_version_file_is_0_4_0(self):
        self.assertEqual(self._file_version(), '0.5.1')
        self.assertRegex(self._file_version(), r'^\d+\.\d+\.\d+$')
        self.assertEqual(settings.APP_VERSION, os.environ.get('FLACK_VERSION') or self._file_version())

    def test_login_and_age_gate_pages(self):
        self._assert_inside_card(self.client.get(reverse('age_gate')).content.decode(), 'age_gate')
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        self._assert_inside_card(self.client.get(reverse('login')).content.decode(), 'login')

    def test_register_page(self):
        enable_registration(self)
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        self._assert_inside_card(self.client.get(reverse('register')).content.decode(), 'register')

    def test_app_pages(self):
        user = User.objects.create_superuser('adm', '', 'Adm1n!pass')  # pragma: allowlist secret
        _login(self.client, user)
        from .models import Channel
        channel = Channel.objects.create(name='general')
        for url in (reverse('channel_list'), reverse('chat_room', args=[channel.id]),
                    reverse('custom_admin'), reverse('profile_settings'),
                    reverse('bookmarks'), reverse('search_messages')):
            self._assert_inside_card(self.client.get(url).content.decode(), url)

    def test_no_template_has_body_footer(self):
        tdir = os.path.join(settings.BASE_DIR, 'chat', 'templates')
        for root, _dirs, files in os.walk(tdir):
            for name in files:
                with open(os.path.join(root, name)) as fh:
                    self.assertNotIn('<footer class="app-version"', fh.read(), name)

    def test_style_cache_buster_bumped(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        html = self.client.get(reverse('login')).content.decode()
        self.assertIn('chat/style.css?v=28', html)

    def test_health_reports_version(self):
        data = self.client.get('/health/').json()
        if not os.environ.get('FLACK_VERSION'):
            self.assertEqual(data['version'], '0.5.1')
