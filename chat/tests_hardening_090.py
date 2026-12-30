"""Tests for the 0.9.0 security and reliability hardening."""
import io
import re
import tempfile
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import redis
import redis.asyncio as aioredis
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image, PngImagePlugin

from . import apitokens, consumers, events, geofence, limits
from .forms import UserProfileForm
from .middleware import AGE_GATE_COOKIE
from .models import APIToken, Channel, GeofenceAllowlist, GeofenceRule, InviteToken, Message, UserStatus
from .test_utils import flush_throttle_redis

PASSWORD = 'GoodPass1!'  # pragma: allowlist secret
IP = '192.0.2.10'
OTHER_IP = '192.0.2.11'
PUBLIC_IP = '8.8.8.8'


class RedisTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.r = redis.Redis(host='localhost', port=6379, db=0)
        try:
            self.r.ping()
        except redis.RedisError:
            self.skipTest('Redis not available')
        patcher = mock.patch.object(limits, '_login_redis_client', self.r)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._clear()
        self.addCleanup(self._clear)
        self.user = User.objects.create_user(
            'hardener', 'hardener@example.com', PASSWORD, is_staff=True, is_superuser=True,
        )
        self.other = User.objects.create_user('second', 'second@example.com', PASSWORD)
        self.client.cookies[AGE_GATE_COOKIE] = '1'

    def _clear(self):
        flush_throttle_redis()
        keys = list(self.r.scan_iter('rate_api_read_*'))
        keys += [b'rate_msg_987655']
        if keys:
            self.r.delete(*keys)

    def login(self, username='hardener', password=PASSWORD, path='/login/', ip=IP):
        return self.client.post(path, {'username': username, 'password': password}, REMOTE_ADDR=ip)


class EventLogTests(SimpleTestCase):
    def test_control_characters_removed(self):
        controls = ''.join(chr(c) for c in (0, 9, 10, 13, 27, 127, 133, 0x2028, 0x2029, 0x202E))
        line = events._format('login' + controls, {
            'user' + controls: 'alice' + controls + 'bob smith',
            'count': 3,
            'missing': None,
        })
        self.assertEqual(line, 'action=login user=alicebob_smith count=3')
        self.assertEqual(len(line.splitlines()), 1)

    def test_logged_event_is_single_line(self):
        with self.assertLogs('flack.events', level='INFO') as cm:
            events.log_user_event('login_failed', username='alice' + chr(13) + chr(10) + 'second')
        self.assertEqual(cm.records[0].getMessage(), 'action=login_failed username=alicesecond')


class RedisRecoveryTests(SimpleTestCase):
    def test_sync_client_retries_after_cooldown(self):
        client = object()
        clock = SimpleNamespace(now=100.0)
        fake_time = SimpleNamespace(monotonic=lambda: clock.now)
        with mock.patch.object(limits, '_login_redis_client', None), \
                mock.patch.object(limits, '_login_redis_retry_at', 0.0), \
                mock.patch.object(limits, 'time', fake_time), \
                mock.patch('redis.Redis', side_effect=[ConnectionError('down'), ConnectionError('down'), client]) as make:
            self.assertIsNone(limits._login_redis())
            clock.now += limits.REDIS_RETRY_COOLDOWN - 1
            self.assertIsNone(limits._login_redis())
            self.assertEqual(make.call_count, 1)
            clock.now += 1
            self.assertIsNone(limits._login_redis())
            self.assertEqual(make.call_count, 2)
            clock.now += limits.REDIS_RETRY_COOLDOWN
            self.assertIs(limits._login_redis(), client)
            self.assertIs(limits._login_redis(), client)
            self.assertEqual(make.call_count, 3)

    async def test_async_client_retries_after_cooldown(self):
        bad = mock.Mock()
        bad.ping = mock.AsyncMock(side_effect=ConnectionError('down'))
        bad.aclose = mock.AsyncMock()
        good = mock.Mock()
        good.ping = mock.AsyncMock(return_value=True)
        clock = SimpleNamespace(now=100.0)
        fake_time = SimpleNamespace(monotonic=lambda: clock.now)
        with mock.patch.object(consumers, '_redis_pool', None), \
                mock.patch.object(consumers, '_redis_retry_at', 0.0), \
                mock.patch.object(consumers, 'time', fake_time), \
                mock.patch('chat.consumers.aioredis.Redis', side_effect=[bad, good]) as make, \
                self.assertLogs('chat.consumers', level='WARNING'):
            self.assertIsNone(await consumers.get_redis())
            bad.aclose.assert_awaited_once()
            clock.now += consumers.REDIS_RETRY_COOLDOWN - 1
            self.assertIsNone(await consumers.get_redis())
            self.assertEqual(make.call_count, 1)
            clock.now += 1
            self.assertIs(await consumers.get_redis(), good)
            self.assertIs(await consumers.get_redis(), good)
            self.assertEqual(make.call_count, 2)


class AtomicCounterTests(RedisTestCase):
    def assert_ttl(self, key, lower, upper):
        ttl = self.r.ttl(key)
        self.assertGreaterEqual(ttl, lower, key)
        self.assertLessEqual(ttl, upper, key)

    def test_message_counter_sets_and_preserves_expiry(self):
        key = 'rate_msg_987655'
        self.assertTrue(limits.check_rate_sync(self.r, 987655))
        self.assert_ttl(key, 1, limits.RATE_LIMIT_WINDOW)
        self.r.expire(key, 3)
        self.assertTrue(limits.check_rate_sync(self.r, 987655))
        self.assert_ttl(key, 1, 3)
        self.r.persist(key)
        self.assertEqual(self.r.ttl(key), -1)
        self.assertTrue(limits.check_rate_sync(self.r, 987655))
        self.assert_ttl(key, 1, limits.RATE_LIMIT_WINDOW)

    async def _async_increment(self):
        client = aioredis.Redis(host='localhost', port=6379, db=0)
        try:
            return await limits.check_rate_async(client, 987655)
        finally:
            await client.aclose()

    def test_async_message_counter_sets_expiry(self):
        import asyncio
        for _ in range(limits.RATE_LIMIT_MAX):
            self.assertTrue(asyncio.run(self._async_increment()))
        self.assertFalse(asyncio.run(self._async_increment()))
        self.assert_ttl('rate_msg_987655', 1, limits.RATE_LIMIT_WINDOW)

    def test_login_and_registration_counters_use_single_atomic_command(self):
        with mock.patch.object(self.r, 'eval', wraps=self.r.eval) as evaluate, \
                mock.patch.object(self.r, 'incr', side_effect=AssertionError('separate INCR')), \
                mock.patch.object(self.r, 'expire', side_effect=AssertionError('separate EXPIRE')):
            limits.record_login_failure(IP, 'hardener')
            self.assertEqual(evaluate.call_count, 1)
            self.assertTrue(limits.register_allowed(IP))
            self.assertEqual(evaluate.call_count, 2)
            self.addCleanup(self.r.delete, f'register_attempts_{IP}')
        self.assert_ttl(limits._login_key(IP, 'hardener'), 1, limits.LOGIN_LOCKOUT_WINDOW)
        self.assert_ttl(limits._login_ip_key(IP), 1, limits.LOGIN_LOCKOUT_WINDOW)
        self.assert_ttl(f'register_attempts_{IP}', 1, limits.REGISTER_WINDOW)


class LoginLockoutTests(RedisTestCase):
    def fail(self, username='hardener', count=None, path='/login/'):
        for _ in range(limits.LOGIN_MAX_ATTEMPTS if count is None else count):
            self.login(username, 'wrong-password', path=path)

    def test_lockout_is_per_ip_and_username(self):
        self.fail()
        resp = self.login()
        self.assertContains(resp, 'Too many failed login attempts')
        self.assertContains(self.login(username='HARDENER'), 'Too many failed login attempts')
        # Another user behind the same IP can still sign in.
        self.assertEqual(self.login(username='second').status_code, 302)
        self.client.logout()
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        # The locked user can sign in from a different IP.
        self.assertEqual(self.login(ip=OTHER_IP).status_code, 302)

    def test_ip_cap_spans_usernames_and_survives_success(self):
        with mock.patch.object(limits, 'LOGIN_IP_MAX_ATTEMPTS', 3):
            limits.record_login_failure(IP, 'one')
            limits.record_login_failure(IP, 'two')
            self.assertEqual(self.login(username='second').status_code, 302)
            self.client.logout()
            self.client.cookies[AGE_GATE_COOKIE] = '1'
            limits.record_login_failure(IP, 'three')
            self.assertTrue(limits.is_login_locked(IP, 'hardener'))
            self.assertGreater(limits.login_lockout_remaining(IP, 'hardener'), 0)
            self.assertContains(self.login(), 'Too many failed login attempts')
            self.assertContains(self.login(path='/admin/login/'), 'Too many failed login attempts')
            self.assertFalse(limits.is_login_locked(OTHER_IP, 'hardener'))

    def test_admin_login_shares_lockout(self):
        self.fail(path='/admin/login/')
        self.assertContains(self.login(path='/admin/login/'), 'Too many failed login attempts')
        self.assertContains(self.login(), 'Too many failed login attempts')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_admin_login_success_and_staff_check(self):
        self.login(password='wrong-password', path='/admin/login/')  # pragma: allowlist secret
        resp = self.login(path='/admin/login/')
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(self.r.exists(limits._login_key(IP, 'hardener')))
        self.client.logout()
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self.login(username='second', path='/admin/login/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)


class ApiReadLimitTests(RedisTestCase):
    def setUp(self):
        super().setUp()
        self.raw, self.token = apitokens.create_token(self.user, 'test')
        self.channel = Channel.objects.create(name='hardening')
        self.channel.members.add(self.user)

    def api_get(self, path='/api/v1/me/', raw=None, **extra):
        return self.client.get(path, HTTP_AUTHORIZATION='Bearer ' + (raw or self.raw), **extra)

    def test_reads_limited_per_user_across_tokens_and_sessions(self):
        other_raw, _ = apitokens.create_token(self.other, 'other')
        with mock.patch.object(limits, 'API_READ_LIMIT_MAX', 2):
            self.assertEqual(self.api_get().status_code, 200)
            self.client.force_login(self.user)
            self.assertEqual(self.client.get('/api/v1/channels/').status_code, 200)
            resp = self.api_get('/api/v1/search/?q=hello')
            self.assertEqual(resp.status_code, 429)
            self.assertEqual(resp.json()['error']['code'], 'rate_limited')
            self.assertGreater(int(resp['Retry-After']), 0)
            self.assertLessEqual(int(resp['Retry-After']), limits.API_READ_LIMIT_WINDOW)
            self.assertEqual(self.api_get(raw=other_raw).status_code, 200)

    def test_unauthenticated_reads_limited_per_ip(self):
        with mock.patch.object(limits, 'API_READ_LIMIT_MAX', 2):
            for _ in range(2):
                resp = self.client.get('/api/v1/me/', REMOTE_ADDR=IP)
                self.assertEqual(resp.status_code, 401)
            self.assertEqual(self.client.get('/api/v1/me/', REMOTE_ADDR=IP).status_code, 429)
            self.assertEqual(self.client.get('/api/v1/me/', REMOTE_ADDR=OTHER_IP).status_code, 401)
            self.assertEqual(self.api_get(REMOTE_ADDR=IP).status_code, 200)

    def test_read_limit_fails_open_without_redis(self):
        with mock.patch.object(limits, '_login_redis', return_value=None):
            self.assertEqual(self.api_get().status_code, 200)

    def test_search_offset_and_query_bounds(self):
        self.assertEqual(self.api_get('/api/v1/search/?q=hello&offset=1000').status_code, 200)
        self.assertEqual(self.api_get('/api/v1/search/?q=hello&offset=1001').status_code, 400)
        self.assertEqual(self.api_get('/api/v1/search/?q=hello&limit=201').status_code, 400)
        self.assertEqual(self.api_get('/api/v1/search/?q=' + 'a' * 501).status_code, 400)

    def test_search_count_is_capped(self):
        Message.objects.bulk_create([
            Message(channel=self.channel, user=self.user, content='matching message')
            for _ in range(5)
        ])
        data = self.api_get('/api/v1/search/?q=matching').json()
        self.assertEqual(data['total'], 5)
        self.assertFalse(data['total_capped'])
        with mock.patch('chat.api_v1.MAX_SEARCH_COUNT', 3):
            data = self.api_get('/api/v1/search/?q=matching&limit=2').json()
        self.assertEqual(data['total'], 3)
        self.assertTrue(data['total_capped'])
        self.assertEqual(len(data['results']), 2)


class TokenExpiryTests(RedisTestCase):
    def get_me(self, raw):
        return self.client.get('/api/v1/me/', HTTP_AUTHORIZATION='Bearer ' + raw)

    def test_token_never_expires_by_default(self):
        raw, token = apitokens.create_token(self.user, 'forever')
        self.assertIsNone(token.expires_at)
        self.assertEqual(self.get_me(raw).status_code, 200)

    def test_expired_token_rejected_without_updating_last_use(self):
        expiry = timezone.now() + timedelta(days=1)
        raw, token = apitokens.create_token(self.user, 'temporary', expires_at=expiry)
        self.assertEqual(self.get_me(raw).status_code, 200)
        token.refresh_from_db()
        last_used = token.last_used_at
        with mock.patch('django.utils.timezone.now', return_value=expiry):
            self.assertIsNone(apitokens.lookup_token(raw))
            self.assertEqual(self.get_me(raw).status_code, 401)
            self.assertFalse(token.is_active)
        token.refresh_from_db()
        self.assertEqual(token.last_used_at, last_used)

    def test_create_rejects_past_or_naive_expiry(self):
        with self.assertRaises(ValueError):
            apitokens.create_token(self.user, 'past', expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            apitokens.create_token(
                self.user, 'naive', expires_at=timezone.now().replace(tzinfo=None) + timedelta(days=1),
            )

    def test_token_page_creates_and_displays_expiry(self):
        self.client.force_login(self.user)
        before = timezone.now()
        resp = self.client.post(reverse('api_tokens'), {
            'name': 'weekly', 'scope': 'read', 'expires_in_days': '7',
        })
        self.assertEqual(resp.status_code, 200)
        token = APIToken.objects.get(name='weekly')
        self.assertGreaterEqual(token.expires_at, before + timedelta(days=7))
        self.assertLessEqual(token.expires_at, timezone.now() + timedelta(days=7))
        self.assertContains(resp, 'Active (expires')

        resp = self.client.post(reverse('api_tokens'), {'name': 'default', 'scope': 'read'})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(APIToken.objects.get(name='default').expires_at)

        for value in ('0', '-1', 'abc', '3651'):
            resp = self.client.post(reverse('api_tokens'), {
                'name': 'invalid', 'scope': 'read', 'expires_in_days': value,
            })
            self.assertEqual(resp.status_code, 400, value)
        self.assertFalse(APIToken.objects.filter(name='invalid').exists())

        APIToken.objects.filter(pk=token.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.client.get(reverse('api_tokens')), 'Expired')


class AvatarTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.user = User.objects.create_user('avataruser')
        self.status = UserStatus.objects.create(user=self.user)

    def upload(self, fmt='PNG', name='personal-photo.png', size=(12, 8), **save):
        buf = io.BytesIO()
        Image.new('RGB', size, 'blue').save(buf, format=fmt, **save)
        return SimpleUploadedFile(name, buf.getvalue())

    def form(self, upload=None, data=None):
        files = {'avatar': upload} if upload is not None else {}
        return UserProfileForm(data=data or {}, files=files, instance=self.status)

    def assert_valid(self, form):
        self.assertTrue(form.is_valid(), form.errors)

    def test_jpeg_reencoded_with_uuid_name_and_metadata_removed(self):
        exif = Image.Exif()
        exif[0x010F] = 'Example Camera'
        exif[0x0112] = 6  # Rotate 90 degrees when displayed.
        form = self.form(self.upload('JPEG', 'personal-photo.jpg', exif=exif, comment=b'private comment'))
        self.assert_valid(form)
        saved = form.save()
        self.assertRegex(saved.avatar.name, r'^avatars/[0-9a-f]{32}\.jpg$')
        with saved.avatar.open('rb') as fh:
            data = fh.read()
        self.assertNotIn(b'Example Camera', data)
        self.assertNotIn(b'private comment', data)
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertEqual(len(image.getexif()), 0)
            self.assertEqual(image.size, (8, 12))

    def test_png_metadata_removed_and_names_unique(self):
        meta = PngImagePlugin.PngInfo()
        meta.add_text('Author', 'Example Person')
        names = []
        for _ in range(2):
            form = self.form(self.upload(pnginfo=meta))
            self.assert_valid(form)
            avatar = form.cleaned_data['avatar']
            names.append(avatar.name)
            with Image.open(io.BytesIO(avatar.read())) as image:
                self.assertNotIn('Author', image.info)
        self.assertNotEqual(names[0], names[1])
        self.assertTrue(all(re.fullmatch(r'[0-9a-f]{32}\.png', n) for n in names))

    def test_animated_gif_remains_animated(self):
        buf = io.BytesIO()
        first = Image.new('RGB', (8, 8), 'red')
        second = Image.new('RGB', (8, 8), 'green')
        first.save(buf, format='GIF', save_all=True, append_images=[second], duration=100, loop=0)
        form = self.form(SimpleUploadedFile('animated.gif', buf.getvalue()))
        self.assert_valid(form)
        avatar = form.cleaned_data['avatar']
        self.assertTrue(avatar.name.endswith('.gif'))
        with Image.open(io.BytesIO(avatar.read())) as image:
            self.assertEqual(image.n_frames, 2)

    def test_oversized_avatar_rejected(self):
        upload = self.upload()
        data = upload.read()
        data += b'0' * (UserProfileForm.MAX_AVATAR_SIZE + 1 - len(data))
        form = self.form(SimpleUploadedFile('large.png', data))
        self.assertFalse(form.is_valid())
        self.assertIn('Maximum size is 2 MB', str(form.errors['avatar']))

    def test_unsupported_and_corrupt_images_rejected(self):
        for upload in (
            self.upload('BMP', 'image.bmp'),
            SimpleUploadedFile('bad.png', b'not an image'),
        ):
            form = self.form(upload)
            self.assertFalse(form.is_valid())
            self.assertIn('avatar', form.errors)

    def test_existing_avatar_kept_when_no_new_upload(self):
        form = self.form(self.upload())
        self.assert_valid(form)
        name = form.save().avatar.name
        form = self.form(data={'status_message': 'Hello'})
        self.assert_valid(form)
        self.assertEqual(form.save().avatar.name, name)


class CookieAndHeaderTests(TestCase):
    def setUp(self):
        raw = 'synthetic-invite-for-testing'
        self.raw = raw
        InviteToken.objects.create(
            token_hash=InviteToken.hash_token(raw),
            token_prefix='synthetic',
            expires_at=timezone.now() + timedelta(days=1),
        )

    def assert_private(self, resp):
        self.assertEqual(resp['Cache-Control'], 'no-store, private')
        self.assertEqual(resp['Referrer-Policy'], 'same-origin')

    def test_age_gate_cookie_secure_outside_debug(self):
        for debug in (False, True):
            with self.subTest(debug=debug), override_settings(DEBUG=debug):
                resp = self.client.post(reverse('age_gate'), {'confirm': 'yes', 'next': '/'})
                cookie = resp.cookies[AGE_GATE_COOKIE]
                self.assertEqual(bool(cookie['secure']), not debug)
                self.assertTrue(cookie['httponly'])

    def test_invite_responses_are_private(self):
        landing = self.client.get(reverse('invite_landing', args=[self.raw]))
        self.assert_private(landing)
        target = reverse('register') + '?invite=' + self.raw

        gate = self.client.get(target)
        self.assertEqual(gate.status_code, 302)
        self.assert_private(gate)
        self.assert_private(self.client.get(gate['Location']))

        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self.client.get(target)
        self.assertContains(resp, self.raw)
        self.assert_private(resp)
        self.assert_private(self.client.post(reverse('register'), {'invite': self.raw}))
        self.assert_private(self.client.get(reverse('register') + '?invite=unknown'))

    def test_registration_without_invite_keeps_default_headers(self):
        from .test_utils import enable_registration
        enable_registration(self)
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        resp = self.client.get(reverse('register'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Referrer-Policy'], 'same-origin')
        self.assertNotEqual(resp.get('Cache-Control'), 'no-store, private')

    def test_permissions_policy_and_session_lifetime(self):
        resp = self.client.get(reverse('health'))
        policy = resp['Permissions-Policy']
        for feature in ('camera', 'microphone', 'geolocation'):
            self.assertIn(feature + '=()', policy)
        docs = self.client.get('/api/docs', follow=True)
        self.assertEqual(docs['Permissions-Policy'], policy)
        self.assertEqual(settings.SESSION_COOKIE_AGE, 14 * 24 * 60 * 60)
        user = User.objects.create_user('sessionuser', password=PASSWORD)
        self.client.force_login(user)
        self.assertEqual(self.client.session.get_expiry_age(), settings.SESSION_COOKIE_AGE)


class GeofenceCacheTests(TestCase):
    def setUp(self):
        geofence.clear_cache()
        self.addCleanup(geofence.clear_cache)
        real = geofence.app_settings.get

        def fake(key, default=None):
            if key == 'geofence_enabled':
                return True
            return real(key, default)

        p = mock.patch.object(geofence.app_settings, 'get', side_effect=fake)
        p.start()
        self.addCleanup(p.stop)
        self.reader = mock.Mock()
        self.reader.city.return_value = SimpleNamespace(
            location=SimpleNamespace(latitude=43.1, longitude=-89.4),
        )
        p = mock.patch.object(geofence, 'get_reader', return_value=self.reader)
        p.start()
        self.addCleanup(p.stop)
        self.rule = GeofenceRule.objects.create(
            name='Madison', latitude=43.07, longitude=-89.40, radius_miles=200,
        )

    def test_repeated_lookups_use_cache(self):
        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
        with self.assertNumQueries(0):
            self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
        self.reader.city.assert_called_once()

    def test_cache_expires(self):
        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
        # A queryset update does not send model signals, like a change in another process.
        GeofenceRule.objects.filter(pk=self.rule.pk).update(latitude=-30, longitude=30)
        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
        later = geofence.time.monotonic() + geofence.GEOFENCE_CACHE_TTL + 1
        with mock.patch.object(geofence.time, 'monotonic', return_value=later):
            self.assertFalse(geofence.is_ip_allowed(PUBLIC_IP))
        self.assertEqual(self.reader.city.call_count, 2)

    def test_admin_edits_invalidate_cache(self):
        admin = User.objects.create_superuser('geoadmin', 'geoadmin@example.com', PASSWORD)
        self.client.force_login(admin)
        url = reverse('admin_geofence_action')

        def post(**data):
            return self.client.post(url, data, REMOTE_ADDR='127.0.0.1')

        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
        post(action='toggle_rule', rule_id=self.rule.pk)
        # No enabled rules means no enforcement.
        self.assertEqual(geofence._enabled_rules(), [])

        post(action='add_rule', name='Elsewhere', latitude=-30, longitude=30, radius_miles=10)
        self.assertFalse(geofence.is_ip_allowed(PUBLIC_IP))

        post(action='add_allow', cidr=PUBLIC_IP + '/32')
        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))

        entry = GeofenceAllowlist.objects.get(cidr=PUBLIC_IP + '/32')
        post(action='delete_allow', allow_id=entry.pk)
        self.assertFalse(geofence.is_ip_allowed(PUBLIC_IP))

        elsewhere = GeofenceRule.objects.get(name='Elsewhere')
        post(action='delete_rule', rule_id=elsewhere.pk)
        self.assertTrue(geofence.is_ip_allowed(PUBLIC_IP))
