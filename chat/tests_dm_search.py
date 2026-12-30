from pathlib import Path

from django.conf import settings
from django.test import TestCase, Client
from django.contrib.auth.models import User


class DmModalSearchTests(TestCase):
    """The 'New Message' modal exposes a client-side user search."""

    def setUp(self):
        self.me = User.objects.create(username='me')
        self.alice = User.objects.create(username='alice')
        self.bob = User.objects.create(username='bob')

    def test_new_message_modal_has_search_and_rows(self):
        c = Client()
        c.force_login(self.me)
        resp = c.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        # Search box and helper plumbing are present.
        self.assertIn('id="dm-search"', html)
        self.assertIn('id="dm-no-results"', html)
        self.assertIn('/static/chat/channel_list.js?v=1', html)
        script = Path(settings.BASE_DIR, 'chat', 'static', 'chat', 'channel_list.js').read_text()
        self.assertIn('function filterDmUsers', script)
        # Each candidate user row carries a lowercase username for filtering.
        self.assertIn('class="dm-user-row"', html)
        self.assertIn('data-username="alice"', html)
        self.assertIn('data-username="bob"', html)
