from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User, Group
from .models import Channel

class GroupAccessTests(TestCase):
    def setUp(self):
        # Create groups
        self.dev_group = Group.objects.create(name='Developers')
        self.design_group = Group.objects.create(name='Designers')

        # Create users
        self.dev_user = User.objects.create_user(username='dev_user', password='password')
        self.dev_user.groups.add(self.dev_group)

        self.design_user = User.objects.create_user(username='design_user', password='password')
        self.design_user.groups.add(self.design_group)

        self.outsider_user = User.objects.create_user(username='outsider', password='password')

        # Create channels
        self.public_channel = Channel.objects.create(name='Public Channel')
        self.dev_channel = Channel.objects.create(name='Dev Channel', group=self.dev_group)
        self.design_channel = Channel.objects.create(name='Design Channel', group=self.design_group)

        self.client = Client()

    def test_public_channel_access(self):
        """Public channels should be accessible by everyone."""
        # Dev user
        self.client.force_login(self.dev_user)
        resp = self.client.get(reverse('chat_room', kwargs={'channel_id': self.public_channel.id}))
        self.assertEqual(resp.status_code, 200)

        # Outsider user
        self.client.force_login(self.outsider_user)
        resp = self.client.get(reverse('chat_room', kwargs={'channel_id': self.public_channel.id}))
        self.assertEqual(resp.status_code, 200)

    def test_group_channel_access_allowed(self):
        """Users in the group should be able to access the channel."""
        self.client.force_login(self.dev_user)
        resp = self.client.get(reverse('chat_room', kwargs={'channel_id': self.dev_channel.id}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Dev Channel')

    def test_group_channel_access_denied(self):
        """Users NOT in the group should be denied access."""
        # Design user trying to access Dev channel
        self.client.force_login(self.design_user)
        resp = self.client.get(reverse('chat_room', kwargs={'channel_id': self.dev_channel.id}))
        self.assertEqual(resp.status_code, 302) # Redirects to channel list
        self.assertRedirects(resp, reverse('channel_list'))

        # Outsider user trying to access Dev channel
        self.client.force_login(self.outsider_user)
        resp = self.client.get(reverse('chat_room', kwargs={'channel_id': self.dev_channel.id}))
        self.assertEqual(resp.status_code, 302)

    def test_channel_list_filtering(self):
        """Channel list should only show public channels and user's group channels."""
        self.client.force_login(self.dev_user)
        resp = self.client.get(reverse('channel_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Public Channel')
        self.assertContains(resp, 'Dev Channel')
        self.assertNotContains(resp, 'Design Channel')

        self.client.force_login(self.outsider_user)
        resp = self.client.get(reverse('channel_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Public Channel')
        self.assertNotContains(resp, 'Dev Channel')
        self.assertNotContains(resp, 'Design Channel')

    def test_create_channel_with_group(self):
        """A member can assign a new channel to a group they belong to."""
        self.client.force_login(self.dev_user)
        resp = self.client.post(reverse('create_channel'), {
            'name': 'New Dev Channel',
            'group': self.dev_group.id
        })
        self.assertEqual(resp.status_code, 302)

        # Verify creation
        new_channel = Channel.objects.get(name='New Dev Channel')
        self.assertEqual(new_channel.group, self.dev_group)

    def test_cannot_assign_channel_to_foreign_group(self):
        """A non-member cannot create a channel in a group they don't belong to."""
        self.client.force_login(self.dev_user)
        resp = self.client.post(reverse('create_channel'), {
            'name': 'Sneaky Channel',
            'group': self.design_group.id  # dev_user is NOT in Designers
        })
        self.assertEqual(resp.status_code, 200)  # form re-renders with an error
        self.assertFalse(Channel.objects.filter(name='Sneaky Channel').exists())

    def test_superuser_can_assign_any_group(self):
        admin = User.objects.create_superuser(username='admin_g', email='a@x.com', password='Str0ng!pass')
        self.client.force_login(admin)
        resp = self.client.post(reverse('create_channel'), {
            'name': 'Admin Channel',
            'group': self.design_group.id  # admin is in no group, but is superuser
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Channel.objects.get(name='Admin Channel').group, self.design_group)
