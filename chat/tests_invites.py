"""Tests for admin-issued invite links and branded invite QR codes."""
import base64
import io
import re
import shutil
import subprocess
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .middleware import AGE_GATE_COOKIE
from .models import InviteToken
from .test_utils import enable_registration, flush_throttle_redis

GOOD_PW = 'HasNumb3r!'
WEAK_PW = 'NoNumber!here'


def _age_ok(client):
    client.cookies[AGE_GATE_COOKIE] = '1'


def _reg_data(username='invitee', p1=GOOD_PW, invite=None):
    data = {
        'username': username, 'password1': p1, 'password2': p1,
        'birth_date': '1980-01-01', 'gender': 'M', 'city': 'Springfield',
        'state': 'IL', 'age_acknowledgment': 'on',
    }
    if invite is not None:
        data['invite'] = invite
    return data


def _token_from_url(url):
    parts = urlsplit(url)
    if parts.path.startswith('/invite/'):
        return parts.path[len('/invite/'):].strip('/')
    return parse_qs(parts.query)['invite'][0]


class InviteTestBase(TestCase):
    def setUp(self):
        flush_throttle_redis()
        self.addCleanup(flush_throttle_redis)
        _age_ok(self.client)
        self.admin = User.objects.create_superuser('adm', '', 'Adm1n!pass')  # pragma: allowlist secret
        self.member = User.objects.create_user('member', '', 'Memb3r!pass')  # pragma: allowlist secret

    def create_invite(self, **extra):
        self.client.force_login(self.admin)
        data = {'label': 'For Pat', 'expiry': '72'}
        data.update(extra)
        resp = self.client.post(reverse('admin_invite_create'), data)
        self.client.logout()
        _age_ok(self.client)
        html = resp.content.decode()
        m = re.search(r'id="invite-url"[^>]*value="([^"]+)"', html)
        url = m.group(1).replace('&amp;', '&') if m else None
        return resp, url, (_token_from_url(url) if url else None)


class AdminAccessTests(InviteTestBase):
    def test_anonymous_cannot_create_or_revoke(self):
        resp = self.client.post(reverse('admin_invite_create'), {'expiry': '72'})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('login'), resp['Location'])
        self.assertEqual(InviteToken.objects.count(), 0)
        inv = InviteToken.objects.create(token_hash='a' * 64, expires_at=timezone.now() + timedelta(days=1))
        resp = self.client.post(reverse('admin_invite_revoke', args=[inv.pk]))
        self.assertEqual(resp.status_code, 302)
        inv.refresh_from_db()
        self.assertIsNone(inv.revoked_at)

    def test_non_admin_cannot_create_revoke_or_see_panel(self):
        self.client.force_login(self.member)
        resp = self.client.post(reverse('admin_invite_create'), {'expiry': '72'})
        self.assertRedirects(resp, reverse('channel_list'))
        self.assertEqual(InviteToken.objects.count(), 0)
        inv = InviteToken.objects.create(token_hash='b' * 64, expires_at=timezone.now() + timedelta(days=1))
        resp = self.client.post(reverse('admin_invite_revoke', args=[inv.pk]))
        self.assertRedirects(resp, reverse('channel_list'))
        inv.refresh_from_db()
        self.assertIsNone(inv.revoked_at)
        resp = self.client.get(reverse('custom_admin'))
        self.assertRedirects(resp, reverse('channel_list'))

    def test_staff_but_not_superuser_is_not_admin(self):
        staff = User.objects.create_user('staffer', '', 'St4ff!pass', is_staff=True)  # pragma: allowlist secret
        self.client.force_login(staff)
        resp = self.client.post(reverse('admin_invite_create'), {'expiry': '72'})
        self.assertRedirects(resp, reverse('channel_list'))
        self.assertEqual(InviteToken.objects.count(), 0)

    def test_create_requires_post(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('admin_invite_create'))
        self.assertEqual(resp.status_code, 405)

    def test_admin_dashboard_shows_invite_section(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('custom_admin')).content.decode()
        self.assertIn('Invite Links', html)
        self.assertIn(reverse('admin_invite_create'), html)
        self.assertIn('invites.js', html)
        self.assertIn('chat/style.css?v=28', html)

    def test_invite_timestamps_render_local_time_elements(self):
        resp, url, token = self.create_invite()
        self.assertEqual(resp.status_code, 200)
        created_html = resp.content.decode()
        self.client.force_login(self.admin)
        dash_html = self.client.get(reverse('custom_admin')).content.decode()
        inv = InviteToken.objects.get()
        iso_re = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00'
        # Newly created invite: expiry line.
        self.assertRegex(
            created_html,
            r'<time class="local-time" datetime="' + iso_re + r'" data-time-format="datetime"',
        )
        # Invite table: Created and Expires columns.
        row = re.search(r'<tr data-invite-id="%d".*?</tr>' % inv.id, dash_html, re.S)
        self.assertIsNotNone(row)
        times = re.findall(
            r'<time class="local-time" datetime="([^"]+)" data-time-format="datetime"[^>]*>([^<]*)</time>',
            row.group(0),
        )
        self.assertEqual(len(times), 2, row.group(0))
        from .templatetags.chat_extras import iso_utc
        self.assertEqual([t[0] for t in times], [iso_utc(inv.created_at), iso_utc(inv.expires_at)])
        for _, text in times:
            self.assertTrue(text.endswith(' UTC'), text)


class InviteCreationTests(InviteTestBase):
    def test_create_returns_url_and_branded_qr_and_stores_only_hash(self):
        resp, url, token = self.create_invite()
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(url.startswith('http://testserver/invite/'))
        self.assertGreaterEqual(len(token), 40)
        html = resp.content.decode()
        self.assertIn('data:image/png;base64,', html)
        self.assertIn('download="flack-invite-', html)
        self.assertIn('Copy Link', html)
        self.assertIn('Shown only once', html)
        self.assertIn('no-store', resp['Cache-Control'])

        inv = InviteToken.objects.get()
        self.assertEqual(inv.token_hash, InviteToken.hash_token(token))
        self.assertEqual(len(inv.token_hash), 64)
        self.assertEqual(inv.token_prefix, inv.token_hash[:6])
        self.assertEqual(inv.label, 'For Pat')
        self.assertEqual(inv.created_by, self.admin)
        self.assertAlmostEqual((inv.expires_at - inv.created_at).total_seconds(), 72 * 3600, delta=5)
        # Raw token is not stored anywhere in the row.
        row = ' '.join(str(v) for v in InviteToken.objects.values().get().values())
        self.assertNotIn(token, row)

    def test_qr_data_uri_decodes_to_invite_url(self):
        resp, url, token = self.create_invite()
        html = resp.content.decode()
        b64 = re.search(r'src="data:image/png;base64,([^"]+)"', html).group(1)
        png = base64.b64decode(b64)
        self.assertTrue(png.startswith(b'\x89PNG'))
        decoded = _decode_qr(png)
        if decoded is not None:
            self.assertEqual(decoded, url)

    def test_raw_token_not_shown_again_on_dashboard(self):
        _, url, token = self.create_invite()
        self.client.force_login(self.admin)
        html = self.client.get(reverse('custom_admin')).content.decode()
        self.assertNotIn(token, html)
        self.assertNotIn('data-new-invite', html)
        self.assertIn('For Pat', html)

    def test_custom_and_invalid_expiry(self):
        _, _, _ = self.create_invite(expiry='custom', custom_hours='5')
        inv = InviteToken.objects.get()
        self.assertAlmostEqual((inv.expires_at - inv.created_at).total_seconds(), 5 * 3600, delta=5)
        for bad in ({'expiry': 'custom', 'custom_hours': '0'}, {'expiry': 'custom', 'custom_hours': '721'},
                    {'expiry': 'abc'}, {'expiry': 'custom', 'custom_hours': ''}):
            self.client.force_login(self.admin)
            resp = self.client.post(reverse('admin_invite_create'), bad, follow=True)
            self.client.logout()
            _age_ok(self.client)
            self.assertContains(resp, 'valid expiry')
        self.assertEqual(InviteToken.objects.count(), 1)

    def test_invite_url_honors_tls_proxy_header(self):
        self.client.force_login(self.admin)
        with override_settings(SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https')):
            resp = self.client.post(reverse('admin_invite_create'), {'expiry': '24'},
                                    HTTP_X_FORWARDED_PROTO='https')
        html = resp.content.decode()
        self.assertRegex(html, r'id="invite-url"[^>]*value="https://testserver(:80)?/invite/')
        resp = self.client.post(reverse('admin_invite_create'), {'expiry': '24'})
        self.assertRegex(resp.content.decode(), r'id="invite-url"[^>]*value="http://testserver/invite/')

    def test_csp_allows_data_images_on_create_response(self):
        resp, _, _ = self.create_invite()
        csp = resp.get('Content-Security-Policy', '')
        if csp:
            self.assertRegex(csp, r"img-src[^;]*data:")
            self.assertRegex(csp, r"script-src[^;]*'self'")
        html = resp.content.decode()
        section = html[html.index('class="admin-invites"'):html.index('<!-- User Info Modal -->')]
        for attr in ('onclick=', 'onchange=', 'onsubmit='):
            self.assertNotIn(attr, section)
        self.assertIn('invites.js', html)


class InviteRevokeTests(InviteTestBase):
    def test_admin_revokes_active_invite(self):
        _, _, token = self.create_invite()
        inv = InviteToken.objects.get()
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('admin_invite_revoke', args=[inv.pk]), follow=True)
        self.assertContains(resp, 'revoked')
        inv.refresh_from_db()
        self.assertIsNotNone(inv.revoked_at)
        self.assertEqual(inv.status, 'Revoked')

    def test_revoke_requires_post_and_csrf(self):
        _, _, _ = self.create_invite()
        inv = InviteToken.objects.get()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('admin_invite_revoke', args=[inv.pk])).status_code, 405)
        strict = self.client_class(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(reverse('admin_invite_revoke', args=[inv.pk])).status_code, 403)
        self.assertEqual(strict.post(reverse('admin_invite_create'), {'expiry': '72'}).status_code, 403)


class InviteRegistrationTests(InviteTestBase):
    # Registration stays closed (default) throughout this class.

    def test_register_closed_without_invite(self):
        resp = self.client.get(reverse('register'))
        self.assertRedirects(resp, reverse('login'))

    def test_invite_landing_redirects_to_register(self):
        _, _, token = self.create_invite()
        resp = self.client.get(reverse('invite_landing', args=[token]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], f"{reverse('register')}?invite={token}")
        resp = self.client.get(resp['Location'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'name="invite" value="{token}"')
        self.assertContains(resp, 'data-invite-note')

    def test_valid_invite_registers_when_closed_and_marks_used(self):
        _, _, token = self.create_invite()
        resp = self.client.get(f"{reverse('register')}?invite={token}")
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(reverse('register'), _reg_data(invite=token))
        self.assertRedirects(resp, reverse('channel_list'))
        user = User.objects.get(username='invitee')
        inv = InviteToken.objects.get()
        self.assertIsNotNone(inv.used_at)
        self.assertEqual(inv.used_by, user)
        self.assertEqual(inv.status, 'Used')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_used_invite_cannot_be_reused(self):
        _, _, token = self.create_invite()
        self.client.post(reverse('register'), _reg_data(invite=token))
        self.client.logout()
        _age_ok(self.client)
        _age_ok(self.client)
        resp = self.client.get(f"{reverse('register')}?invite={token}")
        self.assertContains(resp, 'already been used')
        resp = self.client.post(reverse('register'), _reg_data('second', invite=token))
        self.assertContains(resp, 'already been used')
        self.assertFalse(User.objects.filter(username='second').exists())
        resp = self.client.get(reverse('invite_landing', args=[token]), follow=True)
        self.assertContains(resp, 'already been used')

    def test_expired_invite_fails(self):
        _, _, token = self.create_invite()
        InviteToken.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(InviteToken.objects.get().status, 'Expired')
        resp = self.client.get(f"{reverse('register')}?invite={token}")
        self.assertContains(resp, 'expired')
        resp = self.client.post(reverse('register'), _reg_data(invite=token))
        self.assertContains(resp, 'expired')
        self.assertFalse(User.objects.filter(username='invitee').exists())

    def test_revoked_invite_fails(self):
        _, _, token = self.create_invite()
        InviteToken.objects.update(revoked_at=timezone.now())
        resp = self.client.get(f"{reverse('register')}?invite={token}")
        self.assertContains(resp, 'revoked')
        resp = self.client.post(reverse('register'), _reg_data(invite=token))
        self.assertContains(resp, 'revoked')
        self.assertFalse(User.objects.filter(username='invitee').exists())

    def test_bogus_invite_fails(self):
        self.create_invite()
        for bogus in ('not-a-real-token', 'x' * 300):
            resp = self.client.get(f"{reverse('register')}?invite={bogus}")
            self.assertContains(resp, "valid")
            self.assertContains(resp, 'data-invite-error')
        resp = self.client.post(reverse('register'), _reg_data(invite='not-a-real-token'))
        self.assertContains(resp, 'data-invite-error')
        self.assertFalse(User.objects.filter(username='invitee').exists())

    def test_weak_password_keeps_invite_for_retry(self):
        _, _, token = self.create_invite()
        resp = self.client.post(reverse('register'), _reg_data(p1=WEAK_PW, invite=token))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('id="register-error"', html)
        self.assertIn(f'name="invite" value="{token}"', html)
        self.assertIn('value="invitee"', html)
        self.assertTrue(InviteToken.objects.get().is_active)
        resp = self.client.post(reverse('register'), _reg_data(p1=GOOD_PW, invite=token))
        self.assertRedirects(resp, reverse('channel_list'))
        self.assertEqual(InviteToken.objects.get().status, 'Used')

    def test_duplicate_username_keeps_invite_for_retry(self):
        _, _, token = self.create_invite()
        resp = self.client.post(reverse('register'), _reg_data('member', invite=token))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'name="invite" value="{token}"')
        self.assertTrue(InviteToken.objects.get().is_active)

    def test_race_lost_claim_rolls_back_user(self):
        _, _, token = self.create_invite()
        with mock.patch('chat.invites.consume_invite', return_value=False):
            resp = self.client.post(reverse('register'), _reg_data(invite=token))
        self.assertContains(resp, 'data-invite-error')
        self.assertFalse(User.objects.filter(username='invitee').exists())

    def test_conditional_claim_is_single_use(self):
        from .invites import consume_invite
        self.create_invite()
        inv = InviteToken.objects.get()
        u1 = User.objects.create_user('c1', '', GOOD_PW)
        u2 = User.objects.create_user('c2', '', GOOD_PW)
        self.assertTrue(consume_invite(inv.pk, u1))
        self.assertFalse(consume_invite(inv.pk, u2))
        inv.refresh_from_db()
        self.assertEqual(inv.used_by, u1)

    def test_invite_still_works_when_registration_open(self):
        enable_registration(self)
        _, _, token = self.create_invite()
        resp = self.client.post(reverse('register'), _reg_data(invite=token))
        self.assertRedirects(resp, reverse('channel_list'))
        self.assertEqual(InviteToken.objects.get().status, 'Used')

    def test_invite_token_not_exposed_to_other_users(self):
        _, _, token = self.create_invite()
        self.client.force_login(self.member)
        for name in ('channel_list', 'profile_settings'):
            html = self.client.get(reverse(name)).content.decode()
            self.assertNotIn(token, html)
            self.assertNotIn(InviteToken.objects.get().token_hash, html)


class QrCodeTests(TestCase):
    URL = 'https://flack.example.ts.net/invite/' + 'Ab3_-xYz9' * 4 + 'abc/'

    def test_error_correction_h_and_png(self):
        from PIL import Image
        from qrcode.constants import ERROR_CORRECT_H
        from . import invite_qr
        self.assertEqual(invite_qr.make_qr(self.URL).error_correction, ERROR_CORRECT_H)
        png = invite_qr.branded_qr_png(self.URL)
        img = Image.open(io.BytesIO(png)).convert('RGB')
        self.assertEqual(Image.open(io.BytesIO(png)).format, 'PNG')
        self.assertLessEqual(invite_qr.CENTER_FRACTION, 0.20)
        # Center badge present: the middle pixel is colored (the Flack icon), not black/white.
        cx, cy = img.width // 2, img.height // 2
        colors = {img.getpixel((cx + dx, cy + dy)) for dx in range(-6, 7) for dy in range(-6, 7)}
        self.assertTrue(any(len(set(c)) > 1 for c in colors), 'center badge should be colored')

    def test_branded_qr_decodes_to_exact_url(self):
        from . import invite_qr
        png = invite_qr.branded_qr_png(self.URL)
        decoded = _decode_qr(png)
        if decoded is None:
            self.skipTest('no QR decoder available')
        self.assertEqual(decoded, self.URL)

    def test_data_uri(self):
        from . import invite_qr
        uri = invite_qr.branded_qr_data_uri(self.URL)
        self.assertTrue(uri.startswith('data:image/png;base64,'))


def _decode_qr(png_bytes):
    """Decode a QR PNG with zxing-cpp, OpenCV, or zbarimg; None if none installed."""
    try:
        import zxingcpp
        from PIL import Image
        results = zxingcpp.read_barcodes(Image.open(io.BytesIO(png_bytes)))
        return results[0].text if results else ''
    except ImportError:
        pass
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(png_bytes, np.uint8), cv2.IMREAD_COLOR)
        return cv2.QRCodeDetector().detectAndDecode(img)[0]
    except ImportError:
        pass
    if shutil.which('zbarimg'):
        import tempfile
        import os
        fd, path = tempfile.mkstemp(suffix='.png')
        with os.fdopen(fd, 'wb') as fh:
            fh.write(png_bytes)
        try:
            out = subprocess.run(['zbarimg', '-q', '--raw', path], capture_output=True, text=True)
            return out.stdout.strip()
        finally:
            os.remove(path)
    return None
