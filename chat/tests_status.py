from django.test import TestCase, RequestFactory, Client
from django.urls import reverse
from django.contrib.auth.models import User
from .models import UserStatus
from .views import profile_settings


class UserInfoEndpointTests(TestCase):
    """The hover-card profile endpoint used over usernames."""

    def setUp(self):
        self.client = Client()
        self.alice = User.objects.create(username='alice')
        self.bob = User.objects.create(username='bob', is_superuser=True, is_staff=True)

    def test_requires_login(self):
        resp = self.client.get(reverse('user_info', args=[self.alice.id]))
        self.assertEqual(resp.status_code, 302)

    def test_returns_public_profile(self):
        from datetime import date
        UserStatus.objects.create(
            user=self.bob, is_online=True, status_message='Busy',
            gender='M', birth_date=date(1990, 5, 17),
        )
        self.client.force_login(self.alice)
        resp = self.client.get(reverse('user_info', args=[self.bob.id]))
        self.assertEqual(resp.status_code, 200)
        d = resp.json()
        self.assertEqual(d['username'], 'bob')
        self.assertEqual(d['role'], 'Admin')
        self.assertTrue(d['online'])
        self.assertEqual(d['status_message'], 'Busy')
        # Private fields must not leak to other users (gender and birth date
        # are kept on the profile but never exposed in the hover card).
        for key in ('email', 'city', 'state', 'gender', 'birthday', 'birth_date'):
            self.assertNotIn(key, d)

    def test_no_gender_or_birthday_keys_when_unset(self):
        UserStatus.objects.create(user=self.bob)
        self.client.force_login(self.alice)
        d = self.client.get(reverse('user_info', args=[self.bob.id])).json()
        self.assertNotIn('gender', d)
        self.assertNotIn('birthday', d)

    def test_missing_user_404(self):
        self.client.force_login(self.alice)
        resp = self.client.get(reverse('user_info', args=[999999]))
        self.assertEqual(resp.status_code, 404)


class StatusTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='status_user', password='password')
        self.factory = RequestFactory()

    def test_update_status(self):
        # Create status first
        UserStatus.objects.create(user=self.user)
        
        
        request = self.factory.post('/profile/', {
            'status_emoji': '🌴',
            'status_message': 'On Vacation'
        })
        request.user = self.user
        from django.contrib.messages.storage.fallback import FallbackStorage
        setattr(request, 'session', 'session')
        messages = FallbackStorage(request)
        setattr(request, '_messages', messages)
        
        response = profile_settings(request)
        
        self.assertEqual(response.status_code, 302) # Redirects on success
        
        self.user.status.refresh_from_db()
        self.assertEqual(self.user.status.status_emoji, '🌴')
        self.assertEqual(self.user.status.status_message, 'On Vacation')

    def test_default_theme_is_agua(self):
        status = UserStatus.objects.create(user=self.user)
        self.assertEqual(status.theme, 'agua')

    def test_change_theme(self):
        UserStatus.objects.create(user=self.user)

        request = self.factory.post('/profile/', {'theme': 'groovy'})
        request.user = self.user
        from django.contrib.messages.storage.fallback import FallbackStorage
        setattr(request, 'session', 'session')
        setattr(request, '_messages', FallbackStorage(request))

        response = profile_settings(request)

        self.assertEqual(response.status_code, 302)
        self.user.status.refresh_from_db()
        self.assertEqual(self.user.status.theme, 'groovy')

    def test_invalid_theme_rejected(self):
        UserStatus.objects.create(user=self.user)

        request = self.factory.post('/profile/', {'theme': 'neon'})
        request.user = self.user
        from django.contrib.messages.storage.fallback import FallbackStorage
        setattr(request, 'session', 'session')
        setattr(request, '_messages', FallbackStorage(request))

        # Invalid choice fails validation; the form re-renders (200) and the
        # theme stays at its default.
        response = profile_settings(request)

        self.assertEqual(response.status_code, 200)
        self.user.status.refresh_from_db()
        self.assertEqual(self.user.status.theme, 'agua')
