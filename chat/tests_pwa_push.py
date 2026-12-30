"""PWA + Web Push tests (v0.4.1).

Covers the public manifest / service worker / offline page, the app icons,
the generate_vapid_keys command, the authenticated CSRF-protected push
subscription API, push dispatch from notify_new_message() (recipients,
mute, do-not-disturb, sender exclusion, channel access, 404/410 pruning,
non-blocking delivery), graceful degradation without VAPID keys, and the
Profile page's Push Notifications section.
"""
import base64
import ipaddress
import io
import json
import os
import re
import socket
import threading
from unittest import mock

from asgiref.sync import async_to_sync
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from . import webpush
from .management.commands.generate_vapid_keys import generate_vapid_keypair
from .middleware import AGE_GATE_COOKIE
from .models import Channel, ChannelMute, Message, PushSubscription, UserStatus
from .notifications import anotify_new_message, notify_new_message

PW = 'test-pass-1'  # pragma: allowlist secret
PUBLIC_KEY, PRIVATE_KEY = generate_vapid_keypair()
VAPID = dict(
    FLACK_VAPID_PUBLIC_KEY=PUBLIC_KEY,
    FLACK_VAPID_PRIVATE_KEY=PRIVATE_KEY,
    FLACK_VAPID_SUBJECT='mailto:admin@example.com',
    FLACK_PUSH_SYNC=True,
)
NO_VAPID = dict(FLACK_VAPID_PUBLIC_KEY='', FLACK_VAPID_PRIVATE_KEY='', FLACK_PUSH_SYNC=True)
ICON_DIR = os.path.join(settings.BASE_DIR, 'chat', 'static', 'chat', 'images', 'icons')


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def browser_keys():
    """A realistic (p256dh, auth) pair like a browser PushSubscription has."""
    key = ec.generate_private_key(ec.SECP256R1())
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(raw), _b64url(os.urandom(16))


def sub_payload(endpoint='https://fcm.googleapis.com/fcm/send/abc123'):
    p256dh, auth = browser_keys()
    return {'endpoint': endpoint, 'keys': {'p256dh': p256dh, 'auth': auth}}


def make_sub(user, endpoint):
    p256dh, auth = browser_keys()
    return PushSubscription.objects.create(user=user, endpoint=endpoint, p256dh=p256dh, auth=auth)


def _client(user=None, csrf=False):
    c = Client(enforce_csrf_checks=csrf)
    if user is not None:
        c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


_dns_patcher = None


def setUpModule():
    """Resolve hostnames to a public address without real DNS; IP literals
    keep their own address."""
    global _dns_patcher
    real = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if isinstance(host, (bytes, bytearray)):
            host = host.decode()
        if host is None or host == 'localhost':
            host = '127.0.0.1'
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port or 443))]
        return real(host, port, *args, **kwargs)

    _dns_patcher = mock.patch('socket.getaddrinfo', side_effect=fake_getaddrinfo)
    _dns_patcher.start()


def tearDownModule():
    if _dns_patcher is not None:
        _dns_patcher.stop()


class GoneResponse:
    def __init__(self, status):
        self.status_code = status
        self.text = ''
        self.content = b''
        self.headers = {}


def web_push_exception(status):
    from pywebpush import WebPushException
    return WebPushException('push failed', response=GoneResponse(status))


# --- PWA files --------------------------------------------------------------

class ManifestTests(TestCase):
    def test_manifest_is_public_valid_json(self):
        resp = Client().get('/manifest.webmanifest')  # no login, no age-gate cookie
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp['Content-Type'].startswith('application/manifest+json'))
        data = json.loads(resp.content)
        self.assertEqual(data['name'], 'Flack')
        self.assertEqual(data['short_name'], 'Flack')
        self.assertEqual(data['start_url'], '/')
        self.assertEqual(data['scope'], '/')
        self.assertEqual(data['display'], 'standalone')
        self.assertTrue(data['theme_color'].startswith('#'))
        icons = {(i['sizes'], i['purpose']): i for i in data['icons']}
        self.assertIn(('192x192', 'any'), icons)
        self.assertIn(('512x512', 'any'), icons)
        self.assertIn(('512x512', 'maskable'), icons)
        for icon in data['icons']:
            self.assertEqual(icon['type'], 'image/png')
            self.assertTrue(icon['src'].startswith('/static/chat/images/icons/'))

    def test_manifest_icons_resolve_to_files(self):
        data = json.loads(Client().get('/manifest.webmanifest').content)
        for icon in data['icons']:
            name = icon['src'].rsplit('/', 1)[-1]
            self.assertTrue(os.path.exists(os.path.join(ICON_DIR, name)), name)

    @mock.patch('chat.geofence.is_request_allowed', return_value=False)
    def test_pwa_files_bypass_geofence_and_age_gate(self, _allowed):
        for path in ('/manifest.webmanifest', '/sw.js', '/offline/'):
            self.assertEqual(Client().get(path).status_code, 200, path)
        # Sanity: a normal page is still blocked for the same request.
        self.assertEqual(_client(User.objects.create_user('geo', password=PW)).get('/').status_code, 403)


class IconTests(TestCase):
    EXPECTED = {
        'icon-192.png': 192,
        'icon-512.png': 512,
        'icon-maskable-512.png': 512,
        'apple-touch-icon.png': 180,
    }

    def test_icons_are_pngs_of_exact_size(self):
        for name, size in self.EXPECTED.items():
            path = os.path.join(ICON_DIR, name)
            with Image.open(path) as im:
                self.assertEqual(im.format, 'PNG', name)
                self.assertEqual(im.size, (size, size), name)

    def test_maskable_icon_has_full_bleed_background(self):
        with Image.open(os.path.join(ICON_DIR, 'icon-maskable-512.png')) as im:
            im = im.convert('RGB')
            corners = [im.getpixel(p) for p in ((0, 0), (511, 0), (0, 511), (511, 511))]
        self.assertEqual(len(set(corners)), 1)  # artwork inset inside the safe zone


class ServiceWorkerTests(TestCase):
    def setUp(self):
        self.resp = Client().get('/sw.js')
        self.src = self.resp.content.decode()

    def test_headers(self):
        self.assertEqual(self.resp.status_code, 200)
        self.assertEqual(self.resp['Content-Type'], 'application/javascript; charset=utf-8')
        self.assertEqual(self.resp['Service-Worker-Allowed'], '/')
        self.assertEqual(self.resp['Cache-Control'], 'no-cache')

    def test_placeholders_filled(self):
        self.assertNotIn('__FLACK_', self.src)
        self.assertIn("'%s'" % settings.APP_VERSION, self.src)
        self.assertIn('/static/chat/images/icons/icon-192.png', self.src)

    def test_handles_push_and_notificationclick(self):
        self.assertIn("addEventListener('push'", self.src)
        self.assertIn('showNotification(', self.src)
        self.assertIn("addEventListener('notificationclick'", self.src)
        self.assertIn('clients.openWindow(', self.src)
        self.assertIn('.focus()', self.src)

    def test_never_caches_private_paths(self):
        never = re.search(r'const NEVER_CACHE = \[(.*?)\];', self.src, re.S).group(1)
        for prefix in ('/media/', '/api/', '/chat/', '/admin/', '/profile/', '/search/', '/bookmarks/'):
            self.assertIn("'%s'" % prefix, never)
        # Only the public precache list is ever written to the cache.
        precache = re.search(r'const PRECACHE_URLS = \[(.*?)\];', self.src).group(1)
        self.assertNotRegex(precache, r'/(media|api|chat)/')
        self.assertEqual(self.src.count('cache.put('), 1)
        self.assertIn('filter(isCacheable)', self.src)

    def test_offline_page_public_and_style_version_matches(self):
        resp = Client().get('/offline/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "You're offline")
        style = re.search(r'/static/chat/style\.css\?v=\d+', self.src).group(0)
        self.assertContains(resp, style)
        base = open(os.path.join(settings.BASE_DIR, 'chat', 'templates', 'chat', 'base.html')).read()
        self.assertIn(style.replace('/static/', "{% static '").replace('style.css?', "style.css' %}?"), base)


class BaseTemplateTests(TestCase):
    def test_head_tags(self):
        user = User.objects.create_user('head', password=PW)
        html = _client(user).get('/').content.decode()
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', html)
        self.assertIn('<meta name="theme-color"', html)
        self.assertIn('rel="apple-touch-icon" href="/static/chat/images/icons/apple-touch-icon.png"', html)
        self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', html)
        self.assertIn('<meta name="mobile-web-app-capable" content="yes">', html)
        self.assertIn('<meta name="apple-mobile-web-app-title" content="Flack">', html)
        self.assertIn('chat/push.js', html)

    def test_csp_allows_same_origin_worker_and_manifest(self):
        csp = Client().get('/manifest.webmanifest')['Content-Security-Policy']
        self.assertIn("worker-src 'self'", csp)
        self.assertIn("manifest-src 'self'", csp)


# --- VAPID keys ---------------------------------------------------------------

class GenerateVapidKeysTests(TestCase):
    def test_command_prints_valid_keypair(self):
        out = io.StringIO()
        call_command('generate_vapid_keys', '--subject', 'mailto:ops@example.com', stdout=out)
        text = out.getvalue()
        pub = re.search(r'^FLACK_VAPID_PUBLIC_KEY=(\S+)$', text, re.M).group(1)
        priv = re.search(r'^FLACK_VAPID_PRIVATE_KEY=(\S+)$', text, re.M).group(1)
        self.assertIn('FLACK_VAPID_SUBJECT=mailto:ops@example.com', text)
        raw_pub = base64.urlsafe_b64decode(pub + '=' * (-len(pub) % 4))
        self.assertEqual(len(raw_pub), 65)
        self.assertEqual(raw_pub[0], 4)
        # The private key loads in py_vapid and matches the public key.
        from py_vapid import Vapid
        v = Vapid.from_string(priv)
        derived = v.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.assertEqual(derived, raw_pub)

    def test_fresh_keys_each_run(self):
        self.assertNotEqual(generate_vapid_keypair(), generate_vapid_keypair())

    def test_bad_subject_rejected(self):
        with self.assertRaises(SystemExit):
            call_command('generate_vapid_keys', '--subject', 'admin', stdout=io.StringIO(),
                         stderr=io.StringIO())


# --- Subscription API -------------------------------------------------------

@override_settings(**VAPID)
class SubscriptionApiTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice', password=PW)
        self.bob = User.objects.create_user('bob', password=PW)

    def post(self, client, name, body):
        return client.post(reverse(name), json.dumps(body), content_type='application/json')

    def test_auth_required(self):
        anon = _client()
        self.assertEqual(anon.get(reverse('push_config')).status_code, 401)
        self.assertEqual(self.post(anon, 'push_subscribe', sub_payload()).status_code, 401)
        self.assertEqual(self.post(anon, 'push_unsubscribe', {'endpoint': 'https://x.example.com/'}).status_code, 401)
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_config_exposes_public_key_only(self):
        data = _client(self.alice).get(reverse('push_config')).json()
        self.assertTrue(data['configured'])
        self.assertEqual(data['public_key'], PUBLIC_KEY)
        self.assertEqual(data['subscriptions'], 0)
        self.assertNotIn(PRIVATE_KEY, json.dumps(data))

    def test_csrf_enforced(self):
        c = _client(self.alice, csrf=True)
        resp = self.post(c, 'push_subscribe', sub_payload())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(PushSubscription.objects.count(), 0)
        # With the token from the profile page, the same request succeeds.
        html = c.get(reverse('profile_settings')).content.decode()
        token = re.search(r'data-csrf="([^"]+)"', html).group(1)
        resp = c.post(reverse('push_subscribe'), json.dumps(sub_payload()),
                      content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(resp.status_code, 201)

    def test_subscribe_creates(self):
        body = sub_payload()
        resp = self.post(_client(self.alice), 'push_subscribe', body)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()['subscriptions'], 1)
        sub = PushSubscription.objects.get()
        self.assertEqual(sub.user, self.alice)
        self.assertEqual(sub.endpoint, body['endpoint'])
        self.assertEqual(sub.p256dh, body['keys']['p256dh'])
        self.assertEqual(sub.endpoint_hash, PushSubscription.hash_endpoint(body['endpoint']))

    def test_long_endpoint_supported(self):
        endpoint = 'https://updates.push.services.mozilla.com/wpush/v2/' + 'A' * 600
        resp = self.post(_client(self.alice), 'push_subscribe', sub_payload(endpoint))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(PushSubscription.objects.get().endpoint, endpoint)

    def test_rejects_bad_endpoints(self):
        bad = [
            'http://fcm.googleapis.com/fcm/send/x',
            'ftp://fcm.googleapis.com/x',
            'javascript:alert(1)',
            'https://127.0.0.1/push',
            'https://10.0.0.5/push',
            'https://[::1]/push',
            'https://localhost/push',
            'https://printer.local/push',
            'https://intranet/push',
            'https://user:pw@fcm.googleapis.com/x',  # pragma: allowlist secret
            'https://fcm.googleapis.com/' + 'x' * 2100,
            '',
            None,
        ]
        for endpoint in bad:
            body = sub_payload()
            body['endpoint'] = endpoint
            resp = self.post(_client(self.alice), 'push_subscribe', body)
            self.assertEqual(resp.status_code, 400, endpoint)
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_rejects_bad_keys(self):
        good = sub_payload()
        for keys in ({'p256dh': 'abc', 'auth': good['keys']['auth']},
                     {'p256dh': good['keys']['p256dh'], 'auth': 'short'},
                     {'p256dh': '!!!not-base64!!!', 'auth': good['keys']['auth']},
                     {}):
            resp = self.post(_client(self.alice), 'push_subscribe',
                             {'endpoint': good['endpoint'], 'keys': keys})
            self.assertEqual(resp.status_code, 400, keys)
        resp = _client(self.alice).post(reverse('push_subscribe'), 'not json',
                                        content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_subscribe_get_not_allowed(self):
        self.assertEqual(_client(self.alice).get(reverse('push_subscribe')).status_code, 405)

    def test_upsert_same_endpoint(self):
        c = _client(self.alice)
        body = sub_payload()
        self.assertEqual(self.post(c, 'push_subscribe', body).status_code, 201)
        body2 = sub_payload(body['endpoint'])  # rotated keys, same endpoint
        resp = self.post(c, 'push_subscribe', body2)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()['created'])
        sub = PushSubscription.objects.get()
        self.assertEqual(sub.p256dh, body2['keys']['p256dh'])

    def test_endpoint_reassociated_to_new_user(self):
        body = sub_payload()
        self.post(_client(self.alice), 'push_subscribe', body)
        self.post(_client(self.bob), 'push_subscribe', body)  # same browser, bob signed in
        sub = PushSubscription.objects.get()
        self.assertEqual(sub.user, self.bob)

    def test_unsubscribe_only_own(self):
        mine = make_sub(self.alice, 'https://fcm.googleapis.com/fcm/send/alice')
        theirs = make_sub(self.bob, 'https://fcm.googleapis.com/fcm/send/bob')
        c = _client(self.alice)
        resp = self.post(c, 'push_unsubscribe', {'endpoint': theirs.endpoint})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['removed'], 0)
        self.assertTrue(PushSubscription.objects.filter(id=theirs.id).exists())
        resp = self.post(c, 'push_unsubscribe', {'endpoint': mine.endpoint})
        self.assertEqual(resp.json()['removed'], 1)
        self.assertFalse(PushSubscription.objects.filter(id=mine.id).exists())

    def test_per_user_device_cap(self):
        from .pwa import MAX_SUBSCRIPTIONS_PER_USER
        c = _client(self.alice)
        for i in range(MAX_SUBSCRIPTIONS_PER_USER + 2):
            self.post(c, 'push_subscribe', sub_payload('https://fcm.googleapis.com/fcm/send/d%d' % i))
        self.assertEqual(PushSubscription.objects.filter(user=self.alice).count(),
                         MAX_SUBSCRIPTIONS_PER_USER)

    def test_cascade_on_user_delete(self):
        make_sub(self.alice, 'https://fcm.googleapis.com/fcm/send/gone')
        self.alice.delete()
        self.assertEqual(PushSubscription.objects.count(), 0)

    @override_settings(**NO_VAPID)
    def test_subscribe_without_vapid(self):
        resp = self.post(_client(self.alice), 'push_subscribe', sub_payload())
        self.assertEqual(resp.status_code, 503)
        data = _client(self.alice).get(reverse('push_config')).json()
        self.assertFalse(data['configured'])
        self.assertEqual(data['public_key'], '')


# --- Push dispatch from notify_new_message() --------------------------------

@override_settings(**VAPID)
class PushDispatchTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice', password=PW)
        self.bob = User.objects.create_user('bob', password=PW)
        self.carol = User.objects.create_user('carol', password=PW)
        self.dave = User.objects.create_user('dave', password=PW)
        self.general = Channel.objects.create(name='general')
        self.group = Group.objects.create(name='team')
        self.alice.groups.add(self.group)
        self.bob.groups.add(self.group)
        self.team = Channel.objects.create(name='team-room', group=self.group)
        self.dm = Channel.objects.create(name='dm', is_private=True)
        self.dm.members.add(self.alice, self.bob)
        self.subs = {
            u.username: make_sub(u, 'https://fcm.googleapis.com/fcm/send/%s' % u.username)
            for u in (self.alice, self.bob, self.carol, self.dave)
        }

    def msg(self, channel, text, sender=None):
        return Message.objects.create(channel=channel, user=sender or self.bob, content=text)

    def sent(self, mocked):
        """{username: payload} for each webpush() call."""
        by_endpoint = {s.endpoint: name for name, s in self.subs.items()}
        out = {}
        for call in mocked.call_args_list:
            kwargs = call.kwargs
            name = by_endpoint[kwargs['subscription_info']['endpoint']]
            out[name] = json.loads(kwargs['data'])
        return out

    @mock.patch('pywebpush.webpush')
    def test_channel_message_push(self, wp):
        m = self.msg(self.general, 'hello team')
        notify_new_message(m)
        sent = self.sent(wp)
        self.assertEqual(set(sent), {'alice', 'carol', 'dave'})  # never the sender
        p = sent['alice']
        self.assertEqual(p['title'], 'bob in #general')
        self.assertEqual(p['body'], 'hello team')
        self.assertEqual(p['url'], '/chat/%d/' % self.general.id)
        self.assertEqual(p['tag'], 'flack-channel-%d' % self.general.id)
        self.assertEqual(p['icon'], '/static/chat/images/icons/icon-192.png')
        kwargs = wp.call_args.kwargs
        self.assertEqual(kwargs['vapid_private_key'], PRIVATE_KEY)
        self.assertEqual(kwargs['vapid_claims'], {'sub': 'mailto:admin@example.com'})
        self.assertIn('timeout', kwargs)

    @mock.patch('pywebpush.webpush')
    def test_dm_push(self, wp):
        notify_new_message(self.msg(self.dm, 'psst'))
        sent = self.sent(wp)
        self.assertEqual(set(sent), {'alice'})
        self.assertEqual(sent['alice']['title'], 'New message from bob')
        self.assertEqual(sent['alice']['kind'], 'dm')

    @mock.patch('pywebpush.webpush')
    def test_mention_single_push(self, wp):
        notify_new_message(self.msg(self.general, 'hey @carol look'))
        self.assertEqual(wp.call_count, 3)  # one per recipient, no duplicate for carol
        sent = self.sent(wp)
        self.assertEqual(sent['carol']['title'], 'bob mentioned you in #general')
        self.assertEqual(sent['carol']['kind'], 'mention')
        self.assertEqual(sent['alice']['kind'], 'message')

    @mock.patch('pywebpush.webpush')
    def test_group_channel_access_enforced(self, wp):
        notify_new_message(self.msg(self.team, 'team only @carol'))
        self.assertEqual(set(self.sent(wp)), {'alice'})  # carol/dave aren't in the group

    @mock.patch('pywebpush.webpush')
    def test_private_dm_never_leaks(self, wp):
        notify_new_message(self.msg(self.dm, 'secret @dave', sender=self.alice))
        self.assertEqual(set(self.sent(wp)), {'bob'})

    @mock.patch('pywebpush.webpush')
    def test_mute_and_dnd_respected(self, wp):
        ChannelMute.objects.create(user=self.alice, channel=self.general)
        UserStatus.objects.update_or_create(user=self.carol, defaults={'do_not_disturb': True})
        notify_new_message(self.msg(self.general, 'quiet please @alice @carol'))
        self.assertEqual(set(self.sent(wp)), {'dave'})

    @mock.patch('pywebpush.webpush')
    def test_all_devices_of_a_user(self, wp):
        second = make_sub(self.alice, 'https://updates.push.services.mozilla.com/wpush/v2/alice2')
        notify_new_message(self.msg(self.dm, 'ping'))
        endpoints = {c.kwargs['subscription_info']['endpoint'] for c in wp.call_args_list}
        self.assertEqual(endpoints, {self.subs['alice'].endpoint, second.endpoint})

    @mock.patch('pywebpush.webpush')
    def test_attachment_body_and_long_text(self, wp):
        m = Message.objects.create(channel=self.dm, user=self.bob, content='')
        notify_new_message(m, attachment_name='plan.pdf')
        self.assertEqual(self.sent(wp)['alice']['body'], 'Sent a file: plan.pdf')
        wp.reset_mock()
        notify_new_message(self.msg(self.dm, 'x' * 500))
        body = self.sent(wp)['alice']['body']
        self.assertLessEqual(len(body), webpush.BODY_LENGTH)
        self.assertTrue(body.endswith('\u2026'))

    @mock.patch('pywebpush.webpush')
    def test_success_updates_last_used(self, wp):
        notify_new_message(self.msg(self.dm, 'hi'))
        self.subs['alice'].refresh_from_db()
        self.assertIsNotNone(self.subs['alice'].last_used_at)

    def test_prunes_404_and_410(self):
        statuses = {'alice': 410, 'carol': 404, 'dave': 500}

        def fake(subscription_info, **kwargs):
            name = subscription_info['endpoint'].rsplit('/', 1)[-1]
            raise web_push_exception(statuses[name])

        with mock.patch('pywebpush.webpush', side_effect=fake):
            notify_new_message(self.msg(self.general, 'hello'))
        remaining = set(PushSubscription.objects.values_list('user__username', flat=True))
        self.assertEqual(remaining, {'bob', 'dave'})  # 500 is kept; sender untouched

    def test_push_failure_never_breaks_in_app_notifications(self):
        with mock.patch('pywebpush.webpush', side_effect=RuntimeError('boom')), \
                self.assertLogs('chat.webpush', 'ERROR'):
            sent = notify_new_message(self.msg(self.general, 'still delivered'))
        self.assertEqual(set(sent), {self.alice.id, self.carol.id, self.dave.id})
        self.assertEqual(PushSubscription.objects.count(), 4)

    @override_settings(**NO_VAPID)
    @mock.patch('pywebpush.webpush')
    def test_no_vapid_is_noop(self, wp):
        sent = notify_new_message(self.msg(self.general, 'hello'))
        self.assertEqual(len(sent), 3)  # in-app notifications unaffected
        wp.assert_not_called()
        self.assertEqual(webpush.dispatch_message_push(self.msg(self.dm, 'x'), [(self.alice, 'dm')]), 0)

    @mock.patch('pywebpush.webpush')
    def test_async_path_pushes(self, wp):
        m = self.msg(self.dm, 'over websocket')
        async_to_sync(anotify_new_message)(m)
        self.assertEqual(set(self.sent(wp)), {'alice'})

    @mock.patch('pywebpush.webpush')
    def test_http_send_message_pushes(self, wp):
        resp = _client(self.bob).post(reverse('send_message'), {'channel': self.dm.id, 'content': 'via http'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.sent(wp)['alice']['body'], 'via http')

    @override_settings(FLACK_PUSH_SYNC=False)
    def test_dispatch_is_non_blocking(self):
        release = threading.Event()
        started = threading.Event()

        def slow(*args, **kwargs):
            started.set()
            release.wait(5)

        submitted = []

        class FakeExecutor:
            def submit(self, fn, *args):
                submitted.append((fn, args))
                t = threading.Thread(target=slow, daemon=True)
                t.start()

        with mock.patch.object(webpush, '_get_executor', return_value=FakeExecutor()):
            queued = webpush.dispatch_message_push(self.msg(self.dm, 'x'), [(self.alice, 'dm')])
        # Returned immediately while the (fake) push is still in flight.
        self.assertEqual(queued, 1)
        self.assertTrue(started.wait(2))
        self.assertFalse(release.is_set())
        release.set()
        self.assertIs(submitted[0][0], webpush._send_in_worker)

    def test_executor_is_bounded(self):
        with override_settings(FLACK_PUSH_MAX_WORKERS=3):
            old = webpush._executor
            webpush._executor = None
            try:
                ex = webpush._get_executor()
                self.assertEqual(ex._max_workers, 3)
                ex.shutdown(wait=False)
            finally:
                webpush._executor = old

    def test_real_webpush_encrypts_and_signs(self):
        """End-to-end through the real pywebpush library (HTTP mocked)."""
        ok = mock.Mock(status_code=201, text='', headers={})
        with mock.patch('pywebpush.requests.post', return_value=ok) as post:
            notify_new_message(self.msg(self.dm, 'encrypted'))
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertEqual(args[0] if args else kwargs['url'], self.subs['alice'].endpoint)
        headers = kwargs['headers']
        self.assertTrue(headers['Authorization'].startswith('vapid t='))
        self.assertIn('k=' + PUBLIC_KEY, headers['Authorization'])
        self.assertEqual(headers['Content-Encoding'], 'aes128gcm')
        self.assertNotIn(b'encrypted', kwargs['data'])

    def test_real_webpush_410_prunes(self):
        gone = mock.Mock(status_code=410, text='gone', headers={})
        with mock.patch('pywebpush.requests.post', return_value=gone):
            notify_new_message(self.msg(self.dm, 'bye'))
        self.assertFalse(PushSubscription.objects.filter(id=self.subs['alice'].id).exists())


# --- Profile UI ---------------------------------------------------------------

class ProfilePushSectionTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice', password=PW)

    @override_settings(**VAPID)
    def test_section_when_configured(self):
        make_sub(self.alice, 'https://fcm.googleapis.com/fcm/send/one')
        resp = _client(self.alice).get(reverse('profile_settings'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('id="push-settings"', html)
        self.assertIn('Push Notifications', html)
        self.assertIn('data-configured="1"', html)
        self.assertIn('id="push-toggle"', html)
        self.assertIn('Enable Push Notifications on this device', html)
        self.assertRegex(html, r'id="push-device-count">1<')
        self.assertIn('Add to Home Screen', html)
        self.assertIn('data-subscribe-url="/api/push/subscribe/"', html)
        self.assertNotIn(PRIVATE_KEY, html)
        section = html[html.index('id="push-settings"'):html.index('<!-- Change Password modal -->')]
        self.assertNotIn('onclick', section)
        self.assertNotIn('style=', section)

    @override_settings(**NO_VAPID)
    def test_section_when_not_configured(self):
        html = _client(self.alice).get(reverse('profile_settings')).content.decode()
        self.assertIn('data-configured="0"', html)
        self.assertIn('not been configured by the server admin', html)
        self.assertNotIn('id="push-toggle"', html)

    def test_push_js_served_and_registers_sw(self):
        path = os.path.join(settings.BASE_DIR, 'chat', 'static', 'chat', 'push.js')
        src = open(path).read()
        self.assertIn("navigator.serviceWorker.register('/sw.js', { scope: '/' })", src)
        self.assertIn('X-CSRFToken', src)
        self.assertIn('userVisibleOnly: true', src)
        self.assertNotIn('eval(', src)


class VersionTests(TestCase):
    def test_version_is_0_5_0(self):
        with open(os.path.join(settings.BASE_DIR, 'VERSION')) as fh:
            self.assertEqual(fh.read().strip(), '0.8.0')
        with override_settings(APP_VERSION='0.4.0'):
            self.assertEqual(Client().get('/health/').json()['version'], '0.4.0')
