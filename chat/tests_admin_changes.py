from django.test import TestCase, Client
from django.contrib.auth.models import User, Group
from chat.models import Channel

class AdminChangesTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'password')
        self.client.force_login(self.admin)
        self.channel = Channel.objects.create(name='general')

    def test_delete_channel_direct(self):
        """Test channel deletion via POST request works directly."""
        response = self.client.post(f'/chat/{self.channel.id}/delete/')
        # Should redirect to channel_list upon success
        self.assertRedirects(response, '/')
        # Channel should be deleted
        self.assertFalse(Channel.objects.filter(id=self.channel.id).exists())

    def test_jail_channel(self):
        """Test jailing a channel."""
        # Create a user and add to a hypothetical Jail group just to test clearing
        jail_group, _ = Group.objects.get_or_create(name='Jail')
        user = User.objects.create_user('user', 'u@e.com', 'pass')
        jail_group.user_set.add(user)
        
        # Verify user is in group
        self.assertTrue(user.groups.filter(name='Jail').exists())
        
        # Helper URL reverse would be better but hardcoded for now based on urls.py
        response = self.client.post('/custom_admin/channel_action/', {
            'action': 'jail',
            'channel_id': self.channel.id
        })
        
        self.assertRedirects(response, '/custom_admin/')
        
        # Reload channel
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.group.name, 'Jail')
        
        # Verify Jail group is empty of users
        self.assertEqual(jail_group.user_set.count(), 0)
