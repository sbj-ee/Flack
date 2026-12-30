"""Tests for the 0.8.0 server-side hardening."""
import json
import socket
from unittest import mock

from asgiref.sync import async_to_sync
from django.contrib.auth.models import Group, User
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from . import outbound, pwa, utils, webhooks, webpush
from .api_middleware import BearerCSRFExemptMiddleware
from .consumers import ChatConsumer, GlobalPresenceConsumer
from .middleware import AGE_GATE_COOKIE
from .models import (
    APIToken, Channel, ChannelMute, ChannelReadState, GeofenceRule,
    InviteToken, LinkPreview, Message, OutgoingWebhook, PushSubscription,
)
from .tests_pwa_push import VAPID, sub_payload

PUBLIC = '93.184.216.34'
PW = 'Correct-Horse-Battery-481!'  # pragma: allowlist secret


def addr(ip, port=443):
    family = socket.AF_INET6 if ':' in ip else socket.AF_INET
    return (family, socket.SOCK_STREAM, 6, '', (ip, port))


class FakeResponse:
    def __init__(self, status=200, body=b'', location=None):
        self.status = status
        self.body = body
        self.location = location

    def getheader(self, name):
        return self.location if name == 'Location' else None

    def read(self, n=-1):
        body, self.body = self.body, b''
        return body


class FakeConnections:
    """Replace pinned HTTP(S) connections and record each request."""

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def factory(self):
        outer = self

        class Conn:
            def __init__(self, host, pinned_ip, port, timeout):
                self.call = {'host': host, 'ip': pinned_ip, 'port': port}

            def request(self, method, path, body=None, headers=None):
                self.call.update(method=method, path=path)
                outer.calls.append(self.call)

            def getresponse(self):
                return outer.responses.pop(0) if outer.responses else FakeResponse()

            def close(self):
                pass

        return Conn


class DNSTestCase(TestCase):
    def setUp(self):
        self.dns = {}
        real = socket.getaddrinfo

        def fake(host, port, *args, **kwargs):
            if isinstance(host, (bytes, bytearray)):
                host = host.decode()
            if host in self.dns:
                value = self.dns[host]
                if value is None:
                    raise socket.gaierror('not found')
                if callable(value):
                    value = value()
                if isinstance(value, str):
                    value = [value]
                return [addr(ip, port or 0) for ip in value]
            if host and (host[0].isdigit() or ':' in host):
                return real(host, port, *args, **kwargs)
            return [addr(PUBLIC, port or 0)]

        patcher = mock.patch('socket.getaddrinfo', side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connections(self, responses=None):
        fake = FakeConnections(responses)
        cls = fake.factory()
        for name in ('_PinnedHTTPConnection', '_PinnedHTTPSConnection'):
            patcher = mock.patch('chat.outbound.' + name, cls)
            patcher.start()
            self.addCleanup(patcher.stop)
        return fake


class PushEndpointValidationTests(DNSTestCase):
    def test_known_push_services_accepted(self):
        for host in (
            'fcm.googleapis.com',
            'updates.push.services.mozilla.com',
            'web.push.apple.com',
            'wns2-by3p.notify.windows.com',
        ):
            with self.subTest(host=host):
                self.assertIsNone(pwa.validate_endpoint('https://' + host + '/send/abc'))

    def test_unknown_and_lookalike_hosts_rejected(self):
        for host in (
            'push.example.com',
            'fcm.googleapis.com.example.com',
            'notfcm.googleapis.com',
            'evilnotify.windows.com',
        ):
            with self.subTest(host=host):
                self.assertIsNotNone(pwa.validate_endpoint('https://' + host + '/send/abc'))

    def test_non_public_or_unresolved_dns_rejected(self):
        for value in ('10.0.0.5', '127.0.0.1', '169.254.169.254', '::1',
                      [PUBLIC, '10.0.0.5'], None):
            with self.subTest(value=value):
                self.dns['fcm.googleapis.com'] = value
                self.assertIsNotNone(pwa.validate_endpoint('https://fcm.googleapis.com/fcm/send/x'))

    def test_nonstandard_port_rejected(self):
        self.assertIsNotNone(pwa.validate_endpoint('https://fcm.googleapis.com:8443/fcm/send/x'))
        self.assertIsNotNone(pwa.validate_endpoint('https://fcm.googleapis.com:bad/fcm/send/x'))

    @override_settings(**VAPID)
    def test_subscribe_and_send_check_dns(self):
        user = User.objects.create_user('pusher', password=PW)
        c = Client()
        c.force_login(user)
        c.cookies[AGE_GATE_COOKIE] = '1'
        self.dns['fcm.googleapis.com'] = '10.0.0.5'
        resp = c.post(reverse('push_subscribe'), json.dumps(sub_payload()), content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(PushSubscription.objects.exists())

        sub = PushSubscription.objects.create(
            user=user, endpoint='https://fcm.googleapis.com/fcm/send/old',
            p256dh='x', auth='y')
        with mock.patch('pywebpush.webpush') as send:
            self.assertFalse(webpush.send_push(sub.id, sub.subscription_info(), '{}'))
            send.assert_not_called()
        self.dns['fcm.googleapis.com'] = PUBLIC
        with mock.patch('pywebpush.webpush') as send:
            self.assertTrue(webpush.send_push(sub.id, sub.subscription_info(), '{}'))
            send.assert_called_once()


class OutboundRequestTests(DNSTestCase):
    def test_private_targets_blocked(self):
        conns = self.connections()
        for ip in ('10.0.0.5', '127.0.0.1', '169.254.169.254', '::1'):
            self.dns['hooks.example.com'] = ip
            with self.subTest(ip=ip):
                self.assertFalse(webhooks._deliver_webhook('https://hooks.example.com/h', b'{}', {}))
                self.assertIsNone(utils.fetch_opengraph_data('http://hooks.example.com/page'))
        self.assertEqual(conns.calls, [])

    def test_nonstandard_ports_blocked(self):
        conns = self.connections()
        for url in ('http://hooks.example.com:8080/h', 'https://hooks.example.com:22/h',
                    'http://hooks.example.com:0/h'):
            with self.subTest(url=url):
                self.assertFalse(webhooks._deliver_webhook(url, b'{}', {}))
                self.assertIsNone(utils.fetch_opengraph_data(url))
        self.assertEqual(conns.calls, [])

    def test_standard_ports_allowed(self):
        conns = self.connections()
        self.assertTrue(webhooks._deliver_webhook('http://hooks.example.com/h', b'{}', {}))
        self.assertTrue(webhooks._deliver_webhook('https://hooks.example.com:443/h', b'{}', {}))
        self.assertEqual([c['port'] for c in conns.calls], [80, 443])

    def test_webhook_redirect_not_followed(self):
        conns = self.connections([FakeResponse(302, location='https://other.example.com/')])
        self.assertFalse(webhooks._deliver_webhook('https://hooks.example.com/h', b'{}', {}))
        self.assertEqual(len(conns.calls), 1)

    def test_preview_redirect_to_private_host_blocked(self):
        self.dns['internal.example.com'] = '10.0.0.5'
        conns = self.connections([FakeResponse(302, location='http://internal.example.com/')])
        self.assertIsNone(utils.fetch_opengraph_data('https://example.com/'))
        self.assertEqual(len(conns.calls), 1)

    def test_preview_redirect_to_public_host_followed(self):
        conns = self.connections([
            FakeResponse(301, location='/next'),
            FakeResponse(200, b'<html><title>Next</title><meta property="og:image" content="/img.png"></html>'),
        ])
        data = utils.fetch_opengraph_data('https://example.com/')
        self.assertEqual(data['title'], 'Next')
        self.assertEqual(data['image_url'], 'https://example.com/img.png')
        self.assertEqual([c['path'] for c in conns.calls], ['/', '/next'])

    @override_settings(FLACK_WEBHOOK_ALLOW_PRIVATE=True)
    def test_private_webhook_opt_in(self):
        conns = self.connections()
        self.dns['internal.example.com'] = '10.0.0.5'
        self.dns['metadata.example.com'] = '169.254.169.254'
        self.assertTrue(webhooks._deliver_webhook('http://internal.example.com:8080/h', b'{}', {}))
        self.assertFalse(webhooks._deliver_webhook('http://metadata.example.com/h', b'{}', {}))
        self.assertFalse(webhooks._deliver_webhook('http://public.example.com:8080/h', b'{}', {}))
        self.assertIsNone(utils.fetch_opengraph_data('http://internal.example.com/'))
        self.assertEqual(len(conns.calls), 1)

    def test_connection_uses_validated_ip_when_dns_changes(self):
        answers = iter([PUBLIC, '127.0.0.1', '127.0.0.1'])
        self.dns['example.com'] = lambda: next(answers)
        sock = mock.MagicMock()
        context = mock.MagicMock()
        context.wrap_socket.side_effect = RuntimeError('stop after connect')
        with mock.patch('socket.create_connection', return_value=sock) as create, \
                mock.patch('chat.outbound.ssl.create_default_context', return_value=context):
            self.assertIsNone(utils.fetch_opengraph_data('https://example.com/'))
        create.assert_called_once()
        self.assertEqual(create.call_args.args[0], (PUBLIC, 443))
        context.wrap_socket.assert_called_once_with(sock, server_hostname='example.com')

    def test_http_connection_pinned(self):
        sock = mock.MagicMock()
        with mock.patch('socket.create_connection', return_value=sock) as create:
            conn = outbound._PinnedHTTPConnection('example.com', PUBLIC, 80, 5)
            conn.connect()
        create.assert_called_once_with((PUBLIC, 80), 5)

    def test_preview_image_scheme_validation(self):
        self.assertEqual(utils.safe_http_url('https://example.com/a.png'), 'https://example.com/a.png')
        self.assertEqual(utils.safe_http_url('http://example.com/a.png'), 'http://example.com/a.png')
        self.assertIsNone(utils.safe_http_url('ftp://example.com/a.png'))
        self.assertIsNone(utils.safe_http_url('data:text/plain,hello'))
        self.assertIsNone(utils.safe_http_url(''))
        self.connections([FakeResponse(
            200, b'<html><title>T</title><meta property="og:image" content="ftp://example.com/a.png"></html>')])
        self.assertIsNone(utils.fetch_opengraph_data('https://example.com/')['image_url'])


def client_for(user, csrf=False):
    c = Client(enforce_csrf_checks=csrf)
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


class BearerCSRFScopeTests(TestCase):
    def exempt(self, path, bearer=True):
        req = RequestFactory().post(path)
        if bearer:
            req.META['HTTP_AUTHORIZATION'] = 'Bearer test'
        mw = BearerCSRFExemptMiddleware(lambda r: HttpResponse())
        mw(req)
        return getattr(req, '_dont_enforce_csrf_checks', False)

    def test_only_api_v1_is_exempt(self):
        self.assertTrue(self.exempt('/api/v1/channels/'))
        self.assertFalse(self.exempt('/api/v1/channels/', bearer=False))
        self.assertFalse(self.exempt('/api/push/subscribe/'))
        self.assertFalse(self.exempt('/api/v10/channels/'))
        self.assertFalse(self.exempt('/send_message/'))

    def test_push_endpoint_still_requires_csrf_with_bearer(self):
        user = User.objects.create_user('csrfuser', password=PW)
        c = client_for(user, csrf=True)
        resp = c.post(reverse('push_unsubscribe'), json.dumps({'endpoint': 'https://fcm.googleapis.com/x'}),
                      content_type='application/json', HTTP_AUTHORIZATION='Bearer test')
        self.assertEqual(resp.status_code, 403)


class StateChangingMethodTests(TestCase):
    def setUp(self):
        self.a = User.objects.create_user('alice', password=PW)
        self.b = User.objects.create_user('bob', password=PW)
        self.c = client_for(self.a)

    def test_start_dm_get_does_not_create(self):
        resp = self.c.get(reverse('start_dm', args=[self.b.id]))
        self.assertRedirects(resp, reverse('channel_list'), fetch_redirect_response=False)
        self.assertFalse(Channel.objects.filter(is_private=True).exists())

    def test_start_dm_post_creates_and_get_opens_existing(self):
        resp = self.c.post(reverse('start_dm', args=[self.b.id]))
        dm = Channel.objects.get(is_private=True)
        self.assertRedirects(resp, reverse('chat_room', args=[dm.id]), fetch_redirect_response=False)
        resp = self.c.get(reverse('start_dm', args=[self.b.id]))
        self.assertRedirects(resp, reverse('chat_room', args=[dm.id]), fetch_redirect_response=False)
        self.assertEqual(Channel.objects.filter(is_private=True).count(), 1)

    def test_start_dm_requires_csrf(self):
        c = client_for(self.a, csrf=True)
        self.assertEqual(c.post(reverse('start_dm', args=[self.b.id])).status_code, 403)
        self.assertFalse(Channel.objects.filter(is_private=True).exists())

    def test_channel_list_renders_post_forms_for_dms(self):
        resp = self.c.get(reverse('channel_list'))
        self.assertContains(resp, '<form method="post" action="' + reverse('start_dm', args=[self.b.id]))
        self.assertNotContains(resp, '<a href="' + reverse('start_dm', args=[self.b.id]))

    def test_mute_get_rejected(self):
        ch = Channel.objects.create(name='general')
        url = reverse('toggle_mute', args=[ch.id])
        self.assertEqual(self.c.get(url).status_code, 405)
        self.assertFalse(ChannelMute.objects.exists())
        self.assertEqual(self.c.post(url).status_code, 200)
        self.assertTrue(ChannelMute.objects.filter(user=self.a, channel=ch).exists())


class ChannelAndConsumerValidationTests(DNSTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('alice', password=PW)
        self.other = User.objects.create_user('bob', password=PW)
        self.channel = Channel.objects.create(name='general')
        self.c = client_for(self.user)

    def consumer(self):
        con = ChatConsumer()
        con.scope = {'user': self.user}
        con.user = self.user
        con.channel_id = self.channel.id
        con.room_group_name = 'chat_%d' % self.channel.id
        con.channel_layer = mock.MagicMock()
        con.channel_layer.group_send = mock.AsyncMock()
        con.send = mock.AsyncMock()
        return con

    def test_denied_channel_does_not_update_read_state(self):
        dm = Channel.objects.create(name='private', is_private=True)
        dm.members.add(self.other)
        resp = self.c.get(reverse('chat_room', args=[dm.id]))
        self.assertRedirects(resp, reverse('channel_list'), fetch_redirect_response=False)
        self.assertFalse(ChannelReadState.objects.filter(user=self.user, channel=dm).exists())
        self.assertEqual(self.c.get(reverse('chat_room', args=[self.channel.id])).status_code, 200)
        self.assertTrue(ChannelReadState.objects.filter(user=self.user, channel=self.channel).exists())

    def test_malformed_websocket_messages_ignored(self):
        con = self.consumer()
        payloads = [
            'not json', '[]', '"text"', 'null', '42',
            json.dumps({'command': 'new_message'}),
            json.dumps({'command': 'new_message', 'message': 5}),
            json.dumps({'command': 'edit_message', 'message_id': 1}),
            json.dumps({'command': 'edit_message', 'message': 'x', 'message_id': [1]}),
            json.dumps({'command': 'delete_message'}),
            json.dumps({'command': 'add_reaction', 'message_id': True, 'emoji': 'ok'}),
            json.dumps({'command': 'remove_reaction', 'message_id': 1, 'emoji': []}),
            json.dumps({'command': 'pin_message', 'message_id': 'abc'}),
            json.dumps({'command': 'toggle_bookmark'}),
        ]
        for payload in payloads:
            async_to_sync(con.receive)(payload)
        self.assertFalse(Message.objects.exists())
        con.channel_layer.group_send.assert_not_called()

        presence = GlobalPresenceConsumer()
        for payload in ('[]', 'null', '3'):
            async_to_sync(presence.receive)(payload)

    def test_valid_websocket_and_http_replies_use_top_level_parent(self):
        top = Message.objects.create(channel=self.channel, user=self.user, content='top')
        reply = Message.objects.create(channel=self.channel, user=self.user, content='reply', parent=top)
        resp = self.c.post(reverse('send_message'), {
            'channel': self.channel.id, 'content': 'http nested', 'parent_id': reply.id})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Message.objects.get(content='http nested').parent_id, top.id)

        con = self.consumer()
        with mock.patch('chat.consumers.ChatConsumer.broadcast_channel_activity', new=mock.AsyncMock()):
            async_to_sync(con.receive)(json.dumps({
                'command': 'new_message', 'message': 'ws nested', 'parent_id': str(reply.id)}))
        self.assertEqual(Message.objects.get(content='ws nested').parent_id, top.id)


class AdminActionHardeningTests(DNSTestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('rootadmin', 'admin@example.com', PW)
        self.user = User.objects.create_user('regular', password=PW)
        self.c = client_for(self.admin)

    def act(self, action, user=None, **data):
        payload = {'action': action, 'user_id': (user or self.user).id}
        payload.update(data)
        return self.c.post(reverse('admin_action'), payload)

    def details(self, user, **overrides):
        data = {
            'username': user.username, 'email': '',
            'is_active': 'true',
            'is_staff': 'true' if user.is_staff else 'false',
            'is_superuser': 'true' if user.is_superuser else 'false',
        }
        data.update(overrides)
        return self.act('update_user_details', user=user, **data)

    def test_create_and_update_reject_invalid_usernames(self):
        for bad in ('', '   ', 'has space', 'bad/name', 'x' * 151):
            with self.subTest(bad=bad[:20]):
                self.act('create_user', new_username=bad, new_password=PW)
                self.details(self.user, username=bad)
                self.user.refresh_from_db()
                self.assertEqual(self.user.username, 'regular')
                self.assertEqual(User.objects.count(), 2)
        self.act('create_user', new_username='Zoë.user', new_password=PW)
        self.assertTrue(User.objects.filter(username='Zoë.user').exists())

    def test_admin_cannot_delete_deactivate_or_demote_self(self):
        self.act('delete_user', user=self.admin)
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())
        self.details(self.admin, is_active='false')
        self.details(self.admin, is_superuser='false')
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(self.admin.is_superuser)
        self.details(self.user, is_active='false')
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_errors_do_not_expose_exception_text(self):
        with mock.patch.object(User, 'delete', side_effect=RuntimeError('internal detail 123')):
            with self.assertLogs('chat.views', level='ERROR'):
                resp = self.act('delete_user')
        shown = [str(m) for m in resp.wsgi_request._messages]
        self.assertIn('Could not complete that action.', shown)
        self.assertFalse(any('internal detail 123' in m for m in shown))

    def test_password_reset_revokes_only_that_users_tokens(self):
        mine = APIToken.objects.create(user=self.user, token_hash='a' * 64, token_prefix='flk_a')
        other = APIToken.objects.create(user=self.admin, token_hash='b' * 64, token_prefix='flk_b')
        self.act('reset_password', new_password='')
        mine.refresh_from_db()
        self.assertIsNone(mine.revoked_at)
        self.act('reset_password', new_password='Another-Long-Password-927!')  # pragma: allowlist secret
        mine.refresh_from_db()
        other.refresh_from_db()
        self.assertIsNotNone(mine.revoked_at)
        self.assertIsNone(other.revoked_at)

    def test_admin_actions_write_audit_events(self):
        group = Group.objects.create(name='team')
        channel = Channel.objects.create(name='general')
        with self.assertLogs('flack.events', level='INFO') as logs:
            self.act('create_user', new_username='newbie', new_password=PW)
            newbie = User.objects.get(username='newbie')
            self.act('reset_password', user=newbie, new_password='Another-Long-Password-927!')  # pragma: allowlist secret
            for action in ('add', 'remove', 'ban', 'unban'):
                self.act(action, user=newbie, group_id=group.id)
            self.act('delete_user', user=newbie)
            self.c.post(reverse('admin_channel_action'), {'action': 'jail', 'channel_id': channel.id})
            self.c.post(reverse('admin_invite_create'), {'label': 'test'})
            invite = InviteToken.objects.get()
            self.c.post(reverse('admin_invite_revoke', args=[invite.id]))
            self.c.post(reverse('admin_webhook_create'), {
                'name': 'hook', 'url': 'https://hooks.example.com/x', 'enabled': 'on'})
            hook = OutgoingWebhook.objects.get()
            self.c.post(reverse('admin_webhook_toggle', args=[hook.id]))
            self.c.post(reverse('admin_webhook_delete', args=[hook.id]))
        text = chr(10).join(logs.output)
        for action in (
            'admin_create_user', 'admin_reset_password', 'admin_group_add',
            'admin_group_remove', 'admin_group_ban', 'admin_group_unban',
            'admin_delete_user', 'admin_channel_jail', 'admin_invite_create',
            'admin_invite_revoke', 'admin_webhook_create', 'admin_webhook_toggle',
            'admin_webhook_delete',
        ):
            with self.subTest(action=action):
                self.assertIn('action=' + action + ' ', text + ' ')
        self.assertNotIn('Another-Long-Password-927!', text)

    def test_geofence_validation(self):
        base = {'action': 'add_rule', 'name': 'area', 'latitude': '40.5',
                'longitude': '-90.5', 'radius_miles': '10'}
        bad = [
            {'latitude': 'nan'}, {'longitude': 'inf'}, {'radius_miles': 'inf'},
            {'radius_miles': 'nan'}, {'latitude': '91'}, {'latitude': '-91'},
            {'longitude': '181'}, {'longitude': '-181'},
            {'radius_miles': '-1'}, {'radius_miles': '0.0'},
        ]
        for change in bad:
            with self.subTest(change=change):
                self.c.post(reverse('admin_geofence_action'), dict(base, **change))
                self.assertFalse(GeofenceRule.objects.exists())
        self.c.post(reverse('admin_geofence_action'), base)
        self.assertEqual(GeofenceRule.objects.count(), 1)
