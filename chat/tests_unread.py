from django.test import TestCase, RequestFactory
from django.contrib.auth.models import User
from .models import Channel, Message, ChannelReadState
from .views import calculate_unread_counts, chat_room
from django.utils import timezone
from datetime import timedelta

class UnreadCountTests(TestCase):
    def setUp(self):
        self.user1 = User.objects.create_user(username='user1', password='password')
        self.user2 = User.objects.create_user(username='user2', password='password')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user1, self.user2)
        self.factory = RequestFactory()

    def test_unread_count_calculation(self):
        # User 1 sends a message
        Message.objects.create(
            channel=self.channel,
            user=self.user1,
            content='Hello'
        )
        
        # User 2 has not read it (no ReadState)
        counts = calculate_unread_counts(self.user2, [self.channel])
        self.assertEqual(counts[self.channel.id], 1)
        
        # User 2 marks as read (simulating visit)
        ChannelReadState.objects.create(
            user=self.user2,
            channel=self.channel,
            last_read_at=timezone.now()
        )
        
        # Should be 0
        counts = calculate_unread_counts(self.user2, [self.channel])
        self.assertEqual(counts[self.channel.id], 0)
        
        # User 1 sends another message
        Message.objects.create(
            channel=self.channel,
            user=self.user1,
            content='World'
        )
        
        # Should be 1 again
        counts = calculate_unread_counts(self.user2, [self.channel])
        self.assertEqual(counts[self.channel.id], 1)

    def test_chat_room_updates_read_state(self):
        # Ensure visiting chat_room updates the state
        request = self.factory.get(f'/chat/{self.channel.id}/')
        request.user = self.user2
        
        # Initial state: None
        self.assertFalse(ChannelReadState.objects.filter(user=self.user2, channel=self.channel).exists())
        
        response = chat_room(request, self.channel.id)
        
        # Should now exist
        self.assertTrue(ChannelReadState.objects.filter(user=self.user2, channel=self.channel).exists())
