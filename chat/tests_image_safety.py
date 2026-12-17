import os
import io
from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from chat.forms import MessageForm
from PIL import Image

class ImageSafetyTest(TestCase):
    def test_valid_image_upload(self):
        """Test that a valid image is accepted."""
        # Create a valid minimal PNG
        img_io = io.BytesIO()
        image = Image.new('RGB', (10, 10), color = 'red')
        image.save(img_io, format='PNG')
        img_io.seek(0)
        
        file = SimpleUploadedFile("test.png", img_io.read(), content_type="image/png")
        
        form_data = {'channel': 1, 'content': ''} # Channel ID doesn't matter for form cleaning usually, but clean() might check? 
        # Actually ModelForm might need valid FK. We just test the field cleaner separately or construct full form.
        # Let's mock the channel or just test only the attachment field via a dummy instance?
        # Simpler: Just instatiate form and call clean_attachment manually? No, full validation is better.
        
        # We need a channel for full validation if clean() checks it
        # But wait, we can just test the `clean_attachment` logic in isolation if we want, 
        # but integration is better.
        
        # NOTE: ModelForm with FK requires the FK to exist if we validate 'channel' field.
        # So we mock a channel.
        # But we are testing the form logic.
        
        form = MessageForm({}, {'attachment': file})
        # We manually inject cleaned_data for clean_attachment to work if we just call it?
        # No, let's do it properly.
        
        # Bypass FK check by ignoring other errors?
        form.full_clean()
        # We expect 'channel' error but 'attachment' should be fine
        self.assertNotIn('attachment', form.errors)

    def test_invalid_image_content(self):
        """Test that a file with image extension but junk content is rejected."""
        # Content is just text, not PNG
        file = SimpleUploadedFile("fake.png", b"this is not a png", content_type="image/png")
        
        form = MessageForm({}, {'attachment': file})
        form.full_clean()
        
        self.assertIn('attachment', form.errors)
        self.assertEqual(form.errors['attachment'][0], 'Invalid or corrupt image file.')

    def test_text_file_still_works(self):
        """Test that non-image allowed extensions still pass without Pillow check."""
        file = SimpleUploadedFile("notes.txt", b"just text", content_type="text/plain")
        
        form = MessageForm({}, {'attachment': file})
        form.full_clean()
        
        self.assertNotIn('attachment', form.errors)
