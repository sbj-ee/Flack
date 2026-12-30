"""Outgoing webhooks (v0.6.0): matching, payload, HMAC signing, Admin UI,
and error isolation."""
import hashlib
import ipaddress
import socket
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from asgi import application

from . import webhooks
from .middleware import AGE_GATE_COOKIE
from .models import Channel, Message, OutgoingWebhook
from .notifications import anotify_new_message, notify_new_message
from .test_utils import PresenceTestCase, aclose

SECRET = 'webhook-test-secret'  # pragma: allowlist secret
HOOK_URL = 'https://hooks.example.com/flack'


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


def _client(user=None):
    c = Client()
    if user is not None:
        c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


class SyncDeliveryMixin:
    """Run webhook deliveries inline and capture them instead of using threads."""

    def setUp(self):
        super().setUp()
        self.sent = []

        def record(url, raw_body, headers, timeout=5):
            self.sent.append({'url': url, 'body': raw_body, 'headers': headers})
            return True

        p1 = mock.patch.object(webhooks, '_start_delivery_thread', side_effect=webhooks._deliver_many)
        p2 = mock.patch.object(webhooks, '_deliver_webhook', side_effect=record)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def payloads(self):
        return [json.loads(s['body'].decode('utf-8')) for s in self.sent]


class WebhookTestBase(SyncDeliveryMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.bot = User.objects.create_user('bot', password='pw')
        self.general = Channel.objects.create(name='general')
        self.dm = Channel.objects.create(name='alice-bot', is_private=True)
        self.dm.members.add(self.alice, self.bot)
        self.dm_alice_bob = Channel.objects.create(name='alice-bob', is_private=True)
        self.dm_alice_bob.members.add(self.alice, self.bob)

    def hook(self, **kw):
        defaults = dict(name='hook', url=HOOK_URL, secret='', target_usernames='bot')
        defaults.update(kw)
        return OutgoingWebhook.objects.create(**defaults)

    def msg(self, channel, content, sender=None):
        m = Message.objects.create(channel=channel, user=sender or self.alice, content=content)
        notify_new_message(m)
        return m


class MentionMatchTests(WebhookTestBase):
    def test_mention_with_target_matches(self):
        self.hook()
        self.msg(self.general, 'hello @bot please look')
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.payloads()[0]['event'], 'mention')

    def test_mention_target_is_case_insensitive(self):
        self.hook(target_usernames='BOT')
        self.msg(self.general, 'hi @Bot')
        self.assertEqual(len(self.sent), 1)

    def test_target_list_accepts_at_signs_and_spaces(self):
        hook = self.hook(target_usernames='@bob, @Bot')
        self.assertEqual(hook.parsed_target_usernames(), {'bob', 'bot'})
        self.msg(self.general, 'hi @bot')
        self.assertEqual(len(self.sent), 1)

    def test_mention_of_other_user_does_not_match_target(self):
        self.hook()
        self.msg(self.general, 'hi @bob')
        self.assertEqual(self.sent, [])

    def test_mention_of_unknown_user_does_not_match_blank_target(self):
        self.hook(target_usernames='')
        self.msg(self.general, 'hi @nobody_here')
        self.assertEqual(self.sent, [])

    def test_blank_target_matches_any_mentioned_user(self):
        self.hook(target_usernames='')
        self.msg(self.general, 'hi @bob')
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.payloads()[0]['mentioned_usernames'], ['bob'])

    def test_plain_message_without_mention_does_not_fire(self):
        self.hook(target_usernames='')
        self.msg(self.general, 'hello everyone')
        self.assertEqual(self.sent, [])

    def test_on_mention_false_skips_mentions(self):
        self.hook(on_mention=False)
        self.msg(self.general, 'hi @bot')
        self.assertEqual(self.sent, [])

    def test_thread_reply_mention_fires(self):
        self.hook()
        parent = Message.objects.create(channel=self.general, user=self.bob, content='root')
        reply = Message.objects.create(channel=self.general, user=self.alice, content='@bot reply', parent=parent)
        notify_new_message(reply)
        self.assertEqual(len(self.sent), 1)


class DMMatchTests(WebhookTestBase):
    def test_dm_to_target_matches(self):
        self.hook()
        self.msg(self.dm, 'hey there', sender=self.alice)
        self.assertEqual(len(self.sent), 1)
        p = self.payloads()[0]
        self.assertEqual(p['event'], 'dm')
        self.assertTrue(p['channel']['is_dm'])

    def test_dm_target_case_insensitive(self):
        self.hook(target_usernames='BoT')
        self.msg(self.dm, 'hey', sender=self.alice)
        self.assertEqual(len(self.sent), 1)

    def test_dm_between_other_users_does_not_match_target(self):
        self.hook()
        self.msg(self.dm_alice_bob, 'hey bob', sender=self.alice)
        self.assertEqual(self.sent, [])

    def test_blank_target_matches_any_dm(self):
        self.hook(target_usernames='')
        self.msg(self.dm_alice_bob, 'hey bob', sender=self.alice)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.payloads()[0]['event'], 'dm')

    def test_on_dm_false_skips_dm(self):
        self.hook(on_dm=False)
        self.msg(self.dm, 'hey', sender=self.alice)
        self.assertEqual(self.sent, [])

    def test_on_dm_false_but_mention_in_dm_fires_as_mention(self):
        self.hook(on_dm=False)
        self.msg(self.dm, 'hey @bot', sender=self.alice)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.payloads()[0]['event'], 'mention')

    def test_dm_event_wins_when_dm_also_mentions(self):
        self.hook()
        self.msg(self.dm, 'hey @bot', sender=self.alice)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.payloads()[0]['event'], 'dm')
        self.assertEqual(self.payloads()[0]['mentioned_usernames'], ['bot'])

    def test_dm_does_not_match_mention_only_when_on_dm_disabled_and_no_mention(self):
        self.hook(on_dm=False, on_mention=False)
        self.msg(self.dm, 'hey @bot', sender=self.alice)
        self.assertEqual(self.sent, [])


class SelfLoopTests(WebhookTestBase):
    def test_self_mention_by_target_is_skipped(self):
        self.hook()
        self.msg(self.general, '@bot test', sender=self.bot)
        self.assertEqual(self.sent, [])

    def test_self_mention_with_blank_target_is_skipped(self):
        self.hook(target_usernames='')
        self.msg(self.general, '@alice note to self', sender=self.alice)
        self.assertEqual(self.sent, [])

    def test_target_sending_in_dm_is_skipped(self):
        self.hook()
        self.msg(self.dm, 'reply from bot', sender=self.bot)
        self.assertEqual(self.sent, [])

    def test_target_sending_in_dm_blank_targets_still_fires_for_other_participant(self):
        # Blank targets = any user: the DM's other participant (alice) is not the
        # sender, so this is a DM to alice and fires.
        self.hook(target_usernames='')
        self.msg(self.dm, 'reply from bot', sender=self.bot)
        self.assertEqual(len(self.sent), 1)

    def test_sender_in_targets_does_not_block_other_target(self):
        self.hook(target_usernames='alice, bot')
        self.msg(self.dm, 'hello', sender=self.bot)
        # bot sends to alice, and alice is a target other than the sender.
        self.assertEqual(len(self.sent), 1)

    def test_self_mention_case_insensitive(self):
        self.hook()
        self.msg(self.general, '@BOT ping', sender=self.bot)
        self.assertEqual(self.sent, [])


class DisabledTests(WebhookTestBase):
    def test_disabled_webhook_skipped(self):
        self.hook(enabled=False)
        self.msg(self.general, 'hi @bot')
        self.msg(self.dm, 'hi', sender=self.alice)
        self.assertEqual(self.sent, [])

    def test_only_enabled_hooks_fire(self):
        self.hook(enabled=False, url='https://hooks.example.com/off')
        self.hook(url='https://hooks.example.com/on')
        self.msg(self.general, 'hi @bot')
        self.assertEqual([s['url'] for s in self.sent], ['https://hooks.example.com/on'])

    def test_multiple_matching_hooks_each_fire_once(self):
        self.hook(url='https://hooks.example.com/a')
        self.hook(url='https://hooks.example.com/b', target_usernames='')
        self.msg(self.general, 'hi @bot')
        self.assertEqual(sorted(s['url'] for s in self.sent),
                         ['https://hooks.example.com/a', 'https://hooks.example.com/b'])


class PayloadTests(WebhookTestBase):
    def test_payload_schema(self):
        self.hook()
        m = self.msg(self.general, 'hello @bot and @bob')
        self.assertEqual(len(self.sent), 1)
        p = self.payloads()[0]
        self.assertEqual(set(p), {'event', 'timestamp', 'sender', 'channel', 'message', 'mentioned_usernames'})
        self.assertEqual(p['event'], 'mention')
        self.assertEqual(p['sender'], 'alice')
        self.assertEqual(p['channel'], {'id': self.general.id, 'name': 'general', 'is_dm': False})
        self.assertEqual(set(p['message']), {'id', 'body', 'created_at'})
        self.assertEqual(p['message']['id'], m.id)
        self.assertEqual(p['message']['body'], 'hello @bot and @bob')
        self.assertEqual(p['mentioned_usernames'], ['bot', 'bob'])
        for ts in (p['timestamp'], p['message']['created_at']):
            self.assertTrue(ts.endswith('Z'), ts)
            self.assertRegex(ts, r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}')

    def test_headers_without_secret(self):
        self.hook(secret='')
        self.msg(self.general, 'hi @bot')
        h = self.sent[0]['headers']
        self.assertEqual(h['Content-Type'], 'application/json')
        self.assertTrue(h['User-Agent'].startswith('Flack-Webhook/'))
        self.assertNotIn('X-Hub-Signature-256', h)

    def test_signature_matches_exact_raw_body(self):
        self.hook(secret=SECRET)
        self.msg(self.general, 'hi @bot \u00e9\u2603')
        s = self.sent[0]
        expected = 'sha256=' + hmac.new(SECRET.encode(), s['body'], hashlib.sha256).hexdigest()
        self.assertEqual(s['headers']['X-Hub-Signature-256'], expected)

    def test_unicode_body_is_utf8(self):
        self.hook()
        self.msg(self.general, 'caf\u00e9 @bot')
        self.assertEqual(self.payloads()[0]['message']['body'], 'caf\u00e9 @bot')


class _CaptureHandler(BaseHTTPRequestHandler):
    received = []
    status = 200

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(length)
        type(self).received.append({'body': body, 'headers': dict(self.headers)})
        self.send_response(type(self).status)
        self.end_headers()

    def log_message(self, *args):
        pass


class RealDeliveryTests(PresenceTestCase):
    """End-to-end: real HTTP POST from the daemon thread to a local server."""

    def setUp(self):
        super().setUp()
        override = override_settings(FLACK_WEBHOOK_ALLOW_PRIVATE=True)
        override.enable()
        self.addCleanup(override.disable)
        _CaptureHandler.received = []
        _CaptureHandler.status = 200
        self.server = HTTPServer(('127.0.0.1', 0), _CaptureHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = 'http://127.0.0.1:%d/hook' % self.server.server_address[1]
        self.alice = User.objects.create_user('alice', password='pw')
        self.bot = User.objects.create_user('bot', password='pw')
        self.general = Channel.objects.create(name='general')

    def _wait(self):
        for t in threading.enumerate():
            if t.name == 'flack-outgoing-webhook':
                t.join(timeout=5)

    def test_real_post_is_signed_over_exact_body(self):
        OutgoingWebhook.objects.create(name='h', url=self.url, secret=SECRET, target_usernames='bot')
        m = Message.objects.create(channel=self.general, user=self.alice, content='yo @bot')
        notify_new_message(m)
        self._wait()
        self.assertEqual(len(_CaptureHandler.received), 1)
        rec = _CaptureHandler.received[0]
        headers = {k.lower(): v for k, v in rec['headers'].items()}
        self.assertEqual(headers['content-type'], 'application/json')
        self.assertTrue(headers['user-agent'].startswith('Flack-Webhook/'))
        expected = 'sha256=' + hmac.new(SECRET.encode(), rec['body'], hashlib.sha256).hexdigest()
        self.assertEqual(headers['x-hub-signature-256'], expected)
        self.assertEqual(json.loads(rec['body'])['message']['id'], m.id)

    def test_real_post_without_secret_has_no_signature(self):
        OutgoingWebhook.objects.create(name='h', url=self.url, secret='', target_usernames='bot')
        m = Message.objects.create(channel=self.general, user=self.alice, content='yo @bot')
        notify_new_message(m)
        self._wait()
        self.assertEqual(len(_CaptureHandler.received), 1)
        headers = {k.lower() for k in _CaptureHandler.received[0]['headers']}
        self.assertNotIn('x-hub-signature-256', headers)

    def test_http_500_response_is_logged_not_raised(self):
        _CaptureHandler.status = 500
        with self.assertLogs('chat.webhooks', level='WARNING') as logs:
            ok = webhooks._deliver_webhook(self.url, b'{}', {'Content-Type': 'application/json'})
        self.assertFalse(ok)
        self.assertIn('HTTP 500', '\n'.join(logs.output))


class DeliveryHelperTests(TestCase):
    def setUp(self):
        # Public DNS answer so no real network lookup happens.
        patcher = mock.patch('chat.outbound.socket.getaddrinfo', return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443)),
        ])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_network_error_logged_not_raised(self):
        err = ConnectionRefusedError('connection refused')
        with mock.patch('chat.outbound._PinnedHTTPSConnection.request', side_effect=err):
            with self.assertLogs('chat.webhooks', level='WARNING'):
                self.assertFalse(webhooks._deliver_webhook(HOOK_URL, b'{}', {}))

    def test_timeout_logged_not_raised(self):
        with mock.patch('chat.outbound._PinnedHTTPSConnection.request', side_effect=TimeoutError('timed out')):
            with self.assertLogs('chat.webhooks', level='WARNING'):
                self.assertFalse(webhooks._deliver_webhook(HOOK_URL, b'{}', {}))

    def test_unexpected_exception_logged_not_raised(self):
        with mock.patch('chat.outbound._PinnedHTTPSConnection.request', side_effect=ValueError('bad')):
            with self.assertLogs('chat.webhooks', level='WARNING'):
                self.assertFalse(webhooks._deliver_webhook('not a url', b'{}', {}))

    def test_default_timeout_is_5_seconds(self):
        resp = mock.MagicMock()
        resp.status = 200
        with mock.patch('chat.outbound._PinnedHTTPSConnection') as conn:
            conn.return_value.getresponse.return_value = resp
            self.assertTrue(webhooks._deliver_webhook(HOOK_URL, b'{}', {}))
        self.assertEqual(conn.call_args.args[3], 5)

    def test_delivery_runs_in_daemon_thread(self):
        seen = {}

        def fake(url, raw_body, headers, timeout=5):
            seen['daemon'] = threading.current_thread().daemon
            seen['main'] = threading.current_thread() is threading.main_thread()
            return True

        with mock.patch.object(webhooks, '_deliver_webhook', side_effect=fake):
            t = webhooks._start_delivery_thread([(HOOK_URL, b'{}', {})])
            t.join(timeout=5)
        self.assertTrue(seen['daemon'])
        self.assertFalse(seen['main'])


class ErrorIsolationTests(WebhookTestBase):
    def test_dispatch_failure_does_not_break_notify(self):
        self.hook()
        with mock.patch.object(webhooks, 'plan_deliveries', side_effect=RuntimeError('boom')):
            m = Message.objects.create(channel=self.general, user=self.alice, content='hi @bot')
            notify_new_message(m)  # must not raise
        self.assertTrue(Message.objects.filter(id=m.id).exists())

    def test_http_send_message_succeeds_when_delivery_fails(self):
        self.hook(url='http://127.0.0.1:9/unreachable')
        with mock.patch.object(webhooks, '_deliver_webhook', side_effect=OSError('down')):
            resp = _client(self.alice).post(reverse('send_message'), {
                'channel': self.general.id, 'content': 'hi @bot',
            })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        self.assertTrue(Message.objects.filter(channel=self.general, content='hi @bot').exists())

    def test_http_send_message_fires_webhook_once(self):
        self.hook()
        resp = _client(self.alice).post(reverse('send_message'), {
            'channel': self.general.id, 'content': 'hi @bot',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self.sent), 1)


class WebSocketPathTests(SyncDeliveryMixin, PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.alice = User.objects.create_user('alice', password='pw')
        self.bot = User.objects.create_user('bot', password='pw')
        self.general = Channel.objects.create(name='general')
        OutgoingWebhook.objects.create(name='h', url=HOOK_URL, target_usernames='bot')

    async def test_websocket_message_fires_webhook_once(self):
        from channels.db import database_sync_to_async
        comm = WebsocketCommunicator(application, 'ws/chat/%d/' % self.general.id)
        comm.scope['user'] = self.alice
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await comm.send_json_to({'command': 'new_message', 'message': 'hello @bot'})
        await comm.receive_nothing(timeout=0.5)
        await comm.disconnect()
        count = await database_sync_to_async(lambda: len(self.sent))()
        self.assertEqual(count, 1)

    async def test_websocket_message_survives_webhook_failure(self):
        from channels.db import database_sync_to_async
        comm = WebsocketCommunicator(application, 'ws/chat/%d/' % self.general.id)
        comm.scope['user'] = self.alice
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        with mock.patch.object(webhooks, 'plan_deliveries', side_effect=RuntimeError('boom')):
            await comm.send_json_to({'command': 'new_message', 'message': 'hello @bot'})
            await comm.receive_nothing(timeout=0.5)
        saved = await database_sync_to_async(
            lambda: Message.objects.filter(content='hello @bot').exists())()
        await comm.disconnect()
        self.assertTrue(saved)


class AsyncNotifyTests(WebhookTestBase):
    async def test_async_notify_fires_once(self):
        from channels.db import database_sync_to_async
        await database_sync_to_async(self.hook)()
        m = await database_sync_to_async(Message.objects.create)(
            channel=self.general, user=self.alice, content='hi @bot')
        await anotify_new_message(m)
        count = await database_sync_to_async(lambda: len(self.sent))()
        self.assertEqual(count, 1)


class AdminUITests(TestCase):
    def setUp(self):
        # Resolve hostnames to a public address without real DNS; IP literals
        # keep their own address.
        real = socket.getaddrinfo

        def fake_getaddrinfo(host, port, *args, **kwargs):
            try:
                ipaddress.ip_address(host)
            except ValueError:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port or 443))]
            return real(host, port, *args, **kwargs)

        patcher = mock.patch('chat.outbound.socket.getaddrinfo', side_effect=fake_getaddrinfo)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw')
        self.member = User.objects.create_user('alice', password='pw')

    def create(self, client=None, **kw):
        data = {
            'name': 'Notifier',
            'url': HOOK_URL,
            'secret': SECRET,
            'target_usernames': 'bot',
            'enabled': 'on',
            'on_mention': 'on',
            'on_dm': 'on',
        }
        data.update(kw)
        data = {k: v for k, v in data.items() if v is not None}
        return (client or _client(self.admin)).post(reverse('admin_webhook_create'), data)

    def test_admin_dashboard_shows_section(self):
        resp = _client(self.admin).get(reverse('custom_admin'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Outgoing Webhooks')
        self.assertContains(resp, 'type="password"')
        self.assertContains(resp, 'autocomplete="new-password"')

    def test_create_webhook(self):
        resp = self.create()
        self.assertEqual(resp.status_code, 302)
        hook = OutgoingWebhook.objects.get()
        self.assertEqual(hook.name, 'Notifier')
        self.assertEqual(hook.url, HOOK_URL)
        self.assertEqual(hook.secret, SECRET)
        self.assertEqual(hook.target_usernames, 'bot')
        self.assertTrue(hook.enabled and hook.on_mention and hook.on_dm)

    def test_unchecked_boxes_are_false(self):
        self.create(enabled=None, on_dm=None)
        hook = OutgoingWebhook.objects.get()
        self.assertFalse(hook.enabled)
        self.assertTrue(hook.on_mention)
        self.assertFalse(hook.on_dm)

    def test_http_url_allowed(self):
        self.create(url='http://hooks.example.com/x')
        self.assertEqual(OutgoingWebhook.objects.count(), 1)

    def test_invalid_urls_rejected(self):
        for bad in ('javascript:alert(1)', 'file:///etc/passwd', 'ftp://example.com/x',
                    'not a url', 'https://', ''):
            self.create(url=bad)
        self.assertEqual(OutgoingWebhook.objects.count(), 0)

    def test_blank_name_rejected(self):
        self.create(name='   ')
        self.assertEqual(OutgoingWebhook.objects.count(), 0)

    def test_saved_secret_never_rendered(self):
        self.create()
        html = _client(self.admin).get(reverse('custom_admin')).content.decode()
        self.assertNotIn(SECRET, html)
        self.assertIn('Signed', html)
        self.assertIn('Notifier', html)

    def test_unsigned_badge(self):
        self.create(secret='')
        html = _client(self.admin).get(reverse('custom_admin')).content.decode()
        self.assertIn('None', html)

    def test_toggle_and_delete(self):
        self.create()
        hook = OutgoingWebhook.objects.get()
        c = _client(self.admin)
        c.post(reverse('admin_webhook_toggle', args=[hook.id]))
        hook.refresh_from_db()
        self.assertFalse(hook.enabled)
        c.post(reverse('admin_webhook_toggle', args=[hook.id]))
        hook.refresh_from_db()
        self.assertTrue(hook.enabled)
        c.post(reverse('admin_webhook_delete', args=[hook.id]))
        self.assertEqual(OutgoingWebhook.objects.count(), 0)

    def test_non_superuser_rejected(self):
        self.create()
        hook = OutgoingWebhook.objects.get()
        c = _client(self.member)
        for resp in (
            c.post(reverse('admin_webhook_create'), {'name': 'x', 'url': HOOK_URL}),
            c.post(reverse('admin_webhook_toggle', args=[hook.id])),
            c.post(reverse('admin_webhook_delete', args=[hook.id])),
        ):
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp['Location'], reverse('channel_list'))
        self.assertEqual(OutgoingWebhook.objects.count(), 1)
        hook.refresh_from_db()
        self.assertTrue(hook.enabled)
        self.assertNotContains(_client(self.member).get(reverse('custom_admin')), 'Outgoing Webhooks', status_code=302)

    def test_anonymous_redirected_to_login(self):
        c = _client()
        for url in (
            reverse('admin_webhook_create'),
            reverse('admin_webhook_toggle', args=[1]),
            reverse('admin_webhook_delete', args=[1]),
        ):
            resp = c.post(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse('login'), resp['Location'])

    def test_get_not_allowed_for_mutations(self):
        self.create()
        hook = OutgoingWebhook.objects.get()
        c = _client(self.admin)
        self.assertEqual(c.get(reverse('admin_webhook_create')).status_code, 405)
        self.assertEqual(c.get(reverse('admin_webhook_toggle', args=[hook.id])).status_code, 405)
        self.assertEqual(c.get(reverse('admin_webhook_delete', args=[hook.id])).status_code, 405)

    def test_csrf_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.admin)
        c.cookies[AGE_GATE_COOKIE] = '1'
        resp = c.post(reverse('admin_webhook_create'), {'name': 'x', 'url': HOOK_URL})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(OutgoingWebhook.objects.count(), 0)
        self.create()
        hook = OutgoingWebhook.objects.get()
        self.assertEqual(c.post(reverse('admin_webhook_toggle', args=[hook.id])).status_code, 403)
        self.assertEqual(c.post(reverse('admin_webhook_delete', args=[hook.id])).status_code, 403)
        self.assertEqual(OutgoingWebhook.objects.count(), 1)
