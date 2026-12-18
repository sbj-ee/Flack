"""Tests for API tokens, /api/v1, the OpenAPI spec, and /api/docs (v0.7.0)."""
import hashlib
import json
import re
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import get_resolver

from . import apitokens
from .models import APIToken, Channel, Message

TEST_LOGIN = 'correct horse battery'


def make_user(name, admin=False):
    return User.objects.create_user(name, name + '@example.com', TEST_LOGIN, is_superuser=admin)


class Base(TestCase):
    def setUp(self):
        self.alice = make_user('alice')
        self.bob = make_user('bob')
        self.carol = make_user('carol')
        self.admin = make_user('admin', admin=True)
        self.general = Channel.objects.create(name='general')
        self.full, _ = apitokens.create_token(self.alice, 'full', 'full')
        self.read, _ = apitokens.create_token(self.alice, 'ro', 'read')

    def bearer(self, raw):
        return {'HTTP_AUTHORIZATION': 'Bearer ' + raw}

    def get(self, path, raw=None, **kw):
        return self.client.get(path, **(self.bearer(raw or self.full)), **kw)

    def send(self, method, path, data=None, raw=None):
        fn = getattr(self.client, method)
        return fn(path, data=json.dumps(data or {}), content_type='application/json',
                  **self.bearer(raw or self.full))


class TokenModelTests(Base):
    def test_token_format_and_hash_only(self):
        raw, row = apitokens.create_token(self.alice, 'x')
        self.assertTrue(raw.startswith('flk_'))
        self.assertEqual(len(raw), 4 + 43)
        self.assertEqual(row.token_hash, hashlib.sha256(raw.encode()).hexdigest())
        self.assertEqual(row.token_prefix, raw[:10])
        stored = ' '.join(str(v) for v in APIToken.objects.filter(pk=row.pk).values()[0].values())
        self.assertNotIn(raw, stored)

    def test_invalid_scope_rejected(self):
        with self.assertRaises(ValueError):
            apitokens.create_token(self.alice, 'x', 'admin')

    def test_lookup_updates_last_used(self):
        row = APIToken.objects.get(token_prefix=self.full[:10])
        self.assertIsNone(row.last_used_at)
        self.assertEqual(self.get('/api/v1/me/').status_code, 200)
        row.refresh_from_db()
        self.assertIsNotNone(row.last_used_at)

    def test_cascade_on_user_delete(self):
        self.carol.delete()
        apitokens.create_token(self.bob, 'b')
        self.bob.delete()
        self.assertFalse(APIToken.objects.filter(name='b').exists())


class TokenAuthTests(Base):
    def test_me_with_bearer(self):
        data = self.get('/api/v1/me/').json()
        self.assertEqual(data['username'], 'alice')
        self.assertEqual(data['auth'], 'token')
        self.assertEqual(data['token_scope'], 'full')

    def test_no_credentials_401_json(self):
        r = self.client.get('/api/v1/me/')
        self.assertEqual(r.status_code, 401)
        self.assertIn('error', r.json())
        self.assertIn('Bearer', r['WWW-Authenticate'])

    def test_invalid_and_malformed_401(self):
        for header in ('Bearer flk_nope', 'Bearer', 'Bearer '):
            r = self.client.get('/api/v1/me/', HTTP_AUTHORIZATION=header)
            self.assertEqual(r.status_code, 401, header)

    def test_revoked_401(self):
        row = APIToken.objects.get(token_prefix=self.full[:10])
        apitokens.revoke_token(row.id, self.alice)
        self.assertEqual(self.get('/api/v1/me/').status_code, 401)

    def test_inactive_user_401(self):
        self.alice.is_active = False
        self.alice.save()
        self.assertEqual(self.get('/api/v1/me/').status_code, 401)

    def test_bearer_takes_precedence_over_session(self):
        self.client.force_login(self.bob)
        self.assertEqual(self.get('/api/v1/me/').json()['username'], 'alice')
        r = self.client.get('/api/v1/me/', HTTP_AUTHORIZATION='Bearer flk_bad')
        self.assertEqual(r.status_code, 401)

    def test_read_scope_get_ok_write_403(self):
        self.assertEqual(self.get('/api/v1/channels/', raw=self.read).status_code, 200)
        r = self.send('post', '/api/v1/channels/', {'name': 'x'}, raw=self.read)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['error']['code'], 'read_only_token')
        m = Message.objects.create(channel=self.general, user=self.alice, content='hi')
        self.assertEqual(self.send('patch', '/api/v1/messages/%d/' % m.id, {'content': 'yo'}, raw=self.read).status_code, 403)
        self.assertEqual(self.client.delete('/api/v1/messages/%d/' % m.id, **self.bearer(self.read)).status_code, 403)
        self.assertEqual(self.send('post', '/api/v1/dms/', {'username': 'bob'}, raw=self.read).status_code, 403)

    def test_method_not_allowed(self):
        r = self.client.delete('/api/v1/me/', **self.bearer(self.full))
        self.assertEqual(r.status_code, 405)


class SessionAndCsrfTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Client(enforce_csrf_checks=True)

    def test_session_get_ok(self):
        self.c.force_login(self.alice)
        r = self.c.get('/api/v1/me/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['auth'], 'session')

    def test_session_write_requires_csrf(self):
        self.c.force_login(self.alice)
        r = self.c.post('/api/v1/channels/', data=json.dumps({'name': 'x'}), content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.c.get('/api/docs')  # sets the csrftoken cookie
        token = self.c.cookies['csrftoken'].value
        r = self.c.post('/api/v1/channels/', data=json.dumps({'name': 'x'}),
                        content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 201)

    def test_bearer_write_needs_no_csrf(self):
        r = self.c.post('/api/v1/channels/', data=json.dumps({'name': 'y'}),
                        content_type='application/json', **self.bearer(self.full))
        self.assertEqual(r.status_code, 201)

    def test_invalid_bearer_still_rejected_without_csrf(self):
        r = self.c.post('/api/v1/channels/', data=json.dumps({'name': 'y'}),
                        content_type='application/json', HTTP_AUTHORIZATION='Bearer flk_bad')
        self.assertEqual(r.status_code, 401)


class TokenUiTests(Base):
    def test_requires_login(self):
        r = self.client.get('/tokens/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/age-gate/', r['Location'])

    def test_create_shows_token_once_and_stores_hash(self):
        self.client.force_login(self.bob)
        r = self.client.post('/tokens/', {'name': 'script', 'scope': 'read'})
        self.assertEqual(r.status_code, 200)
        m = re.search(r'id="new-token-value" value="(flk_[A-Za-z0-9_-]+)"', r.content.decode())
        self.assertIsNotNone(m)
        raw = m.group(1)
        row = APIToken.objects.get(user=self.bob)
        self.assertEqual(row.token_hash, apitokens.hash_token(raw))
        self.assertEqual(row.scope, 'read')
        page = self.client.get('/tokens/').content.decode()
        self.assertNotIn(raw, page)
        self.assertIn(raw[:10], page)
        self.assertIn('script', page)

    def test_invalid_scope_400(self):
        self.client.force_login(self.bob)
        r = self.client.post('/tokens/', {'scope': 'root'})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(APIToken.objects.filter(user=self.bob).exists())

    def test_csrf_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.bob)
        self.assertEqual(c.post('/tokens/', {'name': 'x'}).status_code, 403)
        row = APIToken.objects.filter(user=self.alice).first()
        c.force_login(self.alice)
        self.assertEqual(c.post('/tokens/%d/revoke/' % row.id).status_code, 403)

    def test_revoke_own_only(self):
        row = APIToken.objects.get(token_prefix=self.full[:10])
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post('/tokens/%d/revoke/' % row.id).status_code, 404)
        row.refresh_from_db()
        self.assertIsNone(row.revoked_at)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.post('/tokens/%d/revoke/' % row.id).status_code, 302)
        row.refresh_from_db()
        self.assertIsNotNone(row.revoked_at)
        self.assertEqual(self.get('/api/v1/me/').status_code, 401)

    def test_links_in_ui(self):
        self.client.force_login(self.alice)
        self.assertContains(self.client.get('/'), 'href="/tokens/"')
        self.assertContains(self.client.get('/profile/'), 'href="/tokens/"')
        self.assertContains(self.client.get('/tokens/'), '/api/docs')

    def test_admin_hides_hash(self):
        self.client.force_login(self.admin)
        self.admin.is_staff = True
        self.admin.save()
        r = self.client.get('/admin/chat/apitoken/')
        self.assertEqual(r.status_code, 200)
        row = APIToken.objects.get(token_prefix=self.full[:10])
        self.assertNotContains(r, row.token_hash)
        d = self.client.get('/admin/chat/apitoken/%d/change/' % row.id)
        self.assertNotContains(d, row.token_hash)


class ChannelTests(Base):
    def setUp(self):
        super().setUp()
        self.group = Group.objects.create(name='team')
        self.bob.groups.add(self.group)
        self.team = Channel.objects.create(name='team-room', group=self.group)
        self.dm = Channel.objects.create(name='DM: bob & carol', is_private=True)
        self.dm.members.add(self.bob, self.carol)

    def names(self, raw):
        return [c['name'] for c in self.get('/api/v1/channels/', raw=raw).json()['channels']]

    def test_list_respects_group_and_excludes_dms(self):
        self.assertEqual(self.names(self.full), ['general'])
        bob, _ = apitokens.create_token(self.bob, 'b')
        self.assertEqual(sorted(self.names(bob)), ['general', 'team-room'])
        adm, _ = apitokens.create_token(self.admin, 'a')
        self.assertEqual(sorted(self.names(adm)), ['general', 'team-room'])

    def test_inaccessible_channel_404(self):
        self.assertEqual(self.get('/api/v1/channels/%d/' % self.team.id).status_code, 404)
        self.assertEqual(self.get('/api/v1/channels/%d/messages/' % self.team.id).status_code, 404)
        self.assertEqual(self.get('/api/v1/channels/%d/' % self.dm.id).status_code, 404)
        self.assertEqual(self.get('/api/v1/dms/%d/' % self.dm.id).status_code, 404)
        self.assertEqual(self.get('/api/v1/channels/99999/').status_code, 404)

    def test_dm_routes_reject_non_dm(self):
        self.assertEqual(self.get('/api/v1/dms/%d/' % self.general.id).status_code, 404)

    def test_create_channel(self):
        r = self.send('post', '/api/v1/channels/', {'name': 'random', 'topic': 'stuff'})
        self.assertEqual(r.status_code, 201)
        ch = Channel.objects.get(name='random')
        self.assertEqual(ch.topic, 'stuff')
        self.assertTrue(ch.members.filter(pk=self.alice.pk).exists())
        self.assertEqual(self.send('post', '/api/v1/channels/', {'name': '  '}).status_code, 400)
        r = self.client.post('/api/v1/channels/', data='not json', content_type='application/json', **self.bearer(self.full))
        self.assertEqual(r.status_code, 400)

    def test_create_group_channel_rules(self):
        r = self.send('post', '/api/v1/channels/', {'name': 'g', 'group_id': self.group.id})
        self.assertEqual(r.status_code, 403)
        bob, _ = apitokens.create_token(self.bob, 'b')
        self.assertEqual(self.send('post', '/api/v1/channels/', {'name': 'g', 'group_id': self.group.id}, raw=bob).status_code, 201)
        self.assertEqual(self.send('post', '/api/v1/channels/', {'name': 'g2', 'group_id': 9999}).status_code, 400)

    def test_members(self):
        r = self.get('/api/v1/channels/%d/members/' % self.general.id)
        self.assertEqual(r.status_code, 200)
        self.assertIn('alice', [u['username'] for u in r.json()['members']])
        bob, _ = apitokens.create_token(self.bob, 'b')
        r = self.get('/api/v1/channels/%d/members/' % self.team.id, raw=bob)
        self.assertEqual([u['username'] for u in r.json()['members']], ['bob'])


class MessageTests(Base):
    def url(self, ch=None):
        return '/api/v1/channels/%d/messages/' % (ch or self.general).id

    def test_post_and_list(self):
        r = self.send('post', self.url(), {'content': 'hello'})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['content'], 'hello')
        data = self.get(self.url()).json()
        self.assertEqual([m['content'] for m in data['messages']], ['hello'])

    def test_validation(self):
        self.assertEqual(self.send('post', self.url(), {'content': ''}).status_code, 400)
        self.assertEqual(self.send('post', self.url(), {'content': 5}).status_code, 400)
        self.assertEqual(self.send('post', self.url(), {'content': 'x' * 4001}).status_code, 400)
        self.assertEqual(self.send('post', self.url(), {'content': 'x', 'parent_id': 424242}).status_code, 400)

    def test_pagination(self):
        ids = [Message.objects.create(channel=self.general, user=self.alice, content=str(i)).id for i in range(5)]
        d = self.get(self.url() + '?limit=2').json()
        self.assertEqual([m['id'] for m in d['messages']], ids[3:])
        self.assertTrue(d['has_more'])
        d = self.get(self.url() + '?limit=2&before=%d' % ids[3]).json()
        self.assertEqual([m['id'] for m in d['messages']], ids[1:3])
        d = self.get(self.url() + '?limit=2&after=%d' % ids[0]).json()
        self.assertEqual([m['id'] for m in d['messages']], ids[1:3])
        self.assertEqual(self.get(self.url() + '?limit=0').status_code, 400)
        self.assertEqual(self.get(self.url() + '?before=x').status_code, 400)
        self.assertEqual(self.get(self.url() + '?before=1&after=2').status_code, 400)

    def test_threads(self):
        parent = Message.objects.create(channel=self.general, user=self.alice, content='p')
        r = self.send('post', self.url(), {'content': 'reply', 'parent_id': parent.id})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['parent_id'], parent.id)
        top = self.get(self.url()).json()['messages']
        self.assertEqual([m['content'] for m in top], ['p'])
        self.assertEqual(top[0]['reply_count'], 1)
        replies = self.get(self.url() + '?thread=%d' % parent.id).json()['messages']
        self.assertEqual([m['content'] for m in replies], ['reply'])

    def test_get_edit_delete_permissions(self):
        mine = Message.objects.create(channel=self.general, user=self.alice, content='mine')
        theirs = Message.objects.create(channel=self.general, user=self.bob, content='theirs')
        self.assertEqual(self.get('/api/v1/messages/%d/' % theirs.id).status_code, 200)
        r = self.send('patch', '/api/v1/messages/%d/' % mine.id, {'content': 'edited'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['is_edited'])
        self.assertEqual(self.send('patch', '/api/v1/messages/%d/' % theirs.id, {'content': 'x'}).status_code, 403)
        self.assertEqual(self.client.delete('/api/v1/messages/%d/' % theirs.id, **self.bearer(self.full)).status_code, 403)
        adm, _ = apitokens.create_token(self.admin, 'a')
        self.assertEqual(self.send('patch', '/api/v1/messages/%d/' % theirs.id, {'content': 'x'}, raw=adm).status_code, 403)
        self.assertEqual(self.client.delete('/api/v1/messages/%d/' % theirs.id, **self.bearer(adm)).status_code, 204)
        self.assertEqual(self.client.delete('/api/v1/messages/%d/' % mine.id, **self.bearer(self.full)).status_code, 204)
        self.assertEqual(self.get('/api/v1/messages/%d/' % mine.id).status_code, 404)

    def test_message_in_inaccessible_channel_404(self):
        dm = Channel.objects.create(name='DM', is_private=True)
        dm.members.add(self.bob, self.carol)
        m = Message.objects.create(channel=dm, user=self.bob, content='secret')
        self.assertEqual(self.get('/api/v1/messages/%d/' % m.id).status_code, 404)
        self.assertEqual(self.send('patch', '/api/v1/messages/%d/' % m.id, {'content': 'x'}).status_code, 404)
        self.assertEqual(self.client.delete('/api/v1/messages/%d/' % m.id, **self.bearer(self.full)).status_code, 404)
        adm, _ = apitokens.create_token(self.admin, 'a')
        self.assertEqual(self.get('/api/v1/messages/%d/' % m.id, raw=adm).status_code, 404)


class DmAndUserTests(Base):
    def test_start_get_and_list_dms(self):
        r = self.send('post', '/api/v1/dms/', {'username': 'bob'})
        self.assertEqual(r.status_code, 201)
        dm_id = r.json()['id']
        self.assertEqual(r.json()['name'], 'bob')
        r2 = self.send('post', '/api/v1/dms/', {'user_id': self.bob.id})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()['id'], dm_id)
        self.assertEqual([d['id'] for d in self.get('/api/v1/dms/').json()['dms']], [dm_id])
        self.assertEqual(self.get('/api/v1/dms/').json()['dms'][0]['dm_users'], [{'id': self.bob.id, 'username': 'bob'}])
        self.assertEqual(self.send('post', '/api/v1/dms/', {}).status_code, 400)
        self.assertEqual(self.send('post', '/api/v1/dms/', {'username': 'nobody'}).status_code, 404)
        # Other users don't see it.
        carol, _ = apitokens.create_token(self.carol, 'c')
        self.assertEqual(self.get('/api/v1/dms/', raw=carol).json()['dms'], [])
        self.assertEqual(self.get('/api/v1/dms/%d/messages/' % dm_id, raw=carol).status_code, 404)

    def test_dm_messages(self):
        dm_id = self.send('post', '/api/v1/dms/', {'username': 'bob'}).json()['id']
        r = self.send('post', '/api/v1/dms/%d/messages/' % dm_id, {'content': 'psst'})
        self.assertEqual(r.status_code, 201)
        bob, _ = apitokens.create_token(self.bob, 'b')
        d = self.get('/api/v1/dms/%d/messages/' % dm_id, raw=bob).json()
        self.assertEqual([m['content'] for m in d['messages']], ['psst'])
        members = self.get('/api/v1/dms/%d/members/' % dm_id).json()['members']
        self.assertEqual(sorted(u['username'] for u in members), ['alice', 'bob'])

    def test_users(self):
        d = self.get('/api/v1/users/').json()['users']
        self.assertEqual([u['username'] for u in d], ['admin', 'alice', 'bob', 'carol'])
        d = self.get('/api/v1/users/?q=bo').json()['users']
        self.assertEqual([u['username'] for u in d], ['bob'])
        self.assertNotIn('email', d[0])


class SearchTests(Base):
    def test_search_scoped_to_accessible_channels(self):
        Message.objects.create(channel=self.general, user=self.bob, content='needle public')
        group = Group.objects.create(name='team')
        team = Channel.objects.create(name='team', group=group)
        Message.objects.create(channel=team, user=self.bob, content='needle team')
        dm = Channel.objects.create(name='DM', is_private=True)
        dm.members.add(self.bob, self.carol)
        Message.objects.create(channel=dm, user=self.bob, content='needle dm')
        d = self.get('/api/v1/search/?q=needle').json()
        self.assertEqual([r['content'] for r in d['results']], ['needle public'])
        self.assertEqual(d['total'], 1)
        self.alice.groups.add(group)
        d = self.get('/api/v1/search/?q=needle').json()
        self.assertEqual(sorted(r['content'] for r in d['results']), ['needle public', 'needle team'])
        self.assertEqual(self.get('/api/v1/search/').status_code, 400)


class RealtimeParityTests(Base):
    def test_post_broadcasts_and_notifies(self):
        with mock.patch('chat.api_v1.get_channel_layer') as layer_fn, \
                mock.patch('chat.api_v1.emit_channel_activity') as activity, \
                mock.patch('chat.notifications.notify_new_message') as notify:
            layer = mock.Mock()
            sent = []
            layer_fn.return_value = layer
            with mock.patch('chat.api_v1.async_to_sync', side_effect=lambda f: (lambda *a: sent.append(a))):
                r = self.send('post', '/api/v1/channels/%d/messages/' % self.general.id, {'content': 'hi @bob'})
        self.assertEqual(r.status_code, 201)
        groups = [a[0] for a in sent]
        self.assertIn('chat_%d' % self.general.id, groups)
        event = [a[1] for a in sent if a[0] == 'chat_%d' % self.general.id][0]
        self.assertEqual(event['type'], 'chat_message')
        self.assertEqual(event['message'], 'hi @bob')
        activity.assert_called_once()
        notify.assert_called_once()

    def test_post_reaches_websocket_client_and_webhooks(self):
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        async_to_sync(layer.flush)()
        async_to_sync(layer.group_add)('chat_%d' % self.general.id, 'test-listener')
        with mock.patch('chat.webhooks.dispatch_message_webhooks') as hooks:
            r = self.send('post', '/api/v1/channels/%d/messages/' % self.general.id, {'content': 'hello @bob'})
        self.assertEqual(r.status_code, 201)
        hooks.assert_called_once()
        event = async_to_sync(layer.receive)('test-listener')
        self.assertEqual(event['type'], 'chat_message')
        self.assertEqual(event['id'], r.json()['id'])

    def test_mention_notification_sent_to_mentioned_user(self):
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        async_to_sync(layer.flush)()
        async_to_sync(layer.group_add)('user_%d' % self.bob.id, 'bob-listener')
        self.send('post', '/api/v1/channels/%d/messages/' % self.general.id, {'content': 'hey @bob'})
        event = async_to_sync(layer.receive)('bob-listener')
        self.assertEqual(event['type'], 'notification')

    def test_edit_and_delete_broadcast(self):
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        async_to_sync(layer.flush)()
        async_to_sync(layer.group_add)('chat_%d' % self.general.id, 'edit-listener')
        m = Message.objects.create(channel=self.general, user=self.alice, content='a')
        self.send('patch', '/api/v1/messages/%d/' % m.id, {'content': 'b'})
        event = async_to_sync(layer.receive)('edit-listener')
        self.assertEqual(event['type'], 'message_updated')
        self.assertEqual(event['message'], 'b')
        self.client.delete('/api/v1/messages/%d/' % m.id, **self.bearer(self.full))
        event = async_to_sync(layer.receive)('edit-listener')
        self.assertEqual(event['type'], 'message_deleted')
        self.assertEqual(event['id'], m.id)


class OpenApiTests(Base):
    def test_spec_31_and_dynamic_version(self):
        r = self.client.get('/api/openapi.json')
        self.assertEqual(r.status_code, 200)
        spec = r.json()
        self.assertEqual(spec['openapi'], '3.1.0')
        from django.conf import settings
        self.assertEqual(spec['info']['version'], settings.APP_VERSION)
        self.assertEqual(spec['info']['version'], '0.7.0')
        self.assertEqual(set(spec['components']['securitySchemes']), {'bearerAuth', 'cookieAuth'})
        with self.settings(APP_VERSION='9.9.9'):
            self.assertEqual(self.client.get('/api/openapi.json').json()['info']['version'], '9.9.9')

    def _routes(self):
        out = set()

        def walk(patterns, prefix=''):
            for p in patterns:
                if hasattr(p, 'url_patterns'):
                    walk(p.url_patterns, prefix + str(p.pattern))
                else:
                    out.add(prefix + str(p.pattern))
        walk(get_resolver().url_patterns)
        return out

    def test_spec_covers_every_api_route(self):
        spec = self.client.get('/api/openapi.json').json()
        documented = set(spec['paths'])
        actual = set()
        for route in self._routes():
            path = '/' + route
            if path.startswith('/api/v1/') or path in ('/api/openapi.json', '/api/docs', '/api/docs/', '/health/'):
                if path == '/api/docs/':
                    continue
                actual.add(re.sub(r'<(?:int|str):([^>]+)>', r'{\1}', path))
        self.assertEqual(documented, actual)

    def test_refs_resolve(self):
        spec = self.client.get('/api/openapi.json').json()
        for ref in set(re.findall(r'"\$ref": "([^"]+)"', json.dumps(spec))):
            cur = spec
            for part in ref[2:].split('/'):
                self.assertIn(part, cur, ref)
                cur = cur[part]

    def test_docs_page_csp_and_self_contained(self):
        r = self.client.get('/api/docs')
        self.assertEqual(r.status_code, 200)
        csp = r['Content-Security-Policy']
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn('unsafe-inline', csp)
        html = r.content.decode()
        self.assertNotRegex(html, r'(src|href)="https?://')
        self.assertNotIn('<script>', html)
        self.assertNotIn('style=', html)
        self.assertIn('csrftoken', r.cookies)
        for asset in re.findall(r'(?:src|href)="(/static/[^"]+)"', html):
            from django.contrib.staticfiles import finders
            self.assertIsNotNone(finders.find(asset[len('/static/'):]), asset)
        from django.contrib.staticfiles import finders
        js = open(finders.find('chat/api_docs/docs.js')).read()
        self.assertNotRegex(js, r'https?://')
        self.assertNotIn('innerHTML', js)
