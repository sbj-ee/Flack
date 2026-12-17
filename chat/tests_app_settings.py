"""Tests for runtime app settings (feature toggles) and their wiring."""
import json
import os
import tempfile

from django.test import TestCase, override_settings
from django.urls import reverse

from chat import app_settings


class AppSettingsTests(TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        # Reset the module cache between tests.
        app_settings._cache.update(path=None, mtime=None, data=None)

    def _write(self, data):
        with open(self.path, 'w') as fh:
            json.dump(data, fh)

    def test_defaults_when_file_missing(self):
        with override_settings(APP_SETTINGS_PATH='/no/such/file.json'):
            self.assertTrue(app_settings.get('age_gate_enabled'))
            # Sign-up is closed unless an admin opens it.
            self.assertFalse(app_settings.get('registration_enabled'))

    def test_invalid_json_falls_back_to_defaults(self):
        with open(self.path, 'w') as fh:
            fh.write('{ not valid json')
        with override_settings(APP_SETTINGS_PATH=self.path):
            self.assertTrue(app_settings.get('age_gate_enabled'))

    def test_update_roundtrip(self):
        self._write({'age_gate_enabled': True})
        with override_settings(APP_SETTINGS_PATH=self.path):
            app_settings.set('age_gate_enabled', False)
            self.assertFalse(app_settings.get('age_gate_enabled'))
            with open(self.path) as fh:
                self.assertEqual(json.load(fh)['age_gate_enabled'], False)


class AgeGateToggleTests(TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        app_settings._cache.update(path=None, mtime=None, data=None)

    def _write(self, data):
        with open(self.path, 'w') as fh:
            json.dump(data, fh)

    def test_gate_enabled_redirects(self):
        self._write({'age_gate_enabled': True})
        with override_settings(APP_SETTINGS_PATH=self.path):
            resp = self.client.get(reverse('login'))
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse('age_gate'), resp['Location'])

    def test_gate_disabled_passes_through(self):
        self._write({'age_gate_enabled': False})
        with override_settings(APP_SETTINGS_PATH=self.path):
            resp = self.client.get(reverse('login'))
            self.assertEqual(resp.status_code, 200)

    def test_registration_disabled_blocks(self):
        self._write({'age_gate_enabled': False, 'registration_enabled': False})
        with override_settings(APP_SETTINGS_PATH=self.path):
            resp = self.client.get(reverse('register'))
            self.assertRedirects(resp, reverse('login'))
