# Security Remediation Plan

Tracks the security hardening of Flack identified during the code analysis.
Status legend: ✅ done · 🔲 todo · 🔵 optional/hardening.

## ✅ Completed

### 1. WebSocket access control (was: critical)
`ChatConsumer` previously enforced only `is_authenticated`, letting any logged-in
user read/post/edit/react in any channel by guessing its id — bypassing all group
and DM restrictions.

- Added `chat/permissions.py` with `user_can_access_channel(user, channel)` as the
  single source of truth for channel access.
- `ChatConsumer.connect()` now rejects the socket if the user can't access the channel.
- All message mutations (`save_message` parent, `update_message`, `delete_message`,
  `toggle_pin_message`, `toggle_bookmark`, `add_reaction`, `remove_reaction`) are
  scoped to `channel_id=self.channel_id` so a socket can't reach into other channels.
- Refactored `chat_room` and `get_replies` views to use the shared helper.
- Added `chat/tests_ws_access.py` (public allow, group member allow / outsider deny,
  DM member allow / non-member deny, nonexistent channel deny).

### 2. SSRF in link-preview fetcher (was: critical)
`fetch_opengraph_data` fetched arbitrary user URLs server-side.

- `chat/utils.py`: added `_is_safe_preview_url` — http(s) only, host must resolve to
  public IPs (blocks localhost, `169.254.169.254`, Redis, intranet).
- Redirects followed manually and re-validated per hop; response capped at 2 MB.
- Residual: small DNS-rebinding TOCTOU window (documented in code); pin the resolved
  IP onto the socket to fully close it.

### 3. Hardcoded secrets / DEBUG / ALLOWED_HOSTS (was: critical)
`settings.py` shipped `SECRET_KEY='your-secret-key'`, `DEBUG=True`, `ALLOWED_HOSTS=['*']`.

- All three now read from env (`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`).
- Missing `SECRET_KEY` with `DEBUG=False` raises `ImproperlyConfigured`.
- Wildcard hosts and the dev secret fallback only apply when DEBUG is on.

### 4. WebSocket origin validation / CSWSH (was: critical)
- `asgi.py` wraps the websocket stack in `AllowedHostsOriginValidator`.

### ✅ Fixed since analysis
- **HTTP `send_message` access control** — now rejects posting into a channel the user
  can't access (was the HTTP twin of the WebSocket hole), via `user_can_access_channel`.
- **File upload size limit** — `MessageForm` caps attachments at 10 MB.
- **Unhandled `DoesNotExist` → 500s** — `chat_room` and `start_dm` use `get_object_or_404`.
- **`receive()` NameError bug** — `process_link_previews` moved inside the `try`.
- **Production cookie flags** — secure session/CSRF cookies, HSTS, nosniff when `DEBUG=False`.
- **Pin authorization** — pinning restricted to staff/superuser (a moderation action).
- **Mid-session WS access re-check** — mutating WS commands re-verify channel access, so a
  ban/group removal takes effect without a reconnect.
- **Unread-count N+1** — `calculate_unread_counts` now uses a single aggregate query.
- **Search de-duplication** — shared `chat/search.py` used by the view and `/search` command.
- **Repo hygiene** — stopped tracking `.test_server.pid` and `__pycache__/*.pyc`.

## 🔵 Optional hardening (remaining)

- Pin the SSRF-validated IP onto the outbound socket to fully close the DNS-rebinding
  window. **Deferred:** needs a custom requests transport (connect-by-IP while preserving
  Host/SNI); high complexity for marginal gain over the current per-hop re-validation.

## Age gate (21+) — ✅ completed

- `RegistrationForm` (`chat/forms.py`): required birth date + "I am 21+" checkbox;
  rejects under-21 and future dates (`MINIMUM_AGE = 21`).
- `register` view persists `birth_date` to `UserStatus` (model field + migration `0018`).
- `AgeGateMiddleware` (`chat/middleware.py`): one-time 21+ splash (`age_gate.html`) for
  anonymous visitors, remembered via a 30-day cookie; authenticated users skip it.
- Tests: `chat/tests_age_gate.py`.

---

# Geofence for connecting — ✅ IMPLEMENTED

Restrict access so a connecting IP must geolocate within a configured radius of a
configured center (e.g., Madison, WI + 200 miles).

**Status:** built and tested (`chat/tests_geofence.py`, 14 tests). Shipped:
`chat/geofence.py` (core logic + geonamescache geocoding), `GeofenceRule` /
`GeofenceAllowlist` models (migration `0022`), `GeofenceMiddleware` (HTTP 403) +
`GeofenceChannelsMiddleware` (WS handshake deny) in `asgi.py`, admin dashboard panel
(`admin_geofence_action`), and the `geofence_enabled` app setting (default off).
The **local LAN (loopback/private/link-local) is always allowed**; the per-user
override (`UserStatus.geofence_override`) always allows; a missing GeoIP DB allows
(logs loudly); unknown public IPs fail closed.

**Operator setup before enabling:** drop a MaxMind `GeoLite2-City.mmdb` at
`geoip/GeoLite2-City.mmdb` (or set `GEOFENCE_DB_PATH`), add a rule in the admin
dashboard, then toggle the geofence on. Set `GEOFENCE_TRUSTED_PROXY_COUNT` if behind
reverse proxies. Below is the original design for reference.

---

## Locked decisions
- **Enforce at both HTTP and WebSocket.**
- **Config via a DB model + admin UI** (runtime-editable, supports a typed place name).
- **IP→location via MaxMind GeoLite2-City** (local `.mmdb`, `geoip2` lib, no external calls).
- **Fail-closed + allowlist**: unknown/unresolvable IPs are blocked; configured IP/CIDR
  allowlist (and loopback in dev) bypasses. Master kill-switch defaults **off**.

## Components & files
- `chat/geofence.py` (new) — shared logic:
  - `get_client_ip(meta_or_scope)` — honors `GEOFENCE_TRUSTED_PROXY_COUNT` for X-Forwarded-For.
  - `resolve_coords(ip)` — module-cached `geoip2.database.Reader`; returns `(lat, lon)` or `None`.
  - `haversine_miles(lat1, lon1, lat2, lon2)` — distance (no GIS/GEOS dependency).
  - `is_ip_allowed(ip)` — allowlist → True; no enabled rules / kill-switch off → True;
    unresolvable → **False** (fail-closed); within any enabled rule's radius → True.
  - `is_request_allowed(request_or_scope)` — wraps `is_ip_allowed` but first grants access if
    the **authenticated user has the per-user override** (`UserStatus.geofence_override`).
  - Optional decision cache (LRU or Redis, short TTL).
- **Per-user admin override — ✅ implemented (data + admin UI):** `UserStatus.geofence_override`
  (migration `0020`); admins toggle it via the "Connection Override" field in the user-edit modal
  on the admin dashboard. Enforcement still TODO: the HTTP/WS checks must allow an authenticated
  user with this flag regardless of location.
  - **Caveat:** the override is identity-level, so it only applies once the user is authenticated.
    If the geofence blocks anonymous HTTP requests, an overridden user can't reach the login page
    from outside the fence to authenticate. Resolution options to decide at implementation: exempt
    the login/auth routes from the HTTP geofence (rely on the post-login check + WS enforcement), or
    pair the override with an IP allowlist entry. The WebSocket check always has `scope['user']`,
    so the override is fully effective there.
- `chat/models.py` (new models + migration `0019`):
  - `GeofenceRule(name, latitude, longitude, radius_miles, enabled, updated_at)` — allowed if
    inside **any** enabled rule (supports multi-region; disable all = feature off).
  - `GeofenceAllowlist(cidr, note)` — IP/CIDR bypass entries.
- `chat/middleware.py` — add `GeofenceMiddleware` (HTTP): blocked → render `geofence_blocked.html`
  (403). Exempt `/static/`, `/media/`. Place **before** `AgeGateMiddleware`.
- `asgi.py` — add `GeofenceChannelsMiddleware` wrapping the websocket stack; rejects the
  handshake (`websocket.close`) for blocked IPs (reads `scope['client']` + proxy headers).
- Admin dashboard (`custom_admin` view + template) — Geofence panel: list/add/edit rules
  (place name or lat/long + radius + enabled) and manage the allowlist; new
  `admin_geofence_action` view. A typed place name ("Madison, WI") is geocoded to
  coordinates at save via **geonamescache** (offline, bundled GeoNames data — no API/signup);
  manual lat/long entry remains available as a fallback.
- **geonamescache** is for *place-name → coordinates only* (fence center, and optionally the
  registered city/state for display/cross-check). It has **no IP data** — the connecting-IP
  lookup still uses MaxMind GeoLite2.
- `settings.py` — `GEOIP_PATH`, `GEOFENCE_ENABLED` (env kill-switch, default `False`),
  `GEOFENCE_TRUSTED_PROXY_COUNT` (default `0`).
- `requirements.txt` — add `geoip2` (IP→location) and `geonamescache` (place→coords).
  `.gitignore` — add `geoip/*.mmdb` (MaxMind data file not committed).

## Critical considerations
- **X-Forwarded-For spoofing** is the main bypass: if behind a proxy and XFF is trusted
  naively, an attacker spoofs an in-region IP. Trust only `GEOFENCE_TRUSTED_PROXY_COUNT` hops;
  default 0 uses `REMOTE_ADDR`.
- **Admin lockout safety**: loopback/private auto-allowlisted; if the `.mmdb` fails to *load*
  (ops error, not an evasion), log loudly and **allow** rather than lock everyone out — distinct
  from per-IP resolution failure, which fails closed. Plus the env kill-switch and allowlist.
- **Accuracy/limits** (documented, inherent): GeoIP is city-level (~25–50 km — fine for 200 mi);
  VPN/CGNAT cause false blocks; IPv6 supported; refresh GeoLite2 monthly (`geoipupdate`).
- **Privacy/compliance**: geolocating + blocking users has legal implications — flag to owner.

## Testing
- `chat/geofence.py` units: haversine vs known distances; `is_ip_allowed` for
  inside/outside/unknown/allowlisted (monkeypatch `resolve_coords` so no `.mmdb` needed);
  `get_client_ip` with XFF + proxy count.
- HTTP middleware: outside → 403, inside → pass, allowlist bypass, kill-switch off → pass.
- WS middleware: outside → handshake closed, inside → connects (WebsocketCommunicator with
  `scope['client']` set).

## Rollout phases
1. `geofence.py` + models/migration + unit tests (dark, no enforcement).
2. HTTP `GeofenceMiddleware` behind `GEOFENCE_ENABLED` (default off).
3. WS `GeofenceChannelsMiddleware`.
4. Admin UI for rules + allowlist (+ optional geocoding).
5. Docs (MaxMind signup/attribution, `.mmdb` setup + monthly update cron).

## Verifying

```bash
source .venv/bin/activate
python manage.py test chat.tests_ws_access chat.tests_roles chat.tests_age_gate
```
