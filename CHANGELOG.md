# Changelog

All notable changes to this project are documented here. The version lives in the `VERSION` file.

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
