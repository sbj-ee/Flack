import json

from django.test import TestCase, Client
from django.contrib.auth.models import User

from .models import Channel


class SlashAutocompleteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='su')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.force_login(self.user)

    def test_slash_command_data_embedded(self):
        resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('id="slash-commands-data"', html)
        self.assertIn('id="command-box"', html)
        # Each command exposes name + description; check a known one is present.
        names = {c['name'] for c in resp.context['slash_commands']}
        self.assertIn('roll', names)
        self.assertIn('help', names)
        for c in resp.context['slash_commands']:
            self.assertIn('description', c)
            self.assertIn('usage', c)
