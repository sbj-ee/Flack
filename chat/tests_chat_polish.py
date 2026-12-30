"""Everyday chat polish tests (v0.3.0).

Covers the chat room markup for the drop overlay, attachment preview bar,
lightbox and delete confirmation; upload validation errors; edit/delete
permissions; the (edited) indicator; and live WebSocket broadcasts of edits
and deletes to other clients in the channel.
"""
import io
import json
import os
import re

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from asgi import application

from .middleware import AGE_GATE_COOKIE
from .models import Channel, FileAttachment, Message
from .test_utils import PresenceTestCase, aclose

REPO = settings.BASE_DIR


def _client(user):
    c = Client()
    c.force_login(user)
    c.cookies[AGE_GATE_COOKIE] = '1'
    return c


def _read(*parts):
    with open(os.path.join(REPO, *parts)) as fh:
        return fh.read()


def _png_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (3, 3), 'blue').save(buf, format='PNG')
    return buf.getvalue()


class PolishFixture(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.alice = User.objects.create_user('alice', password='pw')
        self.bob = User.objects.create_user('bob', password='pw')
        self.admin = User.objects.create_superuser('root', '', 'pw')  # pragma: allowlist secret
        self.general = Channel.objects.create(name='general')
        self.msg = Message.objects.create(channel=self.general, user=self.alice, content='hello **world**')


class ChatRoomMarkupTests(PolishFixture):
    def room(self, user=None):
        return _client(user or self.alice).get(reverse('chat_room', args=[self.general.id])).content.decode()

    def test_drop_overlay_markup(self):
        html = self.room()
        self.assertIn('id="drop-overlay"', html)
        self.assertIn('Drop file to attach', html)

    def test_attachment_preview_bar_markup(self):
        html = self.room()
        self.assertIn('id="attachment-preview"', html)
        self.assertIn('id="attachment-preview-remove"', html)
        self.assertIn('aria-label="Remove attachment"', html)
        self.assertIn('id="attachment-error"', html)
        self.assertIn('role="alert"', html)

    def test_lightbox_markup(self):
        html = self.room()
        m = re.search(r'<div id="image-lightbox"[^>]*>', html)
        self.assertIsNotNone(m)
        self.assertIn('role="dialog"', m.group(0))
        self.assertIn('aria-modal="true"', m.group(0))
        self.assertIn('id="lightbox-download"', html)
        self.assertIn('id="lightbox-close"', html)
        self.assertIn('id="lightbox-caption"', html)

    def test_delete_confirmation_markup(self):
        html = self.room()
        m = re.search(r'<div id="delete-dialog"[^>]*>', html)
        self.assertIsNotNone(m)
        self.assertIn('role="alertdialog"', m.group(0))
        self.assertIn('id="delete-confirm"', html)
        self.assertIn('id="delete-cancel"', html)

    def test_image_attachment_has_lightbox_hook(self):
        m = Message.objects.create(channel=self.general, user=self.bob, content='')
        FileAttachment.objects.create(message=m, file=SimpleUploadedFile('pic.png', _png_bytes(), 'image/png'))
        html = self.room()
        self.assertRegex(html, r'<a [^>]*data-lightbox[^>]*data-filename="pic[^"]*\.png"')

    def test_external_js_hooks_and_no_new_inline_handlers(self):
        html = self.room()
        self.assertIn('chat/chat.js?v=36', html)
        self.assertIn('chat/style.css?v=28', html)
        js = _read('chat', 'static', 'chat', 'chat.js')
        for hook in ('window.stageAttachment', "getElementById('drop-overlay')",
                     "getElementById('image-lightbox')", "getElementById('delete-dialog')",
                     'URL.createObjectURL', 'URL.revokeObjectURL'):
            self.assertIn(hook, js)
        # New polish markup carries no inline event handlers.
        polish = html[html.index('id="attachment-preview"'):]
        polish = re.sub(r'<!--.*?-->', '', polish, flags=re.S)
        for chunk in re.findall(r'<(?:div|button|a|p|img|time)[^>]*(?:drop-overlay|attachment-|lightbox|delete-)[^>]*>', polish):
            self.assertNotRegex(chunk, r'\son[a-z]+=')

    def test_version_is_0_4_0(self):
        with open(os.path.join(REPO, 'VERSION')) as fh:
            self.assertEqual(fh.read().strip(), '0.9.0')
        if not os.environ.get('FLACK_VERSION'):
            self.assertEqual(self.client.get('/health/').json()['version'], '0.9.0')


class UploadValidationTests(PolishFixture):
    def post(self, upload, content='caption'):
        return _client(self.bob).post(reverse('send_message'), {
            'channel': self.general.id, 'content': content, 'attachment': upload,
        })

    def test_valid_image_upload(self):
        resp = self.post(SimpleUploadedFile('ok.png', _png_bytes(), 'image/png'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])

    def test_unsupported_type_returns_reason(self):
        resp = self.post(SimpleUploadedFile('bad.exe', b'MZ', 'application/octet-stream'))
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertIn('Unsupported file extension', data['error'])
        self.assertFalse(Message.objects.filter(content='caption').exists())

    def test_too_large_returns_reason(self):
        big = SimpleUploadedFile('big.txt', b'x' * (10 * 1024 * 1024 + 1), 'text/plain')
        resp = self.post(big)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('File too large', resp.json()['error'])

    def test_corrupt_image_returns_reason(self):
        resp = self.post(SimpleUploadedFile('fake.png', b'not an image', 'image/png'))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('corrupt', resp.json()['error'])


class EditButtonVisibilityTests(PolishFixture):
    def test_only_author_sees_edit_button(self):
        author_html = _client(self.alice).get(reverse('chat_room', args=[self.general.id])).content.decode()
        self.assertIn('data-action="edit" data-message-id="%d"' % self.msg.id, author_html)
        for other in (self.bob, self.admin):
            html = _client(other).get(reverse('chat_room', args=[self.general.id])).content.decode()
            self.assertNotIn('data-action="edit" data-message-id="%d"' % self.msg.id, html, other.username)

    def test_author_and_admin_see_delete_button(self):
        for user in (self.alice, self.admin):
            html = _client(user).get(reverse('chat_room', args=[self.general.id])).content.decode()
            self.assertIn('data-action="delete" data-message-id="%d"' % self.msg.id, html)
        html = _client(self.bob).get(reverse('chat_room', args=[self.general.id])).content.decode()
        self.assertNotIn('data-action="delete" data-message-id="%d"' % self.msg.id, html)


async def _connect(user, channel):
    comm = WebsocketCommunicator(application, 'ws/chat/%d/' % channel.id)
    comm.scope['user'] = user
    connected, _ = await comm.connect()
    assert connected
    return comm


async def _drain(comm, timeout=0.4):
    out = []
    while not await comm.receive_nothing(timeout=timeout):
        out.append(json.loads(await comm.receive_from()))
    return out


class EditDeleteLiveTests(PolishFixture):
    async def _edit(self, user, text):
        editor = await _connect(user, self.general)
        watcher = await _connect(self.bob, self.general)
        try:
            await _drain(editor, 0.2)
            await _drain(watcher, 0.2)
            await editor.send_json_to({'command': 'edit_message', 'message_id': self.msg.id, 'message': text})
            return await _drain(editor), await _drain(watcher)
        finally:
            await aclose(editor)
            await aclose(watcher)

    async def test_author_edit_broadcasts_to_other_clients(self):
        _, seen = await self._edit(self.alice, 'hello edited')
        updates = [m for m in seen if m.get('type') == 'message_updated']
        self.assertEqual(len(updates), 1, seen)
        self.assertEqual(updates[0]['message'], 'hello edited')
        self.assertTrue(updates[0]['is_edited'])
        self.assertRegex(updates[0]['edited_at'], r'\+00:00$')
        msg = await database_sync_to_async(Message.objects.get)(id=self.msg.id)
        self.assertEqual(msg.content, 'hello edited')
        self.assertTrue(msg.is_edited)

    async def test_other_user_cannot_edit(self):
        await self._edit(self.bob, 'hijacked')
        msg = await database_sync_to_async(Message.objects.get)(id=self.msg.id)
        self.assertEqual(msg.content, 'hello **world**')
        self.assertFalse(msg.is_edited)

    async def test_superuser_cannot_edit_others_message(self):
        await self._edit(self.admin, 'admin rewrite')
        msg = await database_sync_to_async(Message.objects.get)(id=self.msg.id)
        self.assertEqual(msg.content, 'hello **world**')

    async def _delete(self, user):
        actor = await _connect(user, self.general)
        watcher = await _connect(self.bob, self.general)
        try:
            await _drain(actor, 0.2)
            await _drain(watcher, 0.2)
            await actor.send_json_to({'command': 'delete_message', 'message_id': self.msg.id})
            return await _drain(watcher)
        finally:
            await aclose(actor)
            await aclose(watcher)

    async def test_author_delete_broadcasts(self):
        seen = await self._delete(self.alice)
        deleted = [m for m in seen if m.get('type') == 'message_deleted']
        self.assertEqual([m['id'] for m in deleted], [self.msg.id])
        self.assertFalse(await database_sync_to_async(Message.objects.filter(id=self.msg.id).exists)())

    async def test_admin_delete_broadcasts(self):
        seen = await self._delete(self.admin)
        self.assertEqual([m['id'] for m in seen if m.get('type') == 'message_deleted'], [self.msg.id])

    async def test_other_user_cannot_delete(self):
        seen = await self._delete(self.bob)
        self.assertEqual([m for m in seen if m.get('type') == 'message_deleted'], [])
        self.assertTrue(await database_sync_to_async(Message.objects.filter(id=self.msg.id).exists)())

    def test_edited_indicator_rendered_with_tooltip(self):
        Message.objects.filter(id=self.msg.id).update(is_edited=True)
        html = _client(self.bob).get(reverse('chat_room', args=[self.general.id])).content.decode()
        self.assertRegex(html, r'<span class="edited-tag" title="Edited [^"]+ UTC">\(edited\)</span>')
