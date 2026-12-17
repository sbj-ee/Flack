# Test data

`GeoIP2-City-Test.mmdb` is MaxMind's publicly published GeoIP2 test database,
from https://github.com/maxmind/MaxMind-DB/tree/main/test-data. It contains a
handful of well-known test IPs with fixed coordinates and is used **only** by the
geofence blocking tests (`chat/tests_geofence_live.py`). It is not a real
geolocation database — production uses a licensed GeoLite2-City.mmdb.
