from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from .models import Channel, Message
from .forms import ChannelForm, MessageForm

class ModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.channel = Channel.objects.create(name='general')

    def test_channel_str(self):
        self.assertEqual(str(self.channel), 'general')

    def test_channel_topic(self):
        """Test channel topic field."""
        self.channel.topic = "Discussion about general topics"
        self.channel.save()
        refreshed = Channel.objects.get(id=self.channel.id)
        self.assertEqual(refreshed.topic, "Discussion about general topics")

    def test_channel_topic_blank(self):
        """Test that channel topic can be blank."""
        channel = Channel.objects.create(name='notopic')
        self.assertEqual(channel.topic, '')

    def test_message_creation(self):
        message = Message.objects.create(channel=self.channel, user=self.user, content='hello')
        self.assertEqual(message.content, 'hello')
        self.assertEqual(message.channel, self.channel)

    def test_message_pinning(self):
        """Test message pinning functionality."""
        message = Message.objects.create(channel=self.channel, user=self.user, content='pin me')
        self.assertFalse(message.is_pinned)
        message.is_pinned = True
        message.save()
        refreshed = Message.objects.get(id=message.id)
        self.assertTrue(refreshed.is_pinned)

class FormTests(TestCase):
    def test_valid_channel_form(self):
        form_data = {'name': 'New Channel', 'is_private': False}
        form = ChannelForm(data=form_data)
        self.assertTrue(form.is_valid())

    def test_channel_form_with_topic(self):
        """Test channel form includes topic field."""
        form_data = {'name': 'New Channel', 'topic': 'A great topic', 'is_private': False}
        form = ChannelForm(data=form_data)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['topic'], 'A great topic')

    def test_invalid_channel_form(self):
        form_data = {'name': '', 'is_private': False}
        form = ChannelForm(data=form_data)
        self.assertFalse(form.is_valid())

    def test_valid_message_form(self):
        # MessageForm requires a channel instance for validation if 'channel' is in fields?
        # Let's check forms.py again. fields = ['channel', 'content'].
        # We need to pass a valid channel ID/instance.
        user = User.objects.create_user('u', 'p')
        channel = Channel.objects.create(name='c')
        form_data = {'channel': channel.id, 'content': 'Test msg'}
        form = MessageForm(data=form_data)
        self.assertTrue(form.is_valid())

class ViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.other_user = User.objects.create_user(username='other', password='password')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()

    def test_channel_list_requires_login(self):
        response = self.client.get(reverse('channel_list'))
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(response.status_code, 302)

    def test_channel_list_access(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('channel_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'general')

    def test_chat_room_access_allowed(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('chat_room', kwargs={'channel_id': self.channel.id}))
        self.assertEqual(response.status_code, 200)

    def test_chat_room_access_denied(self):
        self.channel.is_private = True
        self.channel.save()
        self.client.force_login(self.other_user) # Not a member
        response = self.client.get(reverse('chat_room', kwargs={'channel_id': self.channel.id}))
        self.assertEqual(response.status_code, 302)

    def test_create_channel_view(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('create_channel'), {'name': 'My New Channel', 'is_private': False})
        self.assertEqual(response.status_code, 302) # Redirects on success
        self.assertTrue(Channel.objects.filter(name='My New Channel').exists())
        # Check membership
        new_channel = Channel.objects.get(name='My New Channel')
        self.assertTrue(new_channel.members.filter(id=self.user.id).exists())

    def test_send_message_view(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('send_message'), {
            'channel': self.channel.id,
            'content': 'Hello World'
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Message.objects.filter(content='Hello World').exists())

    def test_create_channel_with_topic(self):
        """Test creating a channel with a topic."""
        self.client.force_login(self.user)
        response = self.client.post(reverse('create_channel'), {
            'name': 'Topical Channel',
            'topic': 'This is what we discuss here',
            'is_private': False
        })
        self.assertEqual(response.status_code, 302)
        channel = Channel.objects.get(name='Topical Channel')
        self.assertEqual(channel.topic, 'This is what we discuss here')

    def test_chat_room_displays_topic(self):
        """Test that chat room displays the channel topic."""
        self.channel.topic = "General discussion"
        self.channel.save()
        self.client.force_login(self.user)
        response = self.client.get(reverse('chat_room', kwargs={'channel_id': self.channel.id}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'General discussion')

    def test_start_dm(self):
        """Test starting a direct message conversation."""
        self.client.force_login(self.user)
        response = self.client.post(reverse('start_dm', kwargs={'user_id': self.other_user.id}))
        # Should redirect to the DM channel
        self.assertEqual(response.status_code, 302)
        # Check DM was created
        dm = Channel.objects.filter(is_private=True, members=self.user).filter(members=self.other_user).first()
        self.assertIsNotNone(dm)

    def test_start_dm_existing(self):
        """Test that starting a DM with existing conversation redirects to it."""
        # Create existing DM
        dm = Channel.objects.create(name=f"DM-{self.user.id}-{self.other_user.id}", is_private=True)
        dm.members.add(self.user, self.other_user)

        self.client.force_login(self.user)
        response = self.client.get(reverse('start_dm', kwargs={'user_id': self.other_user.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(str(dm.id), response.url)

class ConsumerImportTests(TestCase):
    """Test that consumer module can be imported correctly."""

    def test_consumers_import(self):
        """Test that consumers module imports without error."""
        from chat import consumers
        self.assertTrue(hasattr(consumers, 'ChatConsumer'))
        self.assertTrue(hasattr(consumers, 'GlobalPresenceConsumer'))

    def test_routing_import(self):
        """Test that routing is configured correctly."""
        from chat import routing
        self.assertTrue(hasattr(routing, 'websocket_urlpatterns'))
        self.assertEqual(len(routing.websocket_urlpatterns), 2)

from django.core.files.uploadedfile import SimpleUploadedFile

class WorkflowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='flowuser', password='password')
        self.client = Client()
        self.client.force_login(self.user)

    def test_full_workflow_with_attachment(self):
        # 1. Create Channel
        resp = self.client.post(reverse('create_channel'), {'name': 'Attachment Channel', 'is_private': False})
        self.assertEqual(resp.status_code, 302)
        channel = Channel.objects.get(name='Attachment Channel')
        
        # 2. Send Text Message
        resp = self.client.post(reverse('send_message'), {
            'channel': channel.id,
            'content': 'First text message'
        })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Message.objects.filter(content='First text message').exists())
        
        # 3. Send Message with Attachment
        # Create a dummy file
        test_file = SimpleUploadedFile("test_file.txt", b"file_content", content_type="text/plain")
        
        resp = self.client.post(reverse('send_message'), {
            'channel': channel.id,
            'content': 'Message with file',
            'attachment': test_file
        })
        self.assertEqual(resp.status_code, 200)
        
        # Assertions
        msg = Message.objects.get(content='Message with file')
        self.assertTrue(msg.attachments.exists())
        attachment = msg.attachments.first()
        # file.name usually includes path 'attachments/test_file_....txt'
        self.assertIn('test_file', attachment.file.name)

    def test_workflow_with_unsafe_attachment(self):
        # 1. Create Channel
        resp = self.client.post(reverse('create_channel'), {'name': 'Safe Channel', 'is_private': False})
        channel = Channel.objects.get(name='Safe Channel')
        
        # 2. Try to send unsafe file
        unsafe_file = SimpleUploadedFile("malware.exe", b"malicious_code", content_type="application/x-msdownload")
        
        resp = self.client.post(reverse('send_message'), {
            'channel': channel.id,
            'content': 'Check this out',
            'attachment': unsafe_file
        })
        
        # Should return success: False because form is invalid
        # Rejected uploads return 400 with the reason (v0.3.0) so the client can show it.
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['success'], False)
        self.assertIn('Unsupported file extension', resp.json()['error'])
        
        # Verify message was NOT created
        self.assertFalse(Message.objects.filter(content='Check this out').exists())

