from django.test import TestCase, Client
from django.contrib.auth.models import User, Group

from .models import Channel


class QuickSwitchTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='qsuser', password='password')
        self.other = User.objects.create_user(username='qsother', password='password')
        self.client = Client()
        self.client.force_login(self.user)

        self.public = Channel.objects.create(name='general')
        # A group channel the user is NOT in -> must be excluded.
        self.secret_group = Group.objects.create(name='Secret')
        self.secret = Channel.objects.create(name='secret-room', group=self.secret_group)
        # A group channel the user IS in -> included.
        self.team = Group.objects.create(name='Team')
        self.user.groups.add(self.team)
        self.team_ch = Channel.objects.create(name='team-room', group=self.team)
        # A DM between the two users.
        self.dm = Channel.objects.create(name='dm-x', is_private=True)
        self.dm.members.add(self.user, self.other)

    def _names(self, resp):
        return {c['name'] for c in resp.json()['channels']}

    def test_lists_accessible_channels(self):
        resp = self.client.get('/channels/quick/')
        self.assertEqual(resp.status_code, 200)
        names = self._names(resp)
        self.assertIn('general', names)
        self.assertIn('team-room', names)

    def test_excludes_groups_user_not_in(self):
        resp = self.client.get('/channels/quick/')
        self.assertNotIn('secret-room', self._names(resp))

    def test_dm_shows_other_username(self):
        resp = self.client.get('/channels/quick/')
        channels = resp.json()['channels']
        dm = next((c for c in channels if c['id'] == self.dm.id), None)
        self.assertIsNotNone(dm)
        self.assertEqual(dm['type'], 'dm')
        self.assertEqual(dm['name'], 'qsother')

    def test_results_sorted_and_have_urls(self):
        resp = self.client.get('/channels/quick/')
        channels = resp.json()['channels']
        names = [c['name'].lower() for c in channels]
        self.assertEqual(names, sorted(names))
        self.assertTrue(all(c['url'] == f"/chat/{c['id']}/" for c in channels))

    def test_requires_login(self):
        self.client.logout()
        resp = self.client.get('/channels/quick/')
        self.assertEqual(resp.status_code, 302)
