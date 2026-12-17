from django.test import TestCase, Client
from django.contrib.auth.models import User
from .models import Channel


class MentionAutocompleteTests(TestCase):
    """The chat room embeds the candidate usernames for @mention autocomplete."""

    def setUp(self):
        self.channel = Channel.objects.create(name='general')
        self.me = User.objects.create(username='me')
        self.alice = User.objects.create(username='alice')
        for u in (self.me, self.alice):
            self.channel.members.add(u)

    def test_mention_data_and_box_present(self):
        c = Client()
        c.force_login(self.me)
        resp = c.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('id="mention-users-data"', html)
        self.assertIn('id="mention-box"', html)
        # Other users are offered as mention candidates; self is excluded.
        self.assertIn('alice', resp.context['mention_users'])
        self.assertNotIn('me', resp.context['mention_users'])
