"""DM security + notification-delivery tests for the HTTP send_message path."""
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Channel, Message


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class SendMessageNotificationTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username='alice', password='pw')
        self.bob = User.objects.create_user(username='bob', password='pw')
        self.public = Channel.objects.create(name='general')
        self.dm = Channel.objects.create(name='dm', is_private=True)
        self.dm.members.add(self.alice, self.bob)

    def _capture(self, user):
        layer = get_channel_layer()
        async_to_sync(layer.group_add)(f'user_{user.id}', 'cap')
        return layer

    def test_dm_message_notifies_other_member(self):
        layer = self._capture(self.bob)
        self.client.force_login(self.alice)
        resp = self.client.post(reverse('send_message'), {'channel': self.dm.id, 'content': 'hi bob'})
        self.assertEqual(resp.status_code, 200)
        event = async_to_sync(layer.receive)('cap')
        self.assertEqual(event['type'], 'notification')
        self.assertEqual(event['channel_id'], self.dm.id)
        self.assertEqual(event['sender'], 'alice')

    def test_mention_notifies_user(self):
        layer = self._capture(self.bob)
        self.client.force_login(self.alice)
        resp = self.client.post(reverse('send_message'), {'channel': self.public.id, 'content': 'hey @bob'})
        self.assertEqual(resp.status_code, 200)
        event = async_to_sync(layer.receive)('cap')
        self.assertEqual(event['type'], 'notification')
        self.assertEqual(event['sender'], 'alice')

    def test_non_member_cannot_post_to_dm(self):
        carol = User.objects.create_user(username='carol', password='pw')
        self.client.force_login(carol)
        resp = self.client.post(reverse('send_message'), {'channel': self.dm.id, 'content': 'sneak'})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Message.objects.filter(channel=self.dm, content='sneak').exists())
