from unittest.mock import patch

from django.test import TestCase, Client


class HealthEndpointTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_healthy_returns_200_json(self):
        resp = self.client.get('/health/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/json')
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['components']['database'], 'ok')
        self.assertEqual(data['components']['redis'], 'ok')
        self.assertIn('version', data)

    def test_no_login_required_and_bypasses_age_gate(self):
        # No session, no age-verification cookie: still served (not redirected).
        resp = Client().get('/health/')
        self.assertEqual(resp.status_code, 200)

    def test_no_trailing_slash_bypasses_age_gate(self):
        # Probes often omit the slash; they should get APPEND_SLASH's
        # redirect to /health/, not a detour to the age gate.
        resp = Client().get('/health')
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp['Location'], '/health/')

    def test_redis_down_reports_503(self):
        with patch('chat.views._redis_lib.Redis') as mock_redis:
            mock_redis.return_value.ping.side_effect = Exception('connection refused')
            resp = self.client.get('/health/')
        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertEqual(data['status'], 'unhealthy')
        self.assertEqual(data['components']['redis'], 'down')
        self.assertEqual(data['components']['database'], 'ok')

    def test_version_from_env(self):
        with patch.dict('os.environ', {'FLACK_VERSION': '1.2.3'}):
            resp = self.client.get('/health/')
        self.assertEqual(resp.json()['version'], '1.2.3')
