from django.test import TestCase
from django.contrib.auth.models import User
from .models import Channel
from .forms import MessageForm
from django.core.files.uploadedfile import SimpleUploadedFile

class AttachmentOptionalCaptionTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.channel = Channel.objects.create(name='test_channel')

    def test_message_with_content_only(self):
        form_data = {'channel': self.channel.id, 'content': 'Just text'}
        form = MessageForm(data=form_data)
        self.assertTrue(form.is_valid())

    def test_message_with_attachment_only(self):
        # Empty content, but has attachment
        form_data = {'channel': self.channel.id, 'content': ''}
        file_data = {'attachment': SimpleUploadedFile("test.txt", b"file_content", content_type="text/plain")}
        
        form = MessageForm(data=form_data, files=file_data)
        self.assertTrue(form.is_valid())

    def test_message_with_both(self):
        form_data = {'channel': self.channel.id, 'content': 'Text and file'}
        file_data = {'attachment': SimpleUploadedFile("test.txt", b"file_content", content_type="text/plain")}
        
        form = MessageForm(data=form_data, files=file_data)
        self.assertTrue(form.is_valid())

    def test_message_with_neither(self):
        form_data = {'channel': self.channel.id, 'content': ''}
        form = MessageForm(data=form_data)
        self.assertFalse(form.is_valid())
        self.assertIn("You must provide either a message or an attachment.", form.errors['__all__'])
