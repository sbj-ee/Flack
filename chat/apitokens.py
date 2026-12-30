"""Per-user API tokens for /api/v1 (same pattern as TestMgr and Reservations).

Tokens look like ``flk_<43 url-safe chars>``. Only a SHA-256 hash is stored; the
raw token is shown once, right after it is created, and is never logged.
Scope is ``full`` (read and write) or ``read`` (GET/HEAD only).
"""
import hashlib
import hmac
import secrets

from django.utils import timezone

from .models import APIToken

TOKEN_PREFIX = 'flk_'
SCOPES = (APIToken.SCOPE_FULL, APIToken.SCOPE_READ)
MAX_NAME = 80


def hash_token(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def create_token(user, name, scope=APIToken.SCOPE_FULL, expires_at=None):
    """Create a token for user. Returns (raw_token, token_row)."""
    if scope not in SCOPES:
        raise ValueError("Scope must be 'full' or 'read'.")
    name = (name or '').strip()
    if len(name) > MAX_NAME:
        raise ValueError(f"Name must be at most {MAX_NAME} characters.")
    if expires_at is not None:
        if timezone.is_naive(expires_at) or expires_at <= timezone.now():
            raise ValueError("Expiration must be a timezone-aware time in the future.")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = APIToken.objects.create(
        user=user,
        name=name,
        token_hash=hash_token(raw),
        token_prefix=raw[:len(TOKEN_PREFIX) + 6],
        scope=scope,
        expires_at=expires_at,
    )
    return raw, row


def lookup_token(raw):
    """Return the active APIToken (with user loaded), or None. Updates last_used_at."""
    if not raw or not raw.startswith(TOKEN_PREFIX) or len(raw) > 200:
        return None
    digest = hash_token(raw)
    row = APIToken.objects.select_related('user').filter(token_hash=digest).first()
    if row is None or row.revoked_at is not None or row.is_expired:
        return None
    if not hmac.compare_digest(row.token_hash, digest):
        return None
    if not row.user.is_active:
        return None
    APIToken.objects.filter(pk=row.pk).update(last_used_at=timezone.now())
    return row


def bearer_from_request(request):
    """Return the bearer credential, '' if the header is present but malformed, or None."""
    header = request.META.get('HTTP_AUTHORIZATION')
    if header is None:
        return None
    parts = header.split(None, 1)
    if parts and parts[0].lower() == 'bearer':
        return parts[1].strip() if len(parts) == 2 else ''
    return None


def revoke_token(token_id, user):
    """Revoke one of user's own tokens. Returns True if it exists."""
    row = APIToken.objects.filter(pk=token_id, user=user).first()
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = timezone.now()
        row.save(update_fields=['revoked_at'])
    return True
