# Changelog

All notable changes to this project are documented here. The version lives in the `VERSION` file.

## 0.9.0

### Added

- Optional expiration for personal API tokens (migration `chat/migrations/0035_apitoken_expires_at.py`).
  Existing tokens and tokens created without an expiration do not expire.
- Rate limit of 120 reads per minute for `/api/v1/`, with a `Retry-After` header.
- Short-lived cache for geofence rules, allowlist entries, and location lookups,
  cleared when an administrator changes the geofence.
- Permissions-Policy response header and an explicit two-week session lifetime.
- Deployment guidance for file permissions and log rotation in `deploy/OPERATIONS.md`.

### Changed

- Login lockout now applies per IP address and username, with a separate cap on
  failed logins per IP address, and also covers the Django admin sign-in page.
- API message search accepts offsets up to 1000 and counts up to 1000 matches
  (`total_capped` indicates additional matches).
- Avatar uploads are limited to 2 MB, saved under random UUID filenames, and
  re-encoded to remove image metadata such as EXIF.

### Security

- Event log entries strip control characters so each event remains on one line.
- Rate-limit counters and their expiration times are updated atomically in Redis.
- Redis connections are retried after a cooldown instead of remaining disabled.
- The age acknowledgment cookie is marked Secure when debug mode is off.
- Responses involving invite links are not cached and do not send referrers to other sites.
- Notification links navigate only to pages on the same site.
- Documentation recommends `ssl-mode=VERIFY_IDENTITY` for remote MySQL/MariaDB connections.

## 0.8.0

### Security

- Web Push subscriptions must use a known browser push service (FCM, Mozilla
  autopush, Apple, or Windows WNS) over HTTPS on port 443, and the host must
  resolve only to public addresses. Stored subscriptions are checked again
  before delivery.
- Outgoing webhook deliveries and link-preview fetches only use http(s) on
  ports 80 and 443, require hosts that resolve only to public addresses, and
  connect to the address that was checked. Webhook deliveries do not follow
  redirects; link-preview redirects are followed manually and each hop is
  checked again. Set FLACK_WEBHOOK_ALLOW_PRIVATE=True to allow webhook
  targets on private or loopback addresses (link-local addresses stay blocked).
- Link-preview image URLs are kept only when they are absolute http(s) URLs,
  and previews show them with an img element instead of a CSS background.
- Command responses, message authors, thread parents, attachments, and new
  direct-message list entries are rendered with DOM APIs and textContent.
- Markdown sanitizing keeps class only for language-* classes on pre and
  code, and sets rel="noopener noreferrer" on links.
- The Bearer-token CSRF exemption applies only to /api/v1/.
- Starting a new direct message requires POST; a GET only opens an existing
  direct message. Muting a channel requires POST.
- Opening a channel checks access before updating the read position.
- WebSocket messages that are not valid JSON objects, or that have missing or
  invalid fields, are ignored.
- Admin user actions validate usernames, block deleting, deactivating, or
  removing the admin role from your own account, show a generic error instead
  of internal exception text, and revoke the user's API tokens when an admin
  resets their password.
- Audit log entries are written for admin user create/delete, password reset,
  group membership and bans, channel jail, invite create/revoke, and webhook
  create/toggle/delete.
- Geofence rules require finite latitude, longitude, and radius values, with
  latitude between -90 and 90, longitude between -180 and 180, and radius
  greater than 0.
- Thread replies sent over HTTP or WebSocket are attached to the top-level
  parent message, matching /api/v1.
- Inline scripts and on* handlers moved to external JavaScript, and
  script-src no longer allows unsafe-inline.

## 0.7.1

### Security

- Validate reaction emoji on the server against the bundled emoji picker data;
  render reactions as text and use a delegated click listener.
- Restrict avatar presets to the five built-in choices in the model, profile form,
  and user information endpoint; reset invalid stored presets to the default
  (migration `chat/migrations/0034_reset_invalid_avatar_presets.py`).
- Build user profile hover cards with DOM APIs.

### Fixed

- Render the chat room's superuser flag as a boolean.
- Restore loading of the API tokens page script and its Copy button.
- URL-encode the search query in admin dashboard pagination links.
- Notify group members when a group-restricted channel is deleted.
- Match mention usernames literally, including punctuation.

## 0.7.0

### Added

- **JSON REST API under `/api/v1/`**: current user, users (with presence and status),
  channels (list, create, details, members), channel messages (list with `limit`,
  `before`, `after`, and `thread`; post, including thread replies), messages (get,
  edit by the author, delete by the author or an admin), direct messages (list,
  start or get, details, participants, messages), and search. All existing channel,
  group, and DM access rules apply; inaccessible channels and messages return `404`.
- **Real-time parity**: messages posted, edited, or deleted through the API are
  broadcast to WebSocket clients. New messages also trigger mention/DM/channel
  notifications, Web Push, live unread badges, and outgoing webhooks, and share the
  per-user send rate limit with the WebSocket and upload paths.
- **Personal API tokens** (`flk_...`) with **Full access** or **Read-only** scope,
  managed on the new **API tokens** page (`/tokens/`). Only a SHA-256 hash is stored;
  the raw token is shown once. Send a token as `Authorization: Bearer flk_...`.
  Read-only tokens get `403` on writes; invalid or revoked tokens get `401`. Bearer
  requests are CSRF-exempt; session-cookie writes still require CSRF. Django Admin
  lists tokens read-only and never shows the hash.
- **OpenAPI 3.1 spec** at `/api/openapi.json`, with `info.version` matching the
  running app version, and a self-contained interactive docs page at `/api/docs`
  (no external CDNs, strict Content-Security-Policy).
- New `chat_apitoken` table (migration `chat/migrations/0032_apitoken.py`).

## 0.6.0

- Generic outgoing webhooks with Admin UI and HMAC signing.
