from django.test import TestCase, Client
from django.utils import timezone
from django.contrib.auth.models import User

from .models import Channel, Message, ChannelReadState


class UnreadDividerTests(TestCase):
    def setUp(self):
        self.me = User.objects.create(username='me')
        self.other = User.objects.create(username='other')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.me, self.other)
        self.client = Client()
        self.client.force_login(self.me)

    def test_divider_before_first_unread_from_others(self):
        # I have read up to "now"; then someone else posts a new message.
        old = Message.objects.create(channel=self.channel, user=self.other, content='old')
        ChannelReadState.objects.create(
            user=self.me, channel=self.channel, last_read_at=timezone.now()
        )
        new = Message.objects.create(channel=self.channel, user=self.other, content='new')

        resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['first_unread_id'], new.id)
        self.assertContains(resp, 'unread-divider')

    def test_no_divider_on_first_visit(self):
        Message.objects.create(channel=self.channel, user=self.other, content='hi')
        resp = self.client.get(f'/chat/{self.channel.id}/')  # no prior read state
        self.assertIsNone(resp.context['first_unread_id'])
        self.assertNotContains(resp, 'unread-divider')

    def test_own_messages_do_not_trigger_divider(self):
        ChannelReadState.objects.create(
            user=self.me, channel=self.channel, last_read_at=timezone.now()
        )
        Message.objects.create(channel=self.channel, user=self.me, content='mine')
        resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertIsNone(resp.context['first_unread_id'])
