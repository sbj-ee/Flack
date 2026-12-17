from django.test import TestCase, Client
from django.contrib.auth.models import User
from .models import Channel, Message


class PinButtonVisibilityTests(TestCase):
    """The pin button is moderator-only (pinning is restricted to staff/superuser),
    so it must not render for ordinary members."""

    def setUp(self):
        self.channel = Channel.objects.create(name='general')
        self.mod = User.objects.create(username='mod', is_staff=True)
        self.member = User.objects.create(username='member')
        for u in (self.mod, self.member):
            self.channel.members.add(u)
        Message.objects.create(channel=self.channel, user=self.member, content='hi')

    def _render(self, user):
        c = Client()
        c.force_login(user)
        resp = c.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_moderator_sees_pin_button(self):
        html = self._render(self.mod)
        self.assertIn('onclick="togglePin(', html)
        self.assertIn('window.isMod = true', html)

    def test_non_mod_has_no_pin_button(self):
        html = self._render(self.member)
        self.assertNotIn('onclick="togglePin(', html)
        self.assertIn('window.isMod = false', html)
