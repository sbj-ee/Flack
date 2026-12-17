from unittest.mock import patch

from django.test import TestCase, Client
from django.contrib.auth.models import User, Group

from .models import Channel, Message


class MessagePaginationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='u')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.force_login(self.user)
        # m0 (oldest) .. m6 (newest)
        self.msgs = [
            Message.objects.create(channel=self.channel, user=self.user, content=f'm{i}')
            for i in range(7)
        ]

    def test_initial_load_limits_to_latest_page(self):
        with patch('chat.views.MESSAGE_PAGE_SIZE', 3):
            resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        shown = list(resp.context['messages'])
        # Only the newest 3, in chronological order.
        self.assertEqual([m.content for m in shown], ['m4', 'm5', 'm6'])
        self.assertTrue(resp.context['has_older'])
        self.assertEqual(resp.context['oldest_id'], self.msgs[4].id)

    def test_no_older_flag_when_all_fit(self):
        with patch('chat.views.MESSAGE_PAGE_SIZE', 50):
            resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertFalse(resp.context['has_older'])

    def test_load_older_returns_previous_page(self):
        with patch('chat.views.MESSAGE_PAGE_SIZE', 3):
            data = self.client.get(
                f'/chat/{self.channel.id}/older/', {'before': self.msgs[4].id}
            ).json()
        # The 3 messages before m4 -> m1, m2, m3.
        for i in (1, 2, 3):
            self.assertIn(f'id="message-{self.msgs[i].id}"', data['html'])
        self.assertNotIn(f'id="message-{self.msgs[4].id}"', data['html'])
        self.assertTrue(data['has_older'])  # m0 is still older
        self.assertEqual(data['oldest_id'], self.msgs[1].id)

    def test_load_older_end_of_history(self):
        with patch('chat.views.MESSAGE_PAGE_SIZE', 3):
            data = self.client.get(
                f'/chat/{self.channel.id}/older/', {'before': self.msgs[1].id}
            ).json()
        self.assertIn(f'id="message-{self.msgs[0].id}"', data['html'])
        self.assertFalse(data['has_older'])
        self.assertEqual(data['oldest_id'], self.msgs[0].id)

    def test_load_older_invalid_cursor(self):
        resp = self.client.get(f'/chat/{self.channel.id}/older/', {'before': 'abc'})
        self.assertEqual(resp.status_code, 400)

    def test_load_older_requires_access(self):
        outsider = User.objects.create(username='outsider')
        group = Group.objects.create(name='secret')
        private = Channel.objects.create(name='priv', group=group)
        c = Client()
        c.force_login(outsider)
        resp = c.get(f'/chat/{private.id}/older/', {'before': 999999})
        self.assertEqual(resp.status_code, 403)
