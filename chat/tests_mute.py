from django.test import TestCase, Client
from django.contrib.auth.models import User

from .models import Channel, UserStatus, ChannelMute
from .notifications import filter_notifiable


class MuteToggleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='mu')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.force_login(self.user)

    def test_toggle_mute_on_and_off(self):
        url = f'/chat/{self.channel.id}/mute/'
        r1 = self.client.post(url)
        self.assertTrue(r1.json()['muted'])
        self.assertTrue(ChannelMute.objects.filter(user=self.user, channel=self.channel).exists())

        r2 = self.client.post(url)
        self.assertFalse(r2.json()['muted'])
        self.assertFalse(ChannelMute.objects.filter(user=self.user, channel=self.channel).exists())

    def test_mute_requires_access(self):
        from django.contrib.auth.models import Group
        outsider = User.objects.create(username='out')
        private = Channel.objects.create(name='priv', group=Group.objects.create(name='g'))
        c = Client()
        c.force_login(outsider)
        self.assertEqual(c.post(f'/chat/{private.id}/mute/').status_code, 403)


class NotificationSuppressionTests(TestCase):
    def setUp(self):
        self.channel = Channel.objects.create(name='general')
        self.alice = User.objects.create(username='alice')
        self.bob = User.objects.create(username='bob')
        self.carol = User.objects.create(username='carol')

    def test_muted_user_filtered_out(self):
        ChannelMute.objects.create(user=self.bob, channel=self.channel)
        result = filter_notifiable([self.alice, self.bob, self.carol], self.channel.id)
        self.assertEqual({u.id for u in result}, {self.alice.id, self.carol.id})

    def test_dnd_user_filtered_out(self):
        UserStatus.objects.create(user=self.carol, do_not_disturb=True)
        result = filter_notifiable([self.alice, self.bob, self.carol], self.channel.id)
        self.assertEqual({u.id for u in result}, {self.alice.id, self.bob.id})

    def test_all_notifiable_when_no_mute_or_dnd(self):
        result = filter_notifiable([self.alice, self.bob], self.channel.id)
        self.assertEqual(len(result), 2)
