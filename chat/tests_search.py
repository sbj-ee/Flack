
from django.test import TestCase, Client
from django.contrib.auth.models import User
from chat.models import Channel, Message, FileAttachment
from django.utils import timezone
import datetime

class AdvancedSearchTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user1 = User.objects.create_user(username='alice', password='password')
        self.user2 = User.objects.create_user(username='bob', password='password')
        self.client.force_login(self.user1)
        
        self.channel1 = Channel.objects.create(name='general')
        self.channel1.members.add(self.user1, self.user2)
        
        self.channel2 = Channel.objects.create(name='random')
        self.channel2.members.add(self.user1)

        # Create some messages
        # Message 1: Alice in general
        self.msg1 = Message.objects.create(
            channel=self.channel1,
            user=self.user1,
            content="Hello world from Alice"
        )
        self.msg1.timestamp = timezone.now() - datetime.timedelta(days=10)
        self.msg1.save()

        # Message 2: Bob in general
        self.msg2 = Message.objects.create(
            channel=self.channel1,
            user=self.user2,
            content="Hello world from Bob"
        )
        self.msg2.timestamp = timezone.now() - datetime.timedelta(days=5)
        self.msg2.save()

        # Message 3: Alice in random
        self.msg3 = Message.objects.create(
            channel=self.channel2,
            user=self.user1,
            content="Random distinct message http://google.com"
        )
        self.msg3.timestamp = timezone.now() - datetime.timedelta(hours=1)
        self.msg3.save()
        
    def test_basic_search(self):
        response = self.client.get('/search/', {'q': 'Hello'})
        self.assertIn(self.msg1, response.context['results'])
        self.assertIn(self.msg2, response.context['results'])
        self.assertNotIn(self.msg3, response.context['results'])

    def test_from_filter(self):
        response = self.client.get('/search/', {'q': 'Hello from:alice'})
        self.assertIn(self.msg1, response.context['results'])
        self.assertNotIn(self.msg2, response.context['results'])

    def test_in_filter(self):
        response = self.client.get('/search/', {'q': 'in:general'})
        self.assertIn(self.msg1, response.context['results'])
        self.assertIn(self.msg2, response.context['results'])
        self.assertNotIn(self.msg3, response.context['results'])
        
        # Test with hash
        response = self.client.get('/search/', {'q': 'in:#random'})
        self.assertIn(self.msg3, response.context['results'])
        self.assertNotIn(self.msg1, response.context['results'])

    def test_has_link_filter(self):
        response = self.client.get('/search/', {'q': 'has:link'})
        self.assertIn(self.msg3, response.context['results'])
        self.assertNotIn(self.msg1, response.context['results'])

    def test_after_date_filter(self):
        # 7 days ago
        date_str = (timezone.now() - datetime.timedelta(days=7)).strftime('%Y-%m-%d')
        response = self.client.get('/search/', {'q': f'after:{date_str}'})

        # Msg1 is 10 days old (should allow exclude)
        # Msg2 is 5 days old (should include)
        self.assertIn(self.msg2, response.context['results'])
        self.assertNotIn(self.msg1, response.context['results'])

    def test_results_are_highlighted(self):
        response = self.client.get('/search/', {'q': 'Hello'})
        self.assertEqual(response.context['terms'], 'Hello')
        # The matched term is wrapped in <mark> in the rendered HTML.
        self.assertContains(response, '<mark>Hello</mark>')

    def test_total_count_in_context(self):
        response = self.client.get('/search/', {'q': 'Hello'})
        self.assertEqual(response.context['total'], 2)


class SearchTermsTests(TestCase):
    def test_strips_operators(self):
        from chat.search import search_terms
        self.assertEqual(
            search_terms('hello world from:alice in:#general after:2024-01-01 has:link'),
            'hello world',
        )

    def test_plain_query_unchanged(self):
        from chat.search import search_terms
        self.assertEqual(search_terms('just text'), 'just text')


class HighlightFilterTests(TestCase):
    def test_wraps_term_case_insensitively(self):
        from chat.templatetags.chat_extras import highlight
        out = highlight('Hello HELLO hello', 'hello')
        self.assertEqual(out.count('<mark>'), 3)

    def test_escapes_html(self):
        from chat.templatetags.chat_extras import highlight
        out = highlight('<script>alert(1)</script> hi', 'hi')
        self.assertNotIn('<script>', out)
        self.assertIn('&lt;script&gt;', out)
        self.assertIn('<mark>hi</mark>', out)

    def test_empty_term_returns_escaped_text(self):
        from chat.templatetags.chat_extras import highlight
        out = highlight('a & b', '')
        self.assertEqual(str(out), 'a &amp; b')
        self.assertNotIn('<mark>', out)


class SearchPaginationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='pager', password='password')
        self.client = Client()
        self.client.force_login(self.user)
        self.channel = Channel.objects.create(name='paging')
        self.channel.members.add(self.user)
        for i in range(25):
            Message.objects.create(channel=self.channel, user=self.user,
                                    content=f'needle message {i}')

    def test_pages_split_results(self):
        r1 = self.client.get('/search/', {'q': 'needle'})
        self.assertEqual(r1.context['total'], 25)
        self.assertEqual(r1.context['results'].paginator.num_pages, 2)
        self.assertEqual(len(r1.context['results']), 20)
        r2 = self.client.get('/search/', {'q': 'needle', 'page': 2})
        self.assertEqual(len(r2.context['results']), 5)

    def test_out_of_range_page_clamps(self):
        r = self.client.get('/search/', {'q': 'needle', 'page': 999})
        self.assertEqual(r.context['results'].number, 2)  # last page
