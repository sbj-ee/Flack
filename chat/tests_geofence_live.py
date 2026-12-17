"""End-to-end geofence blocking against a REAL MaxMind GeoIP database.

Uses MaxMind's published GeoIP2 test database (chat/testdata/), which maps known
test IPs to fixed coordinates, to exercise the actual geoip2 reader (no mocks).

The fence is centered on Madison, WI (the project's running example). With a
regional radius, the one in-region US test IP is allowed while overseas IPs —
including the London IP that an earlier London-centered fence allowed — are now
blocked, and the LAN is always allowed.

Skips automatically if the test database isn't present.
"""
import os
import unittest
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from . import app_settings, geofence
from .models import GeofenceRule

TEST_DB = os.path.join(os.path.dirname(__file__), 'testdata', 'GeoIP2-City-Test.mmdb')

# Fence center: Madison, WI.
MADISON = (43.0731, -89.4012)
RADIUS_MILES = 700  # Regional fence: covers the central US, excludes Europe/Asia.

# Known test IPs in the MaxMind test DB and their distance from Madison.
US_IP = '149.101.100.1'          # United States (37.751, -97.822)   ~575 mi  -> IN
LONDON_IP = '81.2.69.142'        # London, UK    (51.5142, -0.0931)  ~3900 mi -> OUT
CHANGCHUN_IP = '175.16.199.0'    # Changchun, China                  ~6000 mi -> OUT
SWEDEN_IP = '89.160.20.112'      # Linkoping, Sweden                 ~4300 mi -> OUT


def _enable_geofence():
    real = app_settings.get

    def fake(key, default=None):
        return True if key == 'geofence_enabled' else real(key, default)

    return mock.patch.object(app_settings, 'get', side_effect=fake)


@unittest.skipUnless(os.path.exists(TEST_DB), "GeoIP2 test database not present")
@override_settings(GEOFENCE_DB_PATH=TEST_DB)
class RealGeofenceBlockingTests(TestCase):
    def setUp(self):
        # Reset the cached reader so it opens the test DB, and restore afterward
        # so other tests aren't affected by a leaked open reader.
        self._reset_reader()
        self.addCleanup(self._reset_reader)
        GeofenceRule.objects.create(
            name='Madison', latitude=MADISON[0], longitude=MADISON[1], radius_miles=RADIUS_MILES,
        )

    @staticmethod
    def _reset_reader():
        reader = geofence._reader
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
        geofence._reader = None
        geofence._reader_loaded = False

    def test_real_reader_resolves(self):
        self.assertIsNotNone(geofence.get_reader())
        lat, lon = geofence.resolve_coords(US_IP)
        self.assertAlmostEqual(lat, 37.751, places=2)
        self.assertAlmostEqual(lon, -97.822, places=2)

    def test_is_ip_allowed_blocks_out_of_region(self):
        with _enable_geofence():
            self.assertTrue(geofence.is_ip_allowed(US_IP))          # ~575 mi -> in radius
            self.assertFalse(geofence.is_ip_allowed(LONDON_IP))     # ~3900 mi -> BLOCK
            self.assertFalse(geofence.is_ip_allowed(CHANGCHUN_IP))  # ~6000 mi -> BLOCK
            self.assertFalse(geofence.is_ip_allowed(SWEDEN_IP))     # ~4300 mi -> BLOCK
            self.assertTrue(geofence.is_ip_allowed('127.0.0.1'))    # LAN always

    def test_http_middleware_blocks_out_of_region(self):
        user = User.objects.create_user(username='u', password='pw')
        self.client.force_login(user)
        with _enable_geofence():
            # Overseas client IP (London) -> 403, even though a London-centered
            # fence used to allow it.
            resp = self.client.get('/', REMOTE_ADDR=LONDON_IP)
            self.assertEqual(resp.status_code, 403)
            self.assertContains(resp, 'Unavailable in Your Region', status_code=403)
            # In-region US client IP -> allowed.
            resp = self.client.get('/', REMOTE_ADDR=US_IP)
            self.assertEqual(resp.status_code, 200)
            # LAN -> allowed.
            resp = self.client.get('/', REMOTE_ADDR='127.0.0.1')
            self.assertEqual(resp.status_code, 200)
