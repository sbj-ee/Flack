"""Message size and rate-limit policy shared by the WebSocket and HTTP paths.

The rate limiter is a fixed-window counter in Redis keyed by user id, so a
user's send rate is capped across both the socket and the file-upload endpoint.
Both helpers fail open (allow) if Redis is unavailable, so messaging keeps
working without Redis (presence/limits just degrade).
"""

# Maximum characters allowed in a single message body.
MAX_MESSAGE_LENGTH = 4000

# At most RATE_LIMIT_MAX messages per RATE_LIMIT_WINDOW seconds, per user.
RATE_LIMIT_MAX = 15
RATE_LIMIT_WINDOW = 10


def _rate_key(user_id):
    return f'rate_msg_{user_id}'


async def check_rate_async(redis_client, user_id):
    """Async fixed-window check. Returns True if the send is allowed."""
    if not redis_client:
        return True
    try:
        key = _rate_key(user_id)
        count = await redis_client.incr(key)
        if count == 1:
            await redis_client.expire(key, RATE_LIMIT_WINDOW)
        return count <= RATE_LIMIT_MAX
    except Exception:
        return True


def check_rate_sync(redis_client, user_id):
    """Sync fixed-window check (HTTP path). Returns True if allowed."""
    if not redis_client:
        return True
    try:
        key = _rate_key(user_id)
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, RATE_LIMIT_WINDOW)
        return count <= RATE_LIMIT_MAX
    except Exception:
        return True


# --- Login brute-force protection -------------------------------------------
# Lock an IP after too many failed logins within the window. Fails open if
# Redis is down (so a Redis outage can't lock everyone out).
LOGIN_MAX_ATTEMPTS = 8
LOGIN_LOCKOUT_WINDOW = 900  # seconds (15 minutes)

_login_redis_client = None


def _login_redis():
    """Lazily create a sync Redis client for the login throttle."""
    global _login_redis_client
    if _login_redis_client is None:
        try:
            import redis
            from .redis_config import redis_params
            _login_redis_client = redis.Redis(**redis_params())
        except Exception:
            _login_redis_client = False
    return _login_redis_client or None


def _login_key(ip):
    return f'login_fails_{ip}'


def record_login_failure(ip):
    """Count a failed login for this IP (fixed window from the first failure)."""
    r = _login_redis()
    if not r or not ip:
        return
    try:
        key = _login_key(ip)
        if r.incr(key) == 1:
            r.expire(key, LOGIN_LOCKOUT_WINDOW)
    except Exception:
        pass


def is_login_locked(ip):
    r = _login_redis()
    if not r or not ip:
        return False
    try:
        val = r.get(_login_key(ip))
        return bool(val) and int(val) >= LOGIN_MAX_ATTEMPTS
    except Exception:
        return False


def login_lockout_remaining(ip):
    """Seconds remaining on an IP's lockout (0 if not locked)."""
    r = _login_redis()
    if not r or not ip:
        return 0
    try:
        ttl = r.ttl(_login_key(ip))
        return ttl if ttl and ttl > 0 else 0
    except Exception:
        return 0


def clear_login_failures(ip):
    r = _login_redis()
    if not r or not ip:
        return
    try:
        r.delete(_login_key(ip))
    except Exception:
        pass


# --- Registration throttle -------------------------------------------------
# Cap new-account creation per IP in a fixed window to blunt sign-up spam.
# Fails open if Redis is down.
REGISTER_MAX_ATTEMPTS = 5
REGISTER_WINDOW = 3600  # seconds (1 hour)


def register_allowed(ip):
    """Record a registration attempt for this IP and report whether it's within
    the limit. Counts every call (fixed window from the first). Fails open."""
    r = _login_redis()
    if not r or not ip:
        return True
    try:
        key = f'register_attempts_{ip}'
        count = r.incr(key)
        if count == 1:
            r.expire(key, REGISTER_WINDOW)
        return count <= REGISTER_MAX_ATTEMPTS
    except Exception:
        return True
