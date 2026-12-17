from django.test import TestCase, Client
from django.contrib.auth.models import User
from .models import Channel, Message, Reaction
from django.urls import reverse

class FeatureTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='featureuser', password='password')
        self.other_user = User.objects.create_user(username='otheruser', password='password')
        self.channel = Channel.objects.create(name='featurechannel')
        self.channel.members.add(self.user)
        self.client = Client()

    def test_threaded_replies_db(self):
        """Test threaded replies using direct database operations."""
        parent = Message.objects.create(
            channel=self.channel, user=self.user, content='Parent message'
        )
        reply = Message.objects.create(
            channel=self.channel, user=self.user, content='Reply message', parent=parent
        )

        self.assertEqual(reply.parent, parent)
        self.assertEqual(reply.parent_id, parent.id)
        self.assertEqual(parent.replies.count(), 1)
        self.assertEqual(parent.replies.first(), reply)

    def test_edit_message_db(self):
        """Test message editing using direct database operations."""
        msg = Message.objects.create(
            channel=self.channel, user=self.user, content="Original"
        )

        # Edit the message
        msg.content = 'Edited content'
        msg.is_edited = True
        msg.save()

        # Verify DB
        updated_msg = Message.objects.get(pk=msg.pk)
        self.assertEqual(updated_msg.content, 'Edited content')
        self.assertTrue(updated_msg.is_edited)

    def test_delete_message_db(self):
        """Test message deletion using direct database operations."""
        # Test deleting a root message
        msg = Message.objects.create(
            channel=self.channel, user=self.user, content="To delete"
        )
        msg_id = msg.id
        msg.delete()

        # Verify deleted
        self.assertFalse(Message.objects.filter(id=msg_id).exists())

        # Test deleting a reply
        parent = Message.objects.create(
            channel=self.channel, user=self.user, content="Parent"
        )
        reply = Message.objects.create(
            channel=self.channel, user=self.user, content="Reply", parent=parent
        )
        reply_id = reply.id
        reply.delete()

        # Verify reply deleted but parent remains
        self.assertFalse(Message.objects.filter(id=reply_id).exists())
        self.assertTrue(Message.objects.filter(id=parent.id).exists())

    def test_reactions_db(self):
        """Test reactions using direct database operations."""
        msg = Message.objects.create(
            channel=self.channel, user=self.user, content="React to me"
        )

        # Add reaction
        reaction = Reaction.objects.create(
            message=msg, user=self.user, emoji='👍'
        )

        # Verify DB
        self.assertTrue(Reaction.objects.filter(
            message=msg, user=self.user, emoji='👍'
        ).exists())

        # Remove reaction
        reaction.delete()

        # Verify DB
        self.assertFalse(Reaction.objects.filter(
            message=msg, user=self.user, emoji='👍'
        ).exists())

    def test_reaction_unique_constraint(self):
        """Test that duplicate reactions are prevented."""
        msg = Message.objects.create(
            channel=self.channel, user=self.user, content="React to me"
        )
        Reaction.objects.create(message=msg, user=self.user, emoji='👍')

        # Try to add duplicate reaction
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Reaction.objects.create(message=msg, user=self.user, emoji='👍')

    def test_get_replies_view(self):
        # Sync test for the view
        self.client.force_login(self.user)
        parent = Message.objects.create(channel=self.channel, user=self.user, content="Parent")
        reply1 = Message.objects.create(channel=self.channel, user=self.user, content="Reply 1", parent=parent)
        reply2 = Message.objects.create(channel=self.channel, user=self.user, content="Reply 2", parent=parent)

        response = self.client.get(reverse('get_replies', kwargs={'message_id': parent.id}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        
        self.assertIn('replies', data)
        self.assertEqual(len(data['replies']), 2)
        self.assertEqual(data['replies'][0]['message'], "Reply 1")
        self.assertEqual(data['replies'][1]['message'], "Reply 2")
