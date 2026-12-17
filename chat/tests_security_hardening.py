"""Tests for the PR #3 security hardening items.

1. Authenticated /media/ (attachments need channel access, avatars need login,
   no traversal, unsafe types download with nosniff, optional X-Accel-Redirect).
2. Search respects group removal.
3. Registration closed by default.
4. Sign-up throttle keyed on the trusted client IP (spoofed XFF can't bypass it).
5. restart_app.sh defaults DJANGO_DEBUG=False (checked statically).
6. user_info never returns gender/birth date (see tests_status too).
7. Vendored front-end scripts + CSP header.
8. CSRF_TRUSTED_ORIGINS / DJANGO_BEHIND_TLS_PROXY from the environment, and
   REDIS_URL parsing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.contrib.messages import get_messages
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from chat import app_settings, limits
from chat.events import client_ip
from chat.middleware import AGE_GATE_COOKIE
from chat.models import Channel, FileAttachment, Message, UserStatus
from chat.search import accessible_channels, search_messages
from chat.test_utils import enable_registration, flush_throttle_redis

REPO = str(settings.BASE_DIR)
PNG_BYTES = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32


def _reset_app_settings():
    app_settings._cache.update(path=None, mtime=None, data=None)


class _DefaultsMixin:
    """Run against built-in app settings (no local app_settings.json)."""

    def use_default_app_settings(self):
        override = override_settings(APP_SETTINGS_PATH='/nonexistent/flack-app-settings.json')
        override.enable()
        _reset_app_settings()

        def _undo():
            override.disable()
            _reset_app_settings()
        self.addCleanup(_undo)


# --- 1. Authenticated media -------------------------------------------------

class ProtectedMediaTests(_DefaultsMixin, TestCase):
    def setUp(self):
        self.use_default_app_settings()
        self.media_root = tempfile.mkdtemp(prefix='flack-media-test-')
        self.addCleanup(shutil.rmtree, self.media_root)
        override = override_settings(MEDIA_ROOT=self.media_root, USE_X_ACCEL_REDIRECT=False)
        override.enable()
        self.addCleanup(override.disable)

        self.alice = User.objects.create_user('alice', password='pw-Alice-123!')  # pragma: allowlist secret
        self.bob = User.objects.create_user('bob', password='pw-Bob-123!')  # pragma: allowlist secret
        self.group = Group.objects.create(name='team')
        self.alice.groups.add(self.group)
        self.team = Channel.objects.create(name='team-room', group=self.group)
        self.team.members.add(self.alice)
        self.public = Channel.objects.create(name='general')

        self.team_png = self._attach(self.team, 'attachments/plan.png', PNG_BYTES)
        self.public_png = self._attach(self.public, 'attachments/cat.png', PNG_BYTES)
        self.public_svg = self._attach(
            self.public, 'attachments/evil.svg',
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)<\/script></svg>')
        self.public_html = self._attach(self.public, 'attachments/page.html', b'<h1>hi</h1>')

        self._write('avatars/alice.png', PNG_BYTES)
        UserStatus.objects.create(user=self.alice, avatar='avatars/alice.png')
        self._write('avatars/orphan.png', PNG_BYTES)
        self._write('secret.txt', b'not an upload')

    def _write(self, rel, data):
        full = os.path.join(self.media_root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'wb') as fh:
            fh.write(data)

    def _attach(self, channel, rel, data):
        self._write(rel, data)
        msg = Message.objects.create(channel=channel, user=self.alice, content='file')
        return FileAttachment.objects.create(message=msg, file=rel)

    def _login(self, user):
        self.client.force_login(user)
        self.client.cookies[AGE_GATE_COOKIE] = '1'

    def _get(self, rel):
        return self.client.get('/media/' + rel)

    def _body(self, resp):
        return b''.join(resp.streaming_content) if resp.streaming else resp.content

    def test_anonymous_redirected_not_served(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self._get('attachments/cat.png')
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('login'), resp['Location'])

    def test_age_gate_no_longer_exempts_media(self):
        resp = self._get('attachments/cat.png')  # no age cookie, not logged in
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('age_gate'), resp['Location'])

    def test_member_gets_group_attachment_inline(self):
        self._login(self.alice)
        resp = self._get('attachments/plan.png')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'image/png')
        self.assertTrue(resp['Content-Disposition'].startswith('inline'))
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
        self.assertIn('private', resp['Cache-Control'])
        self.assertEqual(self._body(resp), PNG_BYTES)

    def test_non_member_gets_404_for_group_attachment(self):
        self._login(self.bob)
        self.assertEqual(self._get('attachments/plan.png').status_code, 404)

    def test_removed_from_group_loses_access(self):
        self._login(self.alice)
        self.alice.groups.remove(self.group)
        self.assertEqual(self._get('attachments/plan.png').status_code, 404)

    def test_public_attachment_for_any_user(self):
        self._login(self.bob)
        self.assertEqual(self._get('attachments/cat.png').status_code, 200)

    def test_dm_attachment_members_only(self):
        dm = Channel.objects.create(name='dm', is_private=True)
        dm.members.add(self.alice)
        self._attach(dm, 'attachments/dm.png', PNG_BYTES)
        self._login(self.bob)
        self.assertEqual(self._get('attachments/dm.png').status_code, 404)
        self._login(self.alice)
        self.assertEqual(self._get('attachments/dm.png').status_code, 200)

    def test_unknown_file_404(self):
        self._login(self.alice)
        self.assertEqual(self._get('attachments/nope.png').status_code, 404)
        # Exists on disk but isn't an attachment or avatar.
        self.assertEqual(self._get('secret.txt').status_code, 404)

    def test_svg_and_html_download_as_octet_stream(self):
        self._login(self.bob)
        for rel in ('attachments/evil.svg', 'attachments/page.html'):
            resp = self._get(rel)
            self.assertEqual(resp.status_code, 200, rel)
            self.assertEqual(resp['Content-Type'], 'application/octet-stream', rel)
            self.assertTrue(resp['Content-Disposition'].startswith('attachment'), rel)
            self.assertEqual(resp['X-Content-Type-Options'], 'nosniff', rel)

    def test_path_traversal_blocked(self):
        self._login(self.alice)
        outside = os.path.join(os.path.dirname(self.media_root), 'flack-outside.txt')
        for rel in ('../flack-outside.txt', 'attachments/../../flack-outside.txt',
                    'attachments/../secret.txt', 'attachments/%2e%2e/secret.txt',
                    'attachments\\..\\secret.txt', './attachments/cat.png',
                    'attachments//cat.png', '/etc/passwd'):
            resp = self._get(rel)
            self.assertEqual(resp.status_code, 404, rel)
        self.assertFalse(os.path.exists(outside))

    def test_attachment_record_pointing_outside_media_root_404(self):
        msg = Message.objects.create(channel=self.public, user=self.alice, content='x')
        FileAttachment.objects.create(message=msg, file='../flack-escape.png')
        self._login(self.alice)
        self.assertEqual(self._get('../flack-escape.png').status_code, 404)

    def test_avatar_needs_login_and_current_avatar(self):
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        self.assertEqual(self._get('avatars/alice.png').status_code, 302)
        self._login(self.bob)
        self.assertEqual(self._get('avatars/alice.png').status_code, 200)
        self.assertEqual(self._get('avatars/orphan.png').status_code, 404)

    def test_x_accel_redirect_mode(self):
        self._login(self.alice)
        with override_settings(USE_X_ACCEL_REDIRECT=True, MEDIA_ACCEL_PREFIX='/internal-media'):
            resp = self._get('attachments/plan.png')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['X-Accel-Redirect'], '/internal-media/attachments/plan.png')
            self.assertEqual(resp.content, b'')
            self.assertEqual(resp['Content-Type'], 'image/png')
            self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')

            resp = self._get('attachments/evil.svg')
            self.assertEqual(resp['X-Accel-Redirect'], '/internal-media/attachments/evil.svg')
            self.assertEqual(resp['Content-Type'], 'application/octet-stream')
            self.assertTrue(resp['Content-Disposition'].startswith('attachment'))

            # Authorization still applies before handing off to nginx.
            self._login(self.bob)
            resp = self._get('attachments/plan.png')
            self.assertEqual(resp.status_code, 404)
            self.assertNotIn('X-Accel-Redirect', resp)

    def test_x_accel_quotes_unusual_names(self):
        self._attach(self.public, 'attachments/my file #1.png', PNG_BYTES)
        self._login(self.alice)
        with override_settings(USE_X_ACCEL_REDIRECT=True, MEDIA_ACCEL_PREFIX='/internal-media'):
            resp = self._get('attachments/my%20file%20%231.png')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['X-Accel-Redirect'], '/internal-media/attachments/my%20file%20%231.png')

    def test_media_url_not_served_as_static(self):
        from django.urls import resolve
        self.assertEqual(resolve('/media/attachments/cat.png').url_name, 'protected_media')

    def test_geofence_does_not_exempt_media(self):
        from chat.middleware import GeofenceMiddleware
        mw = GeofenceMiddleware(lambda r: None)
        factory = RequestFactory()
        with mock.patch('chat.middleware.geofence.is_request_allowed', return_value=False):
            self.assertTrue(mw._blocked(factory.get('/media/attachments/cat.png')))
            self.assertFalse(mw._blocked(factory.get('/static/chat/global.js')))


# --- 2. Search after group removal -----------------------------------------

class SearchGroupRemovalTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice')
        self.bob = User.objects.create_user('bob')
        self.group = Group.objects.create(name='team')
        self.alice.groups.add(self.group)
        self.team = Channel.objects.create(name='team-room', group=self.group)
        # The creator/member list includes alice, as the app does on creation.
        self.team.members.add(self.alice)
        Message.objects.create(channel=self.team, user=self.alice, content='quarterly secret plan')
        self.dm = Channel.objects.create(name='dm', is_private=True)
        self.dm.members.add(self.alice, self.bob)
        Message.objects.create(channel=self.dm, user=self.bob, content='dm secret note')
        self.public = Channel.objects.create(name='general')
        Message.objects.create(channel=self.public, user=self.bob, content='public secret')

    def test_member_finds_group_messages(self):
        self.assertEqual(search_messages(self.alice, 'quarterly').count(), 1)

    def test_removed_member_finds_nothing_in_group(self):
        self.alice.groups.remove(self.group)
        self.alice = User.objects.get(pk=self.alice.pk)
        self.assertEqual(search_messages(self.alice, 'quarterly').count(), 0)
        self.assertNotIn(self.team, accessible_channels(self.alice))

    def test_removed_member_search_view_finds_nothing(self):
        self.alice.groups.remove(self.group)
        self.client.force_login(self.alice)
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self.client.get(reverse('search_messages'), {'q': 'quarterly'})
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'quarterly secret plan')

    def test_dm_and_public_still_searchable(self):
        self.alice.groups.remove(self.group)
        contents = set(search_messages(self.alice, 'secret').values_list('content', flat=True))
        self.assertEqual(contents, {'dm secret note', 'public secret'})

    def test_non_member_never_sees_dm(self):
        carol = User.objects.create_user('carol')
        contents = set(search_messages(carol, 'secret').values_list('content', flat=True))
        self.assertEqual(contents, {'public secret'})


# --- 3. Registration closed by default --------------------------------------

class RegistrationDefaultTests(_DefaultsMixin, TestCase):
    def setUp(self):
        flush_throttle_redis()
        self.use_default_app_settings()
        self.client.cookies[AGE_GATE_COOKIE] = '1'

    def _data(self):
        return {
            'username': 'newbie', 'password1': 'Str0ng!pass',  # pragma: allowlist secret
            'password2': 'Str0ng!pass',  # pragma: allowlist secret
            'birth_date': '1980-01-01', 'gender': 'M', 'city': 'Springfield', 'state': 'IL',
        }

    def test_default_setting_is_closed(self):
        self.assertFalse(app_settings.get('registration_enabled'))

    def test_get_redirects_to_login(self):
        resp = self.client.get(reverse('register'))
        self.assertRedirects(resp, reverse('login'), fetch_redirect_response=False)

    def test_post_does_not_create_user(self):
        resp = self.client.post(reverse('register'), self._data())
        self.assertRedirects(resp, reverse('login'), fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(username='newbie').exists())

    def test_login_page_hides_signup_link(self):
        resp = self.client.get(reverse('login'))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'href="' + reverse('register') + '"')
        self.assertContains(resp, 'Ask an administrator')

    def test_enabled_shows_link_and_allows_signup(self):
        enable_registration(self)
        resp = self.client.get(reverse('login'))
        self.assertContains(resp, 'href="' + reverse('register') + '"')
        self.assertEqual(self.client.get(reverse('register')).status_code, 200)


# --- 4. Sign-up throttle uses the trusted client IP --------------------------

class RegisterThrottleIpTests(TestCase):
    def setUp(self):
        flush_throttle_redis()
        self.addCleanup(flush_throttle_redis)
        enable_registration(self)
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        self.factory = RequestFactory()

    def test_client_ip_ignores_xff_without_trusted_proxy(self):
        req = self.factory.get('/', REMOTE_ADDR='10.0.0.5', HTTP_X_FORWARDED_FOR='203.0.113.9')
        with override_settings(GEOFENCE_TRUSTED_PROXY_COUNT=0):
            self.assertEqual(client_ip(req), '10.0.0.5')

    def test_client_ip_uses_rightmost_with_one_proxy(self):
        req = self.factory.get('/', REMOTE_ADDR='127.0.0.1',
                               HTTP_X_FORWARDED_FOR='198.51.100.1, 203.0.113.9')
        with override_settings(GEOFENCE_TRUSTED_PROXY_COUNT=1):
            # A client-supplied leftmost entry can't change the answer.
            self.assertEqual(client_ip(req), '203.0.113.9')

    def test_client_ip_missing_is_dash(self):
        req = self.factory.get('/')
        req.META.pop('REMOTE_ADDR', None)
        self.assertEqual(client_ip(req), '-')

    def _throttled(self, resp):
        return any('Too many sign-up attempts' in str(m) for m in get_messages(resp.wsgi_request))

    def _skip_without_redis(self):
        if limits._login_redis() is None:
            self.skipTest('Redis not available')
        try:
            limits._login_redis().ping()
        except Exception:
            self.skipTest('Redis not available')

    def test_rotating_xff_does_not_bypass_limit(self):
        self._skip_without_redis()
        with override_settings(GEOFENCE_TRUSTED_PROXY_COUNT=0), \
                mock.patch.object(limits, 'REGISTER_MAX_ATTEMPTS', 2):
            results = []
            for i in range(3):
                resp = self.client.post(reverse('register'), {'username': ''},
                                        HTTP_X_FORWARDED_FOR='203.0.113.%d' % (i + 1))
                results.append(self._throttled(resp))
        self.assertEqual(results, [False, False, True])

    def test_rotating_leftmost_xff_behind_proxy_does_not_bypass(self):
        self._skip_without_redis()
        with override_settings(GEOFENCE_TRUSTED_PROXY_COUNT=1), \
                mock.patch.object(limits, 'REGISTER_MAX_ATTEMPTS', 2):
            results = []
            for i in range(3):
                xff = '198.51.100.%d, 203.0.113.50' % (i + 1)
                resp = self.client.post(reverse('register'), {'username': ''},
                                        HTTP_X_FORWARDED_FOR=xff)
                results.append(self._throttled(resp))
        self.assertEqual(results, [False, False, True])

    def test_throttle_keyed_on_trusted_ip(self):
        req = self.factory.post('/register/', REMOTE_ADDR='10.0.0.7',
                                HTTP_X_FORWARDED_FOR='203.0.113.77')
        with override_settings(GEOFENCE_TRUSTED_PROXY_COUNT=0), \
                mock.patch('chat.limits.register_allowed', return_value=True) as allowed:
            from chat.views import register
            from django.contrib.messages.storage.fallback import FallbackStorage
            from django.contrib.sessions.backends.db import SessionStore
            req.session = SessionStore()
            req._messages = FallbackStorage(req)
            req.user = mock.Mock(is_authenticated=False)
            register(req)
        allowed.assert_called_once_with('10.0.0.7')


# --- 5. restart_app.sh -------------------------------------------------------

class RestartScriptTests(TestCase):
    def test_debug_defaults_false(self):
        with open(os.path.join(REPO, 'restart_app.sh')) as fh:
            src = fh.read()
        self.assertIn('export DJANGO_DEBUG="$' + '{DJANGO_DEBUG:-False}"', src)
        import re
        # No line assigns DEBUG=True (the comment telling devs how to opt in is fine).
        self.assertIsNone(re.search(r'^\s*(export\s+)?DJANGO_DEBUG=["\']?True', src, re.M))

    def test_script_parses(self):
        if not shutil.which('bash'):
            self.skipTest('bash not available')
        subprocess.run(['bash', '-n', os.path.join(REPO, 'restart_app.sh')], check=True)


# --- 7. Vendored scripts + CSP -------------------------------------------------

class CspAndVendoringTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('alice')
        self.client.cookies[AGE_GATE_COOKIE] = '1'

    def test_csp_and_nosniff_on_pages(self):
        resp = self.client.get(reverse('login'))
        csp = resp['Content-Security-Policy']
        for directive in ("default-src 'self'", "script-src 'self' 'unsafe-inline'",
                          "connect-src 'self' ws: wss:", "object-src 'none'",
                          "frame-ancestors 'none'", "base-uri 'self'", "form-action 'self'"):
            self.assertIn(directive, csp)
        self.assertNotIn('cdn.jsdelivr.net', csp)
        self.assertNotIn('cdnjs', csp)
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')

    def test_csp_override_and_disable(self):
        with override_settings(CONTENT_SECURITY_POLICY="default-src 'none'"):
            self.assertEqual(self.client.get(reverse('login'))['Content-Security-Policy'],
                             "default-src 'none'")
        with override_settings(CONTENT_SECURITY_POLICY=''):
            self.assertNotIn('Content-Security-Policy', self.client.get(reverse('login')))

    def _assert_no_external_assets(self, html):
        for needle in ('cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'unpkg.com',
                       'src="http', "src='http", 'href="https://cdn'):
            self.assertNotIn(needle, html)

    def test_chat_room_uses_vendored_assets(self):
        channel = Channel.objects.create(name='general')
        self.client.force_login(self.user)
        resp = self.client.get(reverse('chat_room', args=[channel.id]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self._assert_no_external_assets(html)
        for asset in ('chat/vendor/marked-18.4.2/marked.umd.js',
                      'chat/vendor/dompurify-3.5.1/purify.min.js',
                      'chat/vendor/highlight-11.9.0/highlight.min.js',
                      'chat/vendor/emoji-picker-element-1.30.2/index.js',
                      'emoji-picker-element-data-1.9.0/en/emojibase/data.json'):
            self.assertIn(asset, html)

    def test_profile_uses_vendored_emoji_picker(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('profile_settings'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self._assert_no_external_assets(html)
        self.assertIn('chat/vendor/emoji-picker-element-1.30.2/index.js', html)

    def test_vendored_files_exist(self):
        base = os.path.join(REPO, 'chat', 'static', 'chat', 'vendor')
        for rel in ('README.md',
                    'marked-18.4.2/marked.umd.js', 'dompurify-3.5.1/purify.min.js',
                    'highlight-11.9.0/highlight.min.js', 'highlight-11.9.0/atom-one-dark.min.css',
                    'emoji-picker-element-1.30.2/index.js', 'emoji-picker-element-1.30.2/picker.js',
                    'emoji-picker-element-1.30.2/database.js',
                    'emoji-picker-element-data-1.9.0/en/emojibase/data.json'):
            self.assertTrue(os.path.isfile(os.path.join(base, rel)), rel)
        with open(os.path.join(base, 'emoji-picker-element-data-1.9.0/en/emojibase/data.json')) as fh:
            self.assertGreater(len(json.load(fh)), 1000)

    def test_templates_have_no_cdn_urls(self):
        tdir = os.path.join(REPO, 'chat', 'templates')
        for root, _dirs, files in os.walk(tdir):
            for name in files:
                with open(os.path.join(root, name)) as fh:
                    src = fh.read()
                for needle in ('cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'unpkg.com'):
                    self.assertNotIn(needle, src, name)


# --- 8. Proxy/CSRF settings from the environment, Redis config ---------------

def _load_settings(extra_env):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('DJANGO_', 'CSRF_', 'REDIS_'))}
    env.update({
        'DJANGO_SETTINGS_MODULE': 'settings',
        'DJANGO_DEBUG': 'False',
        'DJANGO_SECRET_KEY': 'test-only-not-a-real-key-0123456789abcdef',  # pragma: allowlist secret
        'DJANGO_ALLOWED_HOSTS': 'flack.example.ts.net',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    env.update(extra_env)
    code = (
        'import json, django; from django.conf import settings as s; '
        'print(json.dumps({"csrf": s.CSRF_TRUSTED_ORIGINS, '
        '"proxy": getattr(s, "SECURE_PROXY_SSL_HEADER", None), '
        '"accel": s.USE_X_ACCEL_REDIRECT, "prefix": s.MEDIA_ACCEL_PREFIX, '
        '"hosts": s.CHANNEL_LAYERS["default"]["CONFIG"]["hosts"], '
        '"csp": s.CONTENT_SECURITY_POLICY}))'
    )
    out = subprocess.run([sys.executable, '-c', code], cwd=REPO, env=env,
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


class EnvSettingsTests(TestCase):
    def test_defaults(self):
        s = _load_settings({})
        self.assertEqual(s['csrf'], [])
        self.assertIsNone(s['proxy'])
        self.assertFalse(s['accel'])
        self.assertEqual(s['prefix'], '/internal-media')
        self.assertEqual(s['hosts'], [['127.0.0.1', 6379]])

    def test_csrf_and_tls_proxy_from_env(self):
        s = _load_settings({
            'CSRF_TRUSTED_ORIGINS': 'https://flack.example.ts.net, https://chat.example.com,',
            'DJANGO_BEHIND_TLS_PROXY': 'True',
            'DJANGO_USE_X_ACCEL_REDIRECT': 'yes',
            'DJANGO_MEDIA_ACCEL_PREFIX': '/protected/',
            'DJANGO_CSP': "default-src 'self'",
        })
        self.assertEqual(s['csrf'], ['https://flack.example.ts.net', 'https://chat.example.com'])
        self.assertEqual(s['proxy'], ['HTTP_X_FORWARDED_PROTO', 'https'])
        self.assertTrue(s['accel'])
        self.assertEqual(s['prefix'], '/protected')
        self.assertEqual(s['csp'], "default-src 'self'")

    def test_tls_proxy_works_in_debug_too(self):
        s = _load_settings({'DJANGO_DEBUG': 'True', 'DJANGO_BEHIND_TLS_PROXY': '1'})
        self.assertEqual(s['proxy'], ['HTTP_X_FORWARDED_PROTO', 'https'])

    def test_tls_proxy_false_values(self):
        for val in ('False', '0', 'no', ''):
            self.assertIsNone(_load_settings({'DJANGO_BEHIND_TLS_PROXY': val})['proxy'], val)

    def test_redis_url_in_channel_layer(self):
        url = 'redis://:example-pass@127.0.0.1:6380/2'  # pragma: allowlist secret
        self.assertEqual(_load_settings({'REDIS_URL': url})['hosts'], [url])


class RedisConfigTests(TestCase):
    def _env(self, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith('REDIS_')}
        clean.update(env)
        return mock.patch.dict(os.environ, clean, clear=True)

    def test_defaults(self):
        from chat import redis_config as rc
        with self._env():
            self.assertEqual(rc.redis_params(), {'host': '127.0.0.1', 'port': 6379, 'db': 0})
            self.assertEqual(rc.channel_layer_hosts(), [('127.0.0.1', 6379)])

    def test_password_fields(self):
        from chat import redis_config as rc
        with self._env(REDIS_HOST='127.0.0.1', REDIS_PORT='6390', REDIS_DB='3',
                       REDIS_PASSWORD='example-pass'):  # pragma: allowlist secret
            self.assertEqual(rc.redis_params(), {'host': '127.0.0.1', 'port': 6390, 'db': 3,
                                                 'password': 'example-pass'})  # pragma: allowlist secret
            self.assertEqual(rc.channel_layer_hosts(), [{
                'address': ('127.0.0.1', 6390), 'db': 3,
                'password': 'example-pass'}])  # pragma: allowlist secret

    def test_url_overrides_fields(self):
        from chat import redis_config as rc
        url = 'rediss://:p%40ss@redis.example.com:6390/4'  # pragma: allowlist secret
        with self._env(REDIS_URL=url, REDIS_HOST='ignored.example.com'):
            self.assertEqual(rc.redis_params(), {'host': 'redis.example.com', 'port': 6390, 'db': 4,
                                                 'password': 'p@ss', 'ssl': True})  # pragma: allowlist secret
            self.assertEqual(rc.channel_layer_hosts(), [url])
