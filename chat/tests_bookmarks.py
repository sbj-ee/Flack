from django.test import TestCase, Client
from django.contrib.auth.models import User, Group

from .models import Channel, Message, MessageBookmark


class BookmarkPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='bm_user', password='password')
        self.other = User.objects.create_user(username='bm_other', password='password')
        self.channel = Channel.objects.create(name='bookmarks-ch')
        self.msg = Message.objects.create(channel=self.channel, user=self.other, content='Save me')
        self.client = Client()
        self.client.force_login(self.user)

    def test_chat_room_marks_bookmarked_messages(self):
        self.channel.members.add(self.user)
        MessageBookmark.objects.create(user=self.user, message=self.msg)
        resp = self.client.get(f'/chat/{self.channel.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.msg.id, resp.context['bookmarked_ids'])
        # The button reflects the saved state.
        self.assertContains(resp, 'Remove Bookmark')

    def test_bookmarks_page_lists_saved_messages(self):
        MessageBookmark.objects.create(user=self.user, message=self.msg)
        resp = self.client.get('/bookmarks/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['bookmarks']), 1)
        self.assertContains(resp, 'Save me')
        self.assertContains(resp, f'#message-{self.msg.id}')

    def test_bookmarks_page_only_shows_own(self):
        MessageBookmark.objects.create(user=self.other, message=self.msg)
        resp = self.client.get('/bookmarks/')
        self.assertEqual(len(resp.context['bookmarks']), 0)

    def test_bookmarks_page_hides_inaccessible_channels(self):
        # A bookmark in a group channel the user can't reach is filtered out.
        group = Group.objects.create(name='Secret')
        private_ch = Channel.objects.create(name='secret-ch', group=group)
        secret_msg = Message.objects.create(channel=private_ch, user=self.other, content='hidden')
        MessageBookmark.objects.create(user=self.user, message=secret_msg)
        resp = self.client.get('/bookmarks/')
        self.assertEqual(len(resp.context['bookmarks']), 0)

    def test_bookmarks_page_requires_login(self):
        self.client.logout()
        resp = self.client.get('/bookmarks/')
        # Anonymous users are redirected away (login / age-gate), never served the page.
        self.assertEqual(resp.status_code, 302)
