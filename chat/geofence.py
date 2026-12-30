"""IP geofence: restrict connections to within a radius of configured locations.

Decision model (see PLAN.md):
  - Enforced at both HTTP and WebSocket.
  - Center/radius rules live in the DB (`GeofenceRule`); `GeofenceAllowlist` holds
    IP/CIDR bypasses.
  - IP -> location via MaxMind GeoLite2 (`geoip2`); place names -> coords via
    geonamescache (admin convenience only).
  - Fail-closed for unknown public IPs, BUT:
      * the local LAN (loopback / private / link-local) is ALWAYS allowed,
      * a missing/broken GeoIP database is treated as an infra error and ALLOWS
        (logs loudly) so a bad deploy can't lock everyone out,
      * a per-user override (`UserStatus.geofence_override`) always allows.
  - Master switch is the `geofence_enabled` app setting (default off).
"""
import ipaddress
import logging
import math
import os
import threading
import time

from django.conf import settings

from . import app_settings

logger = logging.getLogger(__name__)

_EARTH_RADIUS_MILES = 3958.7613

# Lazily-loaded GeoIP reader (None means "unavailable").
_reader = None
_reader_loaded = False


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #
def haversine_miles(lat1, lon1, lat2, lon2):
    """Great-circle distance between two lat/long points, in miles."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * _EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


# --------------------------------------------------------------------------- #
# Client IP extraction
# --------------------------------------------------------------------------- #
def _proxy_count():
    return getattr(settings, 'GEOFENCE_TRUSTED_PROXY_COUNT', 0)


def _extract_ip(remote_addr, xff):
    """Pick the client IP, honoring a configured number of trusted proxies.

    With N trusted reverse proxies the client is the Nth entry from the right of
    X-Forwarded-For; with the default of 0 we trust only the direct peer
    (REMOTE_ADDR / scope client), which cannot be spoofed.
    """
    count = _proxy_count()
    if count > 0 and xff:
        parts = [p.strip() for p in xff.split(',') if p.strip()]
        if len(parts) >= count:
            return parts[-count]
        if parts:
            return parts[0]
    return remote_addr


def client_ip_from_request(request):
    return _extract_ip(
        request.META.get('REMOTE_ADDR', ''),
        request.META.get('HTTP_X_FORWARDED_FOR'),
    )


def client_ip_from_scope(scope):
    xff = None
    for name, value in scope.get('headers', []) or []:
        if name == b'x-forwarded-for':
            xff = value.decode('latin1')
            break
    client = scope.get('client') or (None,)
    return _extract_ip(client[0] or '', xff)


# --------------------------------------------------------------------------- #
# GeoIP resolution
# --------------------------------------------------------------------------- #
def _db_path():
    return getattr(settings, 'GEOFENCE_DB_PATH', '')


def get_reader():
    """Return a cached geoip2 Reader, or None if unavailable (lib or DB missing)."""
    global _reader, _reader_loaded
    if _reader_loaded:
        return _reader
    _reader_loaded = True
    path = _db_path()
    if not path or not os.path.exists(path):
        _reader = None
        return None
    try:
        import geoip2.database
        _reader = geoip2.database.Reader(path)
    except Exception as exc:  # pragma: no cover - depends on optional dep/file
        logger.warning("Could not open GeoIP database %s: %s", path, exc)
        _reader = None
    return _reader


def resolve_coords(ip):
    """Return (lat, lon) for a public IP, or None if it can't be located."""
    reader = get_reader()
    if reader is None:
        return None

    def lookup():
        try:
            resp = reader.city(ip)
        except Exception:
            return None
        lat, lon = resp.location.latitude, resp.location.longitude
        if lat is None or lon is None:
            return None
        return (lat, lon)

    return _cached(('coords', str(ip)), lookup)


# --------------------------------------------------------------------------- #
# Allow / deny decision
# --------------------------------------------------------------------------- #
def _is_lan(addr):
    """Local LAN / loopback / link-local — always allowed."""
    return addr.is_loopback or addr.is_private or addr.is_link_local


# Short-lived per-process cache. Model saves and deletes clear this process's
# cache immediately; other worker processes pick up changes when the TTL expires.
GEOFENCE_CACHE_TTL = 15  # seconds
GEOFENCE_COORDS_CACHE_MAX = 2048

_cache_lock = threading.RLock()
_cache = {}
_cache_generation = 0


def clear_cache():
    global _cache_generation
    with _cache_lock:
        _cache.clear()
        _cache_generation += 1


def _cached(key, loader):
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and now < hit[0]:
            return hit[1]
        generation = _cache_generation
    value = loader()
    with _cache_lock:
        # Don't store a value read before a concurrent invalidation.
        if generation == _cache_generation:
            if len(_cache) >= GEOFENCE_COORDS_CACHE_MAX:
                now = time.monotonic()
                expired = [k for k, (expires, _) in _cache.items() if expires <= now]
                for k in expired:
                    del _cache[k]
                if len(_cache) >= GEOFENCE_COORDS_CACHE_MAX:
                    _cache.clear()
            _cache[key] = (time.monotonic() + GEOFENCE_CACHE_TTL, value)
    return value


def _geofence_changed(sender, **kwargs):
    from django.db import transaction
    clear_cache()
    # Clear again after commit in case another request cached the old rows
    # before the editing transaction committed.
    transaction.on_commit(clear_cache)


def connect_cache_signals():
    from django.db.models.signals import post_delete, post_migrate, post_save
    from .models import GeofenceAllowlist, GeofenceRule
    for model in (GeofenceRule, GeofenceAllowlist):
        post_save.connect(_geofence_changed, sender=model, dispatch_uid=f'geofence-save-{model.__name__}')
        post_delete.connect(_geofence_changed, sender=model, dispatch_uid=f'geofence-delete-{model.__name__}')
    post_migrate.connect(
        lambda **kwargs: clear_cache(), weak=False, dispatch_uid='geofence-post-migrate',
    )


def _load_allowlist():
    from .models import GeofenceAllowlist
    networks = []
    for cidr in GeofenceAllowlist.objects.values_list('cidr', flat=True):
        try:
            networks.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            logger.warning("Invalid geofence allowlist CIDR: %s", cidr)
    return networks


def _in_allowlist(addr):
    return any(addr in network for network in _cached('allowlist', _load_allowlist))


def _enabled_rules():
    from .models import GeofenceRule
    return list(_cached('rules', lambda: tuple(GeofenceRule.objects.filter(enabled=True))))


def is_ip_allowed(ip):
    """Core decision for a raw IP string (no per-user override)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        # Malformed / unknown address: fail closed (unless the gate is off below).
        if not app_settings.get('geofence_enabled', False):
            return True
        logger.warning("Geofence: could not parse client IP %r; blocking.", ip)
        return False

    # 1. Local LAN is always allowed.
    if _is_lan(addr):
        return True

    # 2. Master switch off -> no enforcement.
    if not app_settings.get('geofence_enabled', False):
        return True

    # 3. Explicit allowlist.
    if _in_allowlist(addr):
        return True

    # 4. No enabled rules -> nothing to enforce.
    rules = _enabled_rules()
    if not rules:
        return True

    # 5. Infra failure (no GeoIP DB) -> allow but log loudly (don't lock out).
    if get_reader() is None:
        logger.error(
            "Geofence enabled with rules, but GeoIP database is unavailable; "
            "allowing %s. Configure GEOFENCE_DB_PATH.", ip,
        )
        return True

    # 6. Resolve; unknown public IP -> fail closed.
    coords = resolve_coords(ip)
    if coords is None:
        return False

    # 7. Inside any enabled rule's radius?
    lat, lon = coords
    for rule in rules:
        if haversine_miles(lat, lon, rule.latitude, rule.longitude) <= rule.radius_miles:
            return True
    return False


def _user_has_override(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    try:
        return bool(user.status.geofence_override)
    except Exception:
        return False


def is_request_allowed(request):
    """HTTP decision: per-user override, then IP."""
    if _user_has_override(getattr(request, 'user', None)):
        return True
    return is_ip_allowed(client_ip_from_request(request))


def is_scope_allowed(scope):
    """WebSocket decision (sync; call via database_sync_to_async)."""
    if _user_has_override(scope.get('user')):
        return True
    return is_ip_allowed(client_ip_from_scope(scope))


# --------------------------------------------------------------------------- #
# Place-name geocoding (admin convenience, offline via geonamescache)
# --------------------------------------------------------------------------- #
def geocode_place(query):
    """Best-effort '<city>[, <ST>]' -> (lat, lon, label), or None.

    Uses geonamescache's bundled GeoNames data (offline). For ambiguous names the
    highest-population match wins; an optional 2-letter US state narrows it.
    """
    query = (query or '').strip()
    if not query:
        return None

    state = None
    if ',' in query:
        city_part, state_part = query.rsplit(',', 1)
        city = city_part.strip()
        state = state_part.strip().upper() or None
    else:
        city = query

    try:
        import geonamescache
        gc = geonamescache.GeonamesCache()
        cities = gc.get_cities()
    except Exception as exc:  # pragma: no cover - optional dep
        logger.warning("geonamescache unavailable: %s", exc)
        return None

    city_lower = city.lower()
    best = None
    for c in cities.values():
        if c.get('name', '').lower() != city_lower:
            continue
        if state and (c.get('countrycode') != 'US' or str(c.get('admin1code')).upper() != state):
            continue
        pop = c.get('population', 0) or 0
        if best is None or pop > (best.get('population', 0) or 0):
            best = c

    if best is None:
        return None
    try:
        lat = float(best['latitude'])
        lon = float(best['longitude'])
    except (KeyError, TypeError, ValueError):
        return None
    label = best.get('name', city)
    if best.get('admin1code') and best.get('countrycode') == 'US':
        label = f"{label}, {best['admin1code']}"
    return (lat, lon, label)
