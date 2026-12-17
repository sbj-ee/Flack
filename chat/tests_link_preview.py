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
    """Build a mock requests response that the (SSRF-hardened) fetcher accepts:
    a non-redirect, streamed body."""
    resp = MagicMock()
    resp.is_redirect = False
    resp.is_permanent_redirect = False
    resp.raise_for_status.return_value = None
    resp.iter_content.return_value = [content_bytes]
    return resp


class LinkPreviewUtilsTests(TestCase):
    def test_extract_urls(self):
        text = "Check this out https://example.com and http://google.com"
        urls = extract_urls(text)
        self.assertEqual(len(urls), 2)
        self.assertIn("https://example.com", urls)
        self.assertIn("http://google.com", urls)

    # _is_safe_preview_url is patched so the unit tests don't make a real DNS
    # call; the SSRF gate itself is exercised separately.
    @patch('chat.utils._is_safe_preview_url', return_value=True)
    @patch('requests.get')
    def test_fetch_opengraph_data_success(self, mock_get, _mock_safe):
        mock_get.return_value = _ok_response(
            b'<html><head><meta property="og:title" content="Example Domain">'
            b'<meta property="og:description" content="This domain is for use in illustrative examples.">'
            b'<meta property="og:image" content="https://example.com/image.png">'
            b'<meta property="og:site_name" content="Example"></head></html>'
        )

        data = fetch_opengraph_data("https://example.com")

        self.assertEqual(data['title'], "Example Domain")
        self.assertEqual(data['description'], "This domain is for use in illustrative examples.")
        self.assertEqual(data['image_url'], "https://example.com/image.png")

    @patch('chat.utils._is_safe_preview_url', return_value=True)
    @patch('requests.get')
    def test_fetch_opengraph_data_no_meta(self, mock_get, _mock_safe):
        mock_get.return_value = _ok_response(b"<html><title>Just Title</title></html>")

        data = fetch_opengraph_data("https://example.com")

        self.assertEqual(data['title'], "Just Title")
        self.assertIsNone(data['description'])

    def test_fetch_opengraph_data_rejects_private_host(self):
        # SSRF gate: an internal URL must never be fetched.
        with patch('requests.get') as mock_get:
            self.assertIsNone(fetch_opengraph_data("http://127.0.0.1/admin"))
            mock_get.assert_not_called()


class LinkPreviewBroadcastTests(PresenceTestCase):
    """A fetched link preview must be delivered to clients over the socket
    (regression: the message_updated handler used to KeyError on these events)."""

    async def test_link_preview_broadcast(self):
        user = await database_sync_to_async(User.objects.create_user)(
            username='lp', password='pw'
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
