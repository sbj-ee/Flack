import io
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from chat.models import Channel, Message, FileAttachment
from PIL import Image


def _png(name='t.png'):
    buf = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(buf, format='PNG')
    buf.seek(0)
    return SimpleUploadedFile(name, buf.read(), content_type='image/png')


class ThreadBackendTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='tuser')
        self.channel = Channel.objects.create(name='general')
        self.channel.members.add(self.user)
        self.client = Client()
        self.client.force_login(self.user)
        self.parent = Message.objects.create(channel=self.channel, user=self.user, content='Parent')

    def test_get_replies_includes_attachment_and_user_id(self):
        reply = Message.objects.create(channel=self.channel, user=self.user, content='r', parent=self.parent)
        FileAttachment.objects.create(message=reply, file=_png('a.png'))
        data = self.client.get(f'/message/{self.parent.id}/replies/').json()
        self.assertEqual(len(data['replies']), 1)
        r = data['replies'][0]
        self.assertEqual(r['user_id'], self.user.id)
        self.assertIsNotNone(r['attachment'])
        self.assertIn('a', r['attachment']['name'])
        self.assertTrue(r['attachment']['url'])

    def test_get_replies_text_reply_has_null_attachment(self):
        Message.objects.create(channel=self.channel, user=self.user, content='hi', parent=self.parent)
        data = self.client.get(f'/message/{self.parent.id}/replies/').json()
        self.assertIsNone(data['replies'][0]['attachment'])

    def test_upload_into_thread_sets_parent(self):
        resp = self.client.post('/send_message/', {
            'channel': self.channel.id,
            'parent_id': self.parent.id,
            'content': '',
            'attachment': _png('thread.png'),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertJSONEqual(resp.content, {'success': True})
        msg = Message.objects.latest('id')
        self.assertEqual(msg.parent_id, self.parent.id)
        self.assertTrue(msg.attachments.exists())

    def test_upload_without_parent_is_top_level(self):
        self.client.post('/send_message/', {
            'channel': self.channel.id,
            'content': '',
            'attachment': _png('top.png'),
        })
        msg = Message.objects.latest('id')
        self.assertIsNone(msg.parent_id)
