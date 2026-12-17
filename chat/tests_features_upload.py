
import io
import json
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from chat.models import Channel, Message, FileAttachment
from PIL import Image

class MessageUploadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.login(username='testuser', password='password')

    def test_upload_image_only(self):
        """Test uploading an image without text content."""
        # Create a valid minimal PNG
        img_io = io.BytesIO()
        image = Image.new('RGB', (10, 10), color='red')
        image.save(img_io, format='PNG')
        img_io.seek(0)
        
        file = SimpleUploadedFile("test.png", img_io.read(), content_type="image/png")
        
        response = self.client.post('/send_message/', {
            'channel': self.channel.id,
            'attachment': file,
            'content': ''
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'success': True})
        
        # Verify message created
        message = Message.objects.last()
        self.assertEqual(message.user, self.user)
        self.assertEqual(message.channel, self.channel)
        self.assertEqual(message.content, '') 
        self.assertTrue(message.attachments.exists())
        # Django may add suffix to avoid filename collisions
        self.assertIn('test', message.attachments.first().filename)
        self.assertTrue(message.attachments.first().filename.endswith('.png'))

    def test_upload_image_with_text(self):
        """Test uploading an image WITH text content."""
        img_io = io.BytesIO()
        image = Image.new('RGB', (10, 10), color='blue')
        image.save(img_io, format='PNG')
        img_io.seek(0)
        
        file = SimpleUploadedFile("blue.png", img_io.read(), content_type="image/png")
        
        response = self.client.post('/send_message/', {
            'channel': self.channel.id,
            'attachment': file,
            'content': 'Check out this blue square!'
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'success': True})
        
        message = Message.objects.last()
        self.assertEqual(message.content, 'Check out this blue square!')
        self.assertTrue(message.attachments.exists())
        # Django may add suffix to avoid filename collisions
        self.assertIn('blue', message.attachments.first().filename)
        self.assertTrue(message.attachments.first().filename.endswith('.png'))

    def test_upload_text_only(self):
        """Test standard text message logic via this endpoint (though typically handled via WS)."""
        response = self.client.post('/send_message/', {
            'channel': self.channel.id,
            'content': 'Just text'
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'success': True})
        
        message = Message.objects.last()
        self.assertEqual(message.content, 'Just text')
        self.assertFalse(message.attachments.exists())
