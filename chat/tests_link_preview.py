import socket

from django.test import TestCase
from unittest.mock import patch, MagicMock
from channels.testing import WebsocketCommunicator
from channels.db import database_sync_to_async
from django.contrib.auth.models import User

from asgi import application
from .models import Channel
from .test_utils import PresenceTestCase, aclose
from .utils import extract_urls, fetch_opengraph_data


def _ok_response(content_bytes):
    """Build a mock HTTP response that the (SSRF-hardened) fetcher accepts."""
    resp = MagicMock()
    resp.status = 200
    resp.getheader.return_value = None
    chunks = [content_bytes]

    def read(n=-1):
        return chunks.pop(0) if chunks else b''
    resp.read.side_effect = read
    return resp


class LinkPreviewUtilsTests(TestCase):
    def setUp(self):
        real = socket.getaddrinfo

        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == '127.0.0.1':
                return real(host, port, *args, **kwargs)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port or 443))]

        patcher = patch('chat.outbound.socket.getaddrinfo', side_effect=fake_getaddrinfo)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_extract_urls(self):
        text = "Check this out https://example.com and http://google.com"
        urls = extract_urls(text)
        self.assertEqual(len(urls), 2)
        self.assertIn("https://example.com", urls)
        self.assertIn("http://google.com", urls)

    @patch('chat.outbound._PinnedHTTPConnection')
    @patch('chat.outbound._PinnedHTTPSConnection')
    def test_fetch_opengraph_data_success(self, mock_https, mock_http):
        mock_https.return_value.getresponse.return_value = _ok_response(
            b'<html><head><meta property="og:title" content="Example Domain">'
            b'<meta property="og:description" content="This domain is for use in illustrative examples.">'
            b'<meta property="og:image" content="https://example.com/image.png">'
            b'<meta property="og:site_name" content="Example"></head></html>'
        )

        data = fetch_opengraph_data("https://example.com")

        self.assertEqual(data['title'], "Example Domain")
        self.assertEqual(data['description'], "This domain is for use in illustrative examples.")
        self.assertEqual(data['image_url'], "https://example.com/image.png")
        mock_http.assert_not_called()

    @patch('chat.outbound._PinnedHTTPSConnection')
    def test_fetch_opengraph_data_no_meta(self, mock_https):
        mock_https.return_value.getresponse.return_value = _ok_response(
            b"<html><title>Just Title</title></html>")

        data = fetch_opengraph_data("https://example.com")

        self.assertEqual(data['title'], "Just Title")
        self.assertIsNone(data['description'])

    def test_fetch_opengraph_data_rejects_private_host(self):
        # SSRF gate: an internal URL must never be fetched.
        with patch('chat.outbound._PinnedHTTPConnection') as mock_conn:
            self.assertIsNone(fetch_opengraph_data("http://127.0.0.1/admin"))
            mock_conn.assert_not_called()


class LinkPreviewBroadcastTests(PresenceTestCase):
    """A fetched link preview must be delivered to clients over the socket
    (regression: the message_updated handler used to KeyError on these events)."""

    async def test_link_preview_broadcast(self):
        user = await database_sync_to_async(User.objects.create_user)(
            username='lp', password='pw'  # pragma: allowlist secret
        )
        channel = await database_sync_to_async(Channel.objects.create)(name='general')

        communicator = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        communicator.scope['user'] = user
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        preview = {
            'url': 'https://example.com', 'title': 'Example',
            'description': 'desc', 'image_url': None, 'site_name': 'Example',
        }
        with patch('chat.consumers.fetch_opengraph_data', return_value=preview):
            await communicator.send_json_to({
                'command': 'new_message', 'message': 'look https://example.com',
            })
            got_preview = False
            for _ in range(6):
                resp = await communicator.receive_json_from(timeout=5)
                if resp.get('type') == 'message_updated' and resp.get('link_preview'):
                    self.assertEqual(resp['link_preview']['title'], 'Example')
                    got_preview = True
                    break
        self.assertTrue(got_preview)
        await aclose(communicator)
