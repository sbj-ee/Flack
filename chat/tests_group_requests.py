from unittest.mock import patch

from django.test import TestCase, Client
from django.contrib.auth.models import User, Group

from .models import GroupAccessRequest, GroupBan


class GroupRequestTests(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name='Developers')
        self.other = Group.objects.create(name='Designers')
        self.user = User.objects.create(username='requester')
        self.admin = User.objects.create(username='admin', is_superuser=True, is_staff=True)
        self.client = Client()

    def _login(self, u):
        c = Client()
        c.force_login(u)
        return c

    # --- user side ---------------------------------------------------------
    def test_user_can_request_access(self):
        c = self._login(self.user)
        resp = c.post('/groups/request/', {'group': self.group.id, 'message': 'please'})
        self.assertEqual(resp.status_code, 302)
        req = GroupAccessRequest.objects.get(user=self.user, group=self.group)
        self.assertEqual(req.status, 'pending')
        self.assertEqual(req.message, 'please')

    def test_cannot_request_group_already_in(self):
        self.user.groups.add(self.group)
        c = self._login(self.user)
        c.post('/groups/request/', {'group': self.group.id})
        self.assertFalse(GroupAccessRequest.objects.filter(user=self.user, group=self.group).exists())

    def test_cannot_duplicate_pending_request(self):
        GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.user)
        c.post('/groups/request/', {'group': self.group.id})
        self.assertEqual(GroupAccessRequest.objects.filter(user=self.user, group=self.group).count(), 1)

    def test_banned_user_cannot_request(self):
        GroupBan.objects.create(user=self.user, group=self.group)
        c = self._login(self.user)
        c.post('/groups/request/', {'group': self.group.id})
        self.assertFalse(GroupAccessRequest.objects.filter(user=self.user, group=self.group).exists())

    def test_available_groups_excludes_member_pending_banned(self):
        self.user.groups.add(self.group)            # member -> excluded
        banned = Group.objects.create(name='Ops')
        GroupBan.objects.create(user=self.user, group=banned)  # banned -> excluded
        c = self._login(self.user)
        names = {g.name for g in c.get('/groups/request/').context['available_groups']}
        self.assertEqual(names, {'Designers'})

    # --- admin side --------------------------------------------------------
    def test_admin_approve_adds_to_group(self):
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.admin)
        c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'approve'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        self.assertEqual(req.resolved_by, self.admin)
        self.assertTrue(self.user.groups.filter(id=self.group.id).exists())

    def test_admin_deny_does_not_add(self):
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.admin)
        c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'deny'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'denied')
        self.assertFalse(self.user.groups.filter(id=self.group.id).exists())

    def test_approve_respects_ban(self):
        GroupBan.objects.create(user=self.user, group=self.group)
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.admin)
        c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'approve'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')  # not approved
        self.assertFalse(self.user.groups.filter(id=self.group.id).exists())

    def test_non_admin_cannot_resolve(self):
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.user)
        resp = c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'approve'})
        self.assertEqual(resp.status_code, 302)  # redirected away
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')

    # --- notifications -----------------------------------------------------
    def test_new_request_notifies_admins(self):
        c = self._login(self.user)
        with patch('chat.notifications.notify_user') as mock_notify:
            c.post('/groups/request/', {'group': self.group.id})
        notified_ids = {call.args[0] for call in mock_notify.call_args_list}
        self.assertIn(self.admin.id, notified_ids)
        self.assertTrue(any(call.kwargs.get('title') == 'Group Request'
                            for call in mock_notify.call_args_list))

    def test_approve_notifies_requester(self):
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.admin)
        with patch('chat.notifications.notify_user') as mock_notify:
            c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'approve'})
        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.args[0], self.user.id)
        self.assertIn('approved', mock_notify.call_args.kwargs.get('title', '').lower())

    def test_deny_notifies_requester(self):
        req = GroupAccessRequest.objects.create(user=self.user, group=self.group)
        c = self._login(self.admin)
        with patch('chat.notifications.notify_user') as mock_notify:
            c.post('/custom_admin/request_action/', {'request_id': req.id, 'action': 'deny'})
        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.args[0], self.user.id)
        self.assertIn('declined', mock_notify.call_args.kwargs.get('title', '').lower())
