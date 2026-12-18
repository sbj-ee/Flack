# Flack 💬

Flack is a real-time chat application built with Django and Django Channels, featuring a modern dark-mode interface and instant messaging capabilities.

**Current version: v0.7.0.** The version comes from the [`VERSION`](VERSION) file (`settings.APP_VERSION`, which `FLACK_VERSION` can override). It is shown at the top-right inside the card on every page and returned by the `/health/` endpoint.

## ✨ Features

- **Real-time Messaging**: Powered by WebSockets and Redis for instant communication.
- **Rich Text Editing**: Markdown (bold, italic, lists, code blocks) with a formatting toolbar (bold/italic/strikethrough/code/link) and `Ctrl/Cmd+B/I` shortcuts — in both the main composer and thread replies.
- **File Sharing**: Securely share files/images with built-in type validation. Uploaded files are only served to logged-in users who can access the channel (see [Security & Privacy](#-security--privacy)).
- **Direct Messages**: Private 1-on-1 conversations with real-time user presence indicators.
- **Threaded Replies**: Organize discussions with message threads, including file/image attachments and the formatting toolbar.
- **Message Reactions**: Express yourself with emoji reactions.
- **Message Edits & Deletion**: Correct or remove your messages (Admins can edit/delete any message).
- **Admin Powers**: Superusers can manage all channels and edit/delete any content.
- **Message Pinning**: Moderators pin important messages, which stay in a sticky zone at the top of the channel; click again to unpin.
- **Infinite History**: Channels load the most recent messages and lazy-load older ones as you scroll up.
- **User Profiles**: Custom avatars, status message/emoji, gender, timezone, and theme — managed from Profile Settings (opened by clicking your header avatar).
- **Selectable Themes**: Switch the entire UI between **Agua** (cool blue glassmorphism), **Groovy** (a 70s burnt-orange/brown/gold palette), and **Chili Pepper** (a pepper-ripening green/yellow/orange/red palette on a dark roasted base) from Profile Settings, with instant live preview.
- **Hover Profile Cards**: Hover any username in a channel, DM, thread, or the sidebar to see a quick profile card — avatar, role, online status, status message, and member-since.
- **Advanced Search**: Filter messages by user (`from:user`), channel (`in:channel`), date (`after:date`), or type (`has:link`).
- **Syntax Highlighting**: Automatic coloring for code blocks in Markdown messages.
- **Mentions & Notifications**: @mention users (with an autocomplete dropdown) to notify them; receive cross-channel alerts as in-app toasts and desktop notifications, an optional notification sound (toggle in Profile Settings), and an unread count in the browser tab title while the tab is backgrounded.
- **Installable App (PWA)**: Flack ships a web app manifest (`/manifest.webmanifest`), rocket app icons, and a root-scope service worker (`/sw.js`), so it installs to the home screen or dock on iOS, Android, macOS, and Linux. The service worker shows a simple offline page when the network is down and never caches private pages, `/media/`, or `/api/` responses.
- **Push Notifications**: Turn on push per device under **Profile Settings ▸ Push Notifications** to get DMs, @mentions, and new channel messages even when Flack is closed. Push follows the same rules as in-app alerts (channel access, mute, Do-Not-Disturb, never your own messages) and is sent in the background so it never slows chat delivery. On iPhone/iPad, add Flack to the Home Screen first, then enable push from the installed app. Requires a server VAPID keypair (see [Configuration](#️-configuration)); without one, Flack runs normally and the toggle shows push as not configured.
- **Mute & Do-Not-Disturb**: Mute notifications for a specific channel, or switch on Do-Not-Disturb to silence everything.
- **Unread Divider**: A "New messages" line marks where you left off, and the view jumps there on open.
- **Live Unread Badges**: The channel list shows an unread count badge on each channel and DM. Inside a room, the **Back to Channels** button shows how many unread messages are waiting in your other channels. Both update live over the WebSocket (`channel_activity` event) without a reload. Muted channels show no badge and are left out of the totals, and the server only sends activity for channels you can access.
- **App Version**: Every page shows the app version (e.g. `v0.7.0`) at the top-right inside the card. `/health/` reports it as JSON.
- **Multiple Channels**: Create and join different chat rooms.
- **Group Access Control**: Restrict channels to specific user groups (managed by admins); only members of a group can access — or assign a new channel to — that group.
- **Group Access Requests**: Users can request to join a group; admins are notified in real time and review pending requests in the dashboard, approving (one click adds the member) or denying — with the requester notified of the outcome.
- **Self-Healing Presence**: Accurate Online/Offline status — connections heartbeat and a background reaper expires dropped ones, so a closed laptop or lost network resolves to offline instead of lingering "online".
- **Abuse Protection**: Per-message length cap and per-user rate limiting enforced on both the WebSocket and HTTP send paths.
- **Responsive Layout**: Works on phones — full-screen thread panel, full-bleed app layout, and viewport-aware modals/pickers.
- **Admin Dashboard**: Superuser interface to manage users, groups and bans — with each user's last login, gender, and group membership shown, sortable by last login, and paginated with a selectable page size.
- **Age-Gated Access (21+)**: One-time age acknowledgment on site entry, with birth-date verification, gender, and location (city/state) capture at registration.
- **Hardened Real-Time Layer**: WebSocket connections enforce per-channel access control and Origin validation; server-side link previews are SSRF-protected.
- **IP Geofence**: Optionally restrict connections (HTTP + WebSocket) to within a configurable radius of one or more locations, managed from the admin dashboard. The local LAN is always allowed, with per-user overrides and an IP/CIDR allowlist.
- **Private Contacts**: Save a personal, private contact list of other users — with a searchable "New Message" picker.
- **Slash Commands**: `/help`, `/me`, `/shrug`, `/roll`, `/flip`, `/poll`, `/status`, `/schedule` & `/scheduled`, `/tableflip`, `/clear`, and more — with a `/` autocomplete dropdown.
- **Account Security**: Password policy (8+ chars, letters, numbers, special character) enforced at registration, admin user creation, admin reset, and password change; self-service password change from Profile Settings; IP-based login lockout after repeated failures; and a per-IP registration throttle keyed on the trusted client IP.
- **Clear Password Feedback**: Password forms (registration, admin **Create New User**, admin password reset, and change password) show the password requirements as a live checklist that marks each rule as you type. If a password is rejected, a high-contrast inline alert lists the exact unmet requirements, the password field is highlighted, and your other entries are kept so you can try a different password right away.
- **Closed Registration by Default**: Public self-registration is off unless an admin enables `registration_enabled` in `app_settings.json`. Admins add users from the dashboard.
- **Scheduled Messages & Bookmarks**: Queue messages for later delivery (APScheduler), and bookmark any message with the 🔖 button (shown on every message) to find it later on a dedicated **Bookmarks** page.
- **Copy Message Link**: Grab a permalink to any message with the 🔗 button; the link deep-jumps straight to that message when opened.
- **Message Timestamps**: Every message shows a compact time (with the full date on hover), rendered in your chosen timezone, and "Today / Yesterday / <date>" dividers break up the stream by day.
- **Runtime Feature Toggles**: `app_settings.json` controls switches like the age gate and geofence without a restart.
- **Audit Logging**: User/security events (registration, 21+ ack, logins, admin actions) are logged to a rotating file.

## 📸 Interface Overview

> Screenshots were taken before the unread badges, password checklist, and version label were added, so those details won't appear in them.

### Login Screen
The entry point to Flack features a sleek, glassmorphism card design set against a dynamic abstract background.


### Channel List & Navigation
A clean sidebar lists your public channels and private Direct Messages. Real-time online status indicators (green dots) show which DM contacts are currently active.

![Channel List](screenshots/channel_list.png)

### Sidebar Search
Instantly filter channels and DMs as you type. The search bar provides real-time client-side filtering for quick navigation, and pressing Enter performs a full message search across all channels.

![Sidebar Search](screenshots/sidebar_search.png)

### Chat Room Interface
The core messaging experience features a modern dark-mode interface with:
- Rich text input with Markdown support
- Message actions (React, Reply, Copy link, Bookmark, Pin, Edit, Delete)
- Real-time typing indicators
- File attachments and image previews
- User mentions and notifications

See the [User Presence](#user-presence-indicators) and [Selectable Themes](#selectable-themes) screenshots below for the chat room.

### Threaded Conversations
Keep discussions organized with threaded replies. Click "Reply in Thread" on any message to open a sidebar showing all replies without losing context of the main conversation.

![Thread Replies](screenshots/thread_reply.png)

### File Sharing
Securely share files and images with built-in type validation. Support for drag-and-drop, copy-paste, and upload button. Images are displayed inline with previews, while other files show as downloadable attachments.

![File Upload](screenshots/file_upload.png)

### Message Search Results
Find any message across all your accessible channels with full-text search. Results show the message content, author, channel, and timestamp.

![Search Results](screenshots/search_results.png)

### User Presence Indicators
See who's online in real-time with presence indicators in Direct Messages and throughout the interface.

![User Presence](screenshots/user_presence.png)

### Hover Profile Cards
Hover any username — in a channel, DM, thread, or the sidebar — to reveal a quick profile card with the user's avatar, role, online status, status message, and member-since date. (Gender and birth date stay private.)


### Selectable Themes
Pick the look of the whole app from Profile Settings. The default **Agua** theme is a cool-blue glassmorphism design; **Groovy** is a retro 70s palette of burnt orange, brown, and mustard yellow; **Chili Pepper** is a pepper-ripening palette of green, yellow, orange, and red over a dark roasted base. Selecting a theme previews it instantly before you save.

![Groovy Theme](screenshots/theme_groovy.png)

### Admin Dashboard
Superusers get a management console for users, groups, channels, and the geofence. Each user card shows their last login, gender, and groups; the list is sorted by last login and paginated with a selectable page size.

![Admin Dashboard](screenshots/admin_dashboard.png)

### Outgoing Webhooks

Admins can configure **Outgoing Webhooks** in the Admin Dashboard (`/custom_admin/`). Each enabled webhook receives an HTTP `POST` with a JSON body when a new message:

- **mentions** a user (`@username`) and *On mention* is enabled, or
- is sent in a **direct message** with a user and *On DM* is enabled.

Fields:

- **Name**: a label for the webhook.
- **URL**: an `http://` or `https://` endpoint, e.g. `https://hooks.example.com/flack`.
- **Secret** (optional): when set, every delivery carries an `X-Hub-Signature-256` header. The secret is never displayed again after saving; the list only shows *Signed* or *None*.
- **Target usernames** (optional): comma-separated usernames to watch, e.g. `bot, assistant`, matched case-insensitively. Leave blank to match any user.
- **Enabled**, **On mention**, **On DM**: toggles. Existing webhooks can be enabled/disabled or deleted from the same section.

The sender is never counted as a target, so a user mentioning themselves, or writing in a DM where they are the only matching target, does not trigger a webhook.

Example payload:

```json
{
  "event": "mention",
  "timestamp": "2026-01-31T20:00:00Z",
  "sender": "alice",
  "channel": {"id": 1, "name": "general", "is_dm": false},
  "message": {"id": 42, "body": "hello @bot", "created_at": "2026-01-31T20:00:00Z"},
  "mentioned_usernames": ["bot"]
}
```

`event` is `"dm"` when the DM rule matched, otherwise `"mention"`. Timestamps are ISO-8601 UTC.

Requests are sent with `Content-Type: application/json` and `User-Agent: Flack-Webhook/<version>` from a background thread with a 5 second timeout. Failures are logged and never affect message delivery.

**Verifying the signature.** Compute HMAC-SHA256 over the exact raw request body bytes, keyed with the secret, and compare it in constant time with the header value after the `sha256=` prefix:

```python
import hashlib
import hmac

def verify(secret, raw_body, header_value):
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value or "")
```

## 🔌 JSON API (v1)

Flack has a JSON REST API under `/api/v1/`, described by an OpenAPI 3.1 document at
[`/api/openapi.json`](/api/openapi.json). Interactive docs with a "Try it" feature are at
[`/api/docs`](/api/docs).

### API tokens

Signed-in users create personal API tokens on the **API tokens** page (`/tokens/`, linked
from the channel list and Profile Settings). A token looks like `flk_...`; send it as
`Authorization: Bearer flk_...`. Only a SHA-256 hash of each token is stored, and the raw
token is shown only once, when it is created.

- **Full access** tokens can read and write. **Read-only** tokens can use `GET`/`HEAD` only;
  a write gets `403`.
- A revoked, invalid, or malformed Bearer token gets `401`. A Bearer header takes
  precedence over a session cookie and never falls back to it.
- Bearer requests don't need a CSRF token. Browser-session `POST`/`PATCH`/`DELETE` requests
  must send the CSRF token in the `X-CSRFToken` header.
- Tokens can be revoked on the same page, which lists each token's name, prefix, scope,
  creation time, and last use.

### Endpoints

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/me/` | The authenticated user |
| GET | `/api/v1/users/` | Active users with presence and status (`?q=`, `?limit=`) |
| GET, POST | `/api/v1/channels/` | List visible channels (not DMs) / create a channel |
| GET | `/api/v1/channels/<id>/` | Channel details |
| GET | `/api/v1/channels/<id>/members/` | Channel members |
| GET, POST | `/api/v1/channels/<id>/messages/` | List messages (`?limit=`, `?before=`, `?after=`, `?thread=`) / post a message (optional `parent_id` for a thread reply) |
| GET, PATCH, DELETE | `/api/v1/messages/<id>/` | Get / edit (author only) / delete (author or admin) |
| GET, POST | `/api/v1/dms/` | List your DMs / start or get a DM (`{"user_id": ...}` or `{"username": ...}`) |
| GET | `/api/v1/dms/<id>/`, `/api/v1/dms/<id>/members/` | DM details and participants |
| GET, POST | `/api/v1/dms/<id>/messages/` | List / post DM messages |
| GET | `/api/v1/search/?q=...` | Search messages, limited to channels and DMs you can access |

Access rules are the same as in the web UI: group channels require group membership, and
DMs are visible only to their participants. A channel or message you can't access returns
`404`. Messages posted, edited, or deleted through the API are broadcast to WebSocket
clients; new messages also trigger mention notifications, Web Push, live unread badges,
and outgoing webhooks, just like messages sent over WebSockets.

```bash
# post a message with an API token
curl -X POST https://flack.example.com/api/v1/channels/1/messages/ \
  -H "Authorization: Bearer flk_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{"content": "Hello from the API"}'
```

## 🔒 Security & Privacy

- **Authenticated media**: `/media/` is never served as public static files. [`chat/media_views.py`](chat/media_views.py) requires a login for every file. Attachments are only served to users who can access the message's channel, and unknown or unauthorized files return 404. Path traversal is blocked. Only PNG, JPEG, GIF, and WebP are shown inline; other files download as `application/octet-stream` with `nosniff`. By default Django streams the file (`FileResponse`). Behind nginx, `DJANGO_USE_X_ACCEL_REDIRECT=True` lets nginx deliver it from an internal location after Django authorizes the request.
- **Registration closed by default**: the `registration_enabled` toggle in `app_settings.json` defaults to `false` (see [`app_settings.example.json`](app_settings.example.json)). There is no environment variable for it.
- **CSRF-protected logout**: logout is a POST form with a CSRF token (`LogoutView` only accepts POST).
- **Vendored front-end libraries**: marked, DOMPurify, highlight.js, and emoji-picker-element (including its emoji data) are served from the app itself ([`chat/static/chat/vendor/`](chat/static/chat/vendor/README.md)). There are no CDN script dependencies, so the app works offline or on a tailnet without internet access.
- **Content-Security-Policy**: every response carries a CSP header that allows scripts only from the app itself (`script-src 'self' 'unsafe-inline'`), plus `nosniff`. Override or disable it with `DJANGO_CSP`.
- **Profile privacy**: hover profile cards return only avatar, role, online status, status message, and member-since. Gender and birth date are never exposed to other users.
- **Trusted client IP**: the sign-up throttle, login lockout, and geofence read the client IP through `GEOFENCE_TRUSTED_PROXY_COUNT`. With the default `0`, a spoofed `X-Forwarded-For` header is ignored.
- **Proxy and CSRF settings**: `CSRF_TRUSTED_ORIGINS` lists the HTTPS origins allowed to submit forms. `DJANGO_BEHIND_TLS_PROXY=True` trusts `X-Forwarded-Proto: https` from the TLS proxy. Only enable it when the app port is reachable only through that proxy.
- **Redis**: keep Redis bound to localhost, or set a password with `REDIS_PASSWORD` / `REDIS_URL`.
- **Search scope**: search only returns messages from channels you can access, including after you are removed from a group.

## 🛠 Tech Stack

- **Backend**: Python 3.10+, Django 5.2 LTS
- **WebSockets**: Django Channels 4.3 with the channels-redis layer; `runserver` uses Daphne (dev), and production runs gunicorn as a process manager for uvicorn ASGI workers
- **Database**: SQLite by default; PostgreSQL or MySQL/MariaDB via `DATABASE_URL` (see [`deploy/DATABASE.md`](deploy/DATABASE.md))
- **State/Cache**: Redis with async client (`redis.asyncio`) for Channel Layer and Presence
- **Scheduling**: APScheduler (`django-apscheduler`) for scheduled messages
- **Geo**: `geoip2` (MaxMind GeoLite2) for IP location, `geonamescache` for place-name geocoding
- **Frontend**: Vanilla JavaScript, CSS3, HTML5
- **Frontend libraries** (vendored, see [`chat/static/chat/vendor/`](chat/static/chat/vendor/README.md)): marked 18.4.2 (Markdown), DOMPurify 3.5.1 (sanitization), highlight.js 11.9.0 (code highlighting), emoji-picker-element 1.30.2 with emoji-picker-element-data 1.9.0
- **Version**: v0.7.0 ([`VERSION`](VERSION))
- **Backend libraries**: `requests` + `beautifulsoup4` (link-preview OpenGraph fetching)

## 📋 Prerequisites

- Python 3.10+
- `pip`
- **Redis**: Must be installed and running on default port 6379.

## 🚀 Quick Start

1.  **Clone the repository:**
    ```bash
    git clone <repository_url>
    cd Flack
    ```

2.  **Create and activate a virtual environment:**
    ```bash
    python3 -m venv .venv
    source .venv/bin/activate  # On Windows: .venv\Scripts\activate
    ```

3.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```
    `requirements.txt` is a fully-pinned lock generated from `requirements.in`
    (the loose, hand-edited list). To change a dependency, edit
    `requirements.in` then regenerate: `uv pip compile requirements.in -o
    requirements.txt` and `uv pip sync requirements.txt`.

4.  **Set up the database:**
    ```bash
    python manage.py makemigrations
    python manage.py migrate
    ```

5.  **Create a user:**
    You can create a superuser to access the admin panel and the chat:
    ```bash
    python manage.py createsuperuser
    ```

6.  **Install and Run Redis:**
    
    **macOS (Homebrew):**
    ```bash
    # Install Redis
    brew install redis
    
    # Start Redis as a background service (recommended)
    brew services start redis
    
    # Or run Redis manually
    redis-server
    ```
    
    **Linux:**
    ```bash
    # Ubuntu/Debian
    sudo apt-get install redis-server
    sudo systemctl start redis
    
    # Or run manually
    redis-server
    ```
    
    **Verify Redis is running:**
    ```bash
    redis-cli ping
    # Should return: PONG
    ```

7.  **Run the application:**
    ```bash
    python manage.py runserver
    ```
    Access the app at `http://127.0.0.1:8000/`.

    > On first visit you'll see a **21+ age gate**; confirm to continue (remembered for ~30 days). Registration also requires a birth date (must be 21 or older), gender, and your city/state.

## 🚢 Production Deployment

`runserver` is for development only. Flack is an **ASGI / Django Channels** app — its real-time layer runs over WebSockets, so it must be served by an ASGI server (plain WSGI gunicorn cannot serve WebSockets). The production tier has **two process types**:

| Process | Command | Notes |
| ------- | ------- | ----- |
| **web** | `gunicorn asgi:application -c gunicorn.conf.py` | gunicorn as a process manager for **uvicorn** ASGI workers; scale via `WEB_CONCURRENCY` |
| **scheduler** | `python manage.py run_scheduler` | The presence reaper + scheduled-message dispatcher. **Run exactly one** — never scale past 1, or jobs double-fire. |

The web workers deliberately do **not** start the scheduler (`chat/apps.py`); the single `run_scheduler` process owns it. Scheduled messages are delivered from the database (`dispatch_due_messages`), so the web tier and scheduler can be separate processes.

```bash
# 1. Install (locked deps) + collect static
pip install -r requirements.txt
python manage.py migrate --noinput
python manage.py collectstatic --noinput
# Optional, once per server: VAPID keys for push notifications.
# Paste the printed lines into /etc/flack/flack.env.
python manage.py generate_vapid_keys --subject mailto:admin@example.com

# 2. Run the two tiers (see Procfile, or use the systemd units in deploy/)
gunicorn asgi:application -c gunicorn.conf.py   # web
python manage.py run_scheduler                  # scheduler (exactly one)
```

Required environment in production (see `deploy/flack.env.sample`): set `DJANGO_DEBUG=False`, a real `DJANGO_SECRET_KEY`, and `DJANGO_ALLOWED_HOSTS` (the latter also gates WebSocket origins). Put **nginx** in front to terminate TLS, serve `/static/`, and proxy HTTP + WebSocket upgrades to gunicorn — a ready-to-edit config is in `deploy/nginx.conf.sample`. Uploaded files under `/media/` always go through the app, which checks the login and channel access (behind nginx, set `DJANGO_USE_X_ACCEL_REDIRECT=True` so nginx delivers the bytes). For a tailnet-only install with **tailscale serve** and no nginx, see `deploy/TAILSCALE_SERVE.md`. systemd units for both tiers are in `deploy/`: [`deploy/flack-web.service`](deploy/flack-web.service) and [`deploy/flack-scheduler.service`](deploy/flack-scheduler.service). They read the environment from `/etc/flack/flack.env` (template: [`deploy/flack.env.sample`](deploy/flack.env.sample)). A `Procfile` is included for Procfile-based platforms.

[`restart_app.sh`](restart_app.sh) restarts both tiers. It defaults `DJANGO_DEBUG` to `False` and loads `/etc/flack/flack.env` (or `$FLACK_ENV_FILE`) if present; export `DJANGO_DEBUG=True` explicitly for local development.

| Option | Files | Notes |
| ------ | ----- | ----- |
| Tailnet-only HTTPS | [`deploy/TAILSCALE_SERVE.md`](deploy/TAILSCALE_SERVE.md) | `tailscale serve` terminates HTTPS and proxies to gunicorn on `127.0.0.1:8000`, with no nginx. `/static/` needs its own route when `DEBUG=False`. |
| nginx reverse proxy | [`deploy/nginx.conf.sample`](deploy/nginx.conf.sample) | HTTPS server block, `/static/`, WebSocket upgrade, and an internal `/internal-media/` location for `DJANGO_USE_X_ACCEL_REDIRECT=True`. |

## ⚙️ Configuration

Security-sensitive settings are read from **environment variables**, with safe defaults for local development — no secrets need to be committed to `settings.py`:

| Variable | Default (dev) | Description |
|----------|---------------|-------------|
| `DJANGO_SECRET_KEY` | insecure dev key | Django secret key. **Required** when `DJANGO_DEBUG=False` (the app refuses to start without it). |
| `DJANGO_DEBUG` | `True` | Set to `False` in production. |
| `DJANGO_ALLOWED_HOSTS` | `*` (dev only) | Comma-separated allowed hosts, e.g. `flack.example.com,www.flack.example.com`. Also governs WebSocket Origin validation. |
| `GEOFENCE_DB_PATH` | `geoip/GeoLite2-City.mmdb` | Path to the MaxMind GeoLite2-City database used by the geofence. |
| `GEOFENCE_TRUSTED_PROXY_COUNT` | `0` | Number of trusted reverse proxies (controls how the client IP is read from `X-Forwarded-For`). |
| `DJANGO_SSL_REDIRECT` | `False` | When `DEBUG=False`, redirect HTTP→HTTPS. Enable once TLS termination is wired up. |
| `DJANGO_BEHIND_TLS_PROXY` | `False` | Trust `X-Forwarded-Proto: https` from your TLS-terminating proxy (tailscale serve, nginx). Only with gunicorn bound to localhost. |
| `CSRF_TRUSTED_ORIGINS` | (none) | Comma-separated origins trusted for CSRF, e.g. `https://flack.example.ts.net`. |
| `DJANGO_USE_X_ACCEL_REDIRECT` | `False` | Behind nginx: authorize `/media/` in Django and let nginx send the file (`DJANGO_MEDIA_ACCEL_PREFIX`, default `/internal-media`). Off = Django streams the file. |
| `DJANGO_CSP` | built-in policy | Override the Content-Security-Policy header (empty value disables it). |
| `REDIS_URL` / `REDIS_PASSWORD` | (none) | Redis with a password; `REDIS_URL` overrides `REDIS_HOST`/`REDIS_PORT`/`REDIS_DB`. |
| `DATABASE_URL` | (unset) | Database connection URL. Unset = SQLite at `db.sqlite3`. Also accepts `sqlite:///...`, `postgres://...` / `postgresql://...`, and `mysql://...`. See [`deploy/DATABASE.md`](deploy/DATABASE.md). |
| `FLACK_DB_CONN_MAX_AGE` | `0` SQLite, `60` otherwise | Seconds to keep database connections open (`-1` = indefinitely). |
| `FLACK_DB_CONN_HEALTH_CHECKS` | `True` | Check reused database connections and reconnect if dropped. |
| `FLACK_VAPID_PUBLIC_KEY` / `FLACK_VAPID_PRIVATE_KEY` | (none) | VAPID keypair for push notifications, from `python manage.py generate_vapid_keys`. Push is off while either is unset. Never commit the private key. |
| `FLACK_VAPID_SUBJECT` | `mailto:admin@example.com` | Contact URI sent to push services (`mailto:` or `https:`). |
| `FLACK_PUSH_MAX_WORKERS` | `4` | Size of the background thread pool that sends push requests. |

When `DJANGO_DEBUG=False`, secure cookies (`SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`), HSTS, and content-type nosniff are enabled automatically.

Example production configuration:
```bash
export DJANGO_DEBUG=False
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(50))')"
export DJANGO_ALLOWED_HOSTS="flack.example.com,www.flack.example.com"
```

### Runtime feature toggles (`app_settings.json`)

Feature flags live in `app_settings.json` — a per-deployment, **git-ignored** file
that's edited live (no restart) either by hand or from the admin dashboard. If the
file is absent the built-in defaults are used. Seed it from the tracked template:

```bash
cp app_settings.example.json app_settings.json
```

```json
{ "age_gate_enabled": true, "registration_enabled": false, "geofence_enabled": false }
```

Open self-registration is **off by default**. Set `"registration_enabled": true` to let people sign up, or add users from the admin dashboard / Django admin / `manage.py createsuperuser`. The login page only shows the sign-up link while registration is enabled.

### Geofence setup

The geofence is **off by default**. To use it:

1. Download a MaxMind **GeoLite2-City** database (free account) and place it at
   `geoip/GeoLite2-City.mmdb`, or set `GEOFENCE_DB_PATH` to its location.
2. In the admin dashboard's **Geofence** panel, add a rule (type a place like
   `Madison, WI`, or enter lat/long, plus a radius) and toggle the geofence on.
3. If you run behind reverse proxies, set `GEOFENCE_TRUSTED_PROXY_COUNT` so the real
   client IP is read from `X-Forwarded-For` (default `0` trusts only the direct peer).

Your **local LAN is always allowed**. Grant remote exceptions via the per-user
"Connection Override" (in the user edit modal) or the IP/CIDR allowlist. If the
GeoIP database is missing while enabled, public IPs are allowed (and a warning is
logged) so a misconfiguration can't lock everyone out.

## 🧪 Running Tests

### Quick Test Run

To run the automated test suite:

```bash
python3 manage.py test chat
```

> **Redis is required** for the WebSocket/Channels tests. Start it first (`redis-server`) — without it the real-time tests error on connection.

### Test Coverage

- **Backend Tests**: 553 tests covering models, forms, views, WebSockets, access control (incl. group channel-assignment restrictions and the access-request workflow), the age gate, geofence (incl. real-database blocking via MaxMind's published test DB), contacts, bookmarks, notifications, audit logging, themes, the hover-profile endpoint (no gender/birth date), admin/message pagination, the presence reaper, thread attachments, message length/rate limits, password policy + change, login lockout, registration throttle, channel mute/DND, the unread divider, timezone-aware message timestamps + date dividers, and the security hardening (authenticated media, search after group removal, closed-by-default registration, spoof-proof sign-up throttle, CSP/vendored scripts, proxy/CSRF env settings), live unread badges, password-validation feedback, the app version display, and the PWA manifest/service worker plus Web Push subscriptions and delivery)
- **Success Rate**: 100% (all tests passing, with Redis running)

## 🔧 Redis Management

### Check Redis Status
```bash
# macOS (Homebrew)
brew services info redis

# Linux
sudo systemctl status redis
```

### Start/Stop/Restart Redis
```bash
# macOS (Homebrew)
brew services start redis
brew services stop redis
brew services restart redis

# Linux
sudo systemctl start redis
sudo systemctl stop redis
sudo systemctl restart redis
```

### Connect to Redis CLI
```bash
redis-cli

# Test connection
redis-cli ping  # Should return PONG

# View all keys
redis-cli KEYS '*'

# Monitor Redis commands in real-time
redis-cli MONITOR
```

### Troubleshooting
If you see "Redis not connected" warnings:
1. Verify Redis is running: `redis-cli ping`
2. Check Redis is on default port 6379: `redis-cli -p 6379 ping`
3. View Redis logs:
   - macOS: `tail -f /usr/local/var/log/redis.log`
   - Linux: `sudo journalctl -u redis -f`

## 📦 Production Notes

- **Channel Layer**: Uses `RedisChannelLayer`. Ensure your `CHANNEL_LAYERS` setting points to your production Redis instance.
- **Security**: Set `DJANGO_DEBUG=False`, provide a strong `DJANGO_SECRET_KEY`, and configure `DJANGO_ALLOWED_HOSTS` (see [Configuration](#️-configuration)) — all via environment variables. WebSocket Origin validation and host checks derive from `ALLOWED_HOSTS`.
- **Static Files**: Run `python manage.py collectstatic` to gather static assets.

