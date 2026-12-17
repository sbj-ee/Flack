"""Tests for the private contact list."""
from django.test import TestCase
from django.contrib.auth.models import User
from django.urls import reverse

from .models import Contact


class ContactListTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username='alice', password='pw')
        self.bob = User.objects.create_user(username='bob', password='pw')
        self.client.force_login(self.alice)

    def test_toggle_adds_then_removes_contact(self):
        url = reverse('toggle_contact', args=[self.bob.id])
        self.client.post(url)
        self.assertTrue(Contact.objects.filter(owner=self.alice, contact_user=self.bob).exists())
        # Toggling again removes it.
        self.client.post(url)
        self.assertFalse(Contact.objects.filter(owner=self.alice, contact_user=self.bob).exists())

    def test_cannot_add_self(self):
        self.client.post(reverse('toggle_contact', args=[self.alice.id]))
        self.assertFalse(Contact.objects.filter(owner=self.alice, contact_user=self.alice).exists())

    def test_get_does_not_modify(self):
        self.client.get(reverse('toggle_contact', args=[self.bob.id]))
        self.assertFalse(Contact.objects.filter(owner=self.alice).exists())

    def test_contacts_are_private_to_owner(self):
        Contact.objects.create(owner=self.alice, contact_user=self.bob)
        # Bob sees none of Alice's contacts on his own channel list.
        self.client.force_login(self.bob)
        resp = self.client.get(reverse('channel_list'))
        self.assertEqual(set(resp.context['contact_ids']), set())

    def test_login_required(self):
        self.client.logout()
        resp = self.client.post(reverse('toggle_contact', args=[self.bob.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Contact.objects.filter(contact_user=self.bob).exists())
