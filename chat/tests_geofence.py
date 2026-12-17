"""Tests for the IP geofence: core decision logic, HTTP + WebSocket enforcement."""
from unittest import mock

from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from django.test import TestCase, RequestFactory
from django.urls import reverse

from asgi import application
from . import app_settings, geofence
from .middleware import AGE_GATE_COOKIE
from .models import GeofenceRule, GeofenceAllowlist, UserStatus
from .test_utils import PresenceTestCase


def _enable_geofence():
    """Patch app settings so geofence_enabled is True (other keys unchanged)."""
    real = app_settings.get

    def fake(key, default=None):
        if key == 'geofence_enabled':
            return True
        return real(key, default)

    return mock.patch.object(app_settings, 'get', side_effect=fake)


class GeofenceLogicTests(TestCase):
    def test_haversine_known_distance(self):
        # Madison, WI -> Chicago, IL is ~122 miles.
        miles = geofence.haversine_miles(43.0731, -89.4012, 41.8781, -87.6298)
        self.assertAlmostEqual(miles, 122, delta=8)

    def test_lan_always_allowed(self):
        with _enable_geofence():
            for ip in ('127.0.0.1', '192.168.1.50', '10.0.0.4', '172.16.5.5', '::1'):
                self.assertTrue(geofence.is_ip_allowed(ip), ip)

    def test_disabled_allows_everything(self):
        # Default app settings -> geofence disabled.
        self.assertTrue(geofence.is_ip_allowed('8.8.8.8'))

    def test_malformed_ip_blocked_when_enabled(self):
        with _enable_geofence():
            self.assertFalse(geofence.is_ip_allowed('not-an-ip'))

    def test_allowlist_bypasses(self):
        GeofenceRule.objects.create(name='Madison', latitude=43.07, longitude=-89.40, radius_miles=200)
        GeofenceAllowlist.objects.create(cidr='8.8.8.8/32')
        with _enable_geofence():
            self.assertTrue(geofence.is_ip_allowed('8.8.8.8'))

    def test_missing_geoip_db_allows(self):
        # Rules present but no reader (no .mmdb) -> infra failure -> allow.
        GeofenceRule.objects.create(name='Madison', latitude=43.07, longitude=-89.40, radius_miles=200)
        with _enable_geofence(), mock.patch.object(geofence, 'get_reader', return_value=None):
            self.assertTrue(geofence.is_ip_allowed('8.8.8.8'))

    def test_inside_and_outside_radius(self):
        GeofenceRule.objects.create(name='Madison', latitude=43.07, longitude=-89.40, radius_miles=200)
        with _enable_geofence(), mock.patch.object(geofence, 'get_reader', return_value=object()):
            with mock.patch.object(geofence, 'resolve_coords', return_value=(43.1, -89.4)):
                self.assertTrue(geofence.is_ip_allowed('8.8.8.8'))   # inside
            with mock.patch.object(geofence, 'resolve_coords', return_value=(40.71, -74.0)):
                self.assertFalse(geofence.is_ip_allowed('8.8.8.8'))  # NYC, outside
            with mock.patch.object(geofence, 'resolve_coords', return_value=None):
                self.assertFalse(geofence.is_ip_allowed('8.8.8.8'))  # unknown -> fail closed

    def test_user_override_allows(self):
        user = User.objects.create_user(username='vip', password='pw')
        UserStatus.objects.create(user=user, geofence_override=True)
        req = RequestFactory().get('/', REMOTE_ADDR='8.8.8.8')
        req.user = user
        with _enable_geofence(), mock.patch.object(geofence, 'is_ip_allowed', return_value=False):
            self.assertTrue(geofence.is_request_allowed(req))

    def test_proxy_count_extraction(self):
        with self.settings(GEOFENCE_TRUSTED_PROXY_COUNT=1):
            ip = geofence._extract_ip('10.0.0.1', '8.8.8.8, 10.0.0.1')
            self.assertEqual(ip, '10.0.0.1')
        with self.settings(GEOFENCE_TRUSTED_PROXY_COUNT=0):
            self.assertEqual(geofence._extract_ip('10.0.0.1', '8.8.8.8'), '10.0.0.1')


class GeofenceHttpMiddlewareTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='u', password='pw')
        self.client.force_login(self.user)

    def test_blocked_when_outside(self):
        with mock.patch('chat.geofence.is_ip_allowed', return_value=False):
            resp = self.client.get(reverse('channel_list'), REMOTE_ADDR='8.8.8.8')
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, 'Unavailable in Your Region', status_code=403)

    def test_lan_allowed_even_with_active_geofence(self):
        # Geofence enabled with a rule, but a loopback/LAN client still gets through
        # because is_ip_allowed short-circuits the LAN before any GeoIP lookup.
        GeofenceRule.objects.create(name='Madison', latitude=43.07, longitude=-89.40, radius_miles=200)
        with _enable_geofence():
            resp = self.client.get(reverse('channel_list'), REMOTE_ADDR='127.0.0.1')
        self.assertEqual(resp.status_code, 200)

    def test_login_route_exempt(self):
        # Login is exempt from the geofence (so an override user can authenticate).
        # Set the age cookie so the age gate doesn't redirect, isolating geofence behavior.
        self.client.logout()
        self.client.cookies[AGE_GATE_COOKIE] = '1'
        with mock.patch('chat.geofence.is_ip_allowed', return_value=False):
            resp = self.client.get(reverse('login'), REMOTE_ADDR='8.8.8.8')
        self.assertEqual(resp.status_code, 200)

    def test_override_user_allowed(self):
        UserStatus.objects.create(user=self.user, geofence_override=True)
        with mock.patch('chat.geofence.is_ip_allowed', return_value=False):
            resp = self.client.get(reverse('channel_list'), REMOTE_ADDR='8.8.8.8')
        self.assertEqual(resp.status_code, 200)


class GeofenceWebSocketTests(PresenceTestCase):
    async def test_handshake_denied_when_outside(self):
        user = await self._make_user()
        from .models import Channel
        channel = await self._make_channel()
        communicator = WebsocketCommunicator(application, f"ws/chat/{channel.id}/")
        communicator.scope['user'] = user
        with mock.patch('chat.geofence.is_ip_allowed', return_value=False):
            connected, _ = await communicator.connect()
        self.assertFalse(connected)

    @staticmethod
    async def _make_user():
        from channels.db import database_sync_to_async
        return await database_sync_to_async(User.objects.create_user)(username='wsu', password='pw')

    @staticmethod
    async def _make_channel():
        from channels.db import database_sync_to_async
        from .models import Channel
        return await database_sync_to_async(Channel.objects.create)(name='general')
