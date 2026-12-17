from django.test import TestCase, Client
from django.contrib.auth.models import User

OLD = 'OldPass1!'  # pragma: allowlist secret
NEW = 'NewPass1!'  # pragma: allowlist secret


class ChangePasswordTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(username='cp')
        self.user.set_password(OLD)
        self.user.save()
        self.client = Client()
        self.client.login(username='cp', password=OLD)

    def _post(self, old, p1, p2):
        return self.client.post('/profile/', {
            'form_type': 'password',
            'old_password': old,
            'new_password1': p1,
            'new_password2': p2,
        })

    def test_change_password_success(self):
        resp = self._post(OLD, NEW, NEW)
        self.assertEqual(resp.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW))

    def test_still_authenticated_after_change(self):
        self._post(OLD, NEW, NEW)
        # update_session_auth_hash keeps the session valid.
        self.assertEqual(self.client.get('/profile/').status_code, 200)

    def test_wrong_old_password_rejected(self):
        resp = self._post('WrongOld1!', NEW, NEW)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['open_password_modal'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))

    def test_weak_new_password_rejected(self):
        self._post(OLD, 'weak', 'weak')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))

    def test_mismatched_confirmation_rejected(self):
        self._post(OLD, NEW, 'Different1!')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))

    def test_profile_form_submit_does_not_touch_password(self):
        # A normal profile save (no form_type=password) must not change the password.
        self.client.post('/profile/', {'theme': 'groovy'})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(OLD))
