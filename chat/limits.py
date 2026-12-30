"""Message size and rate-limit policy shared by the WebSocket and HTTP paths.

The rate limiter is a fixed-window counter in Redis keyed by user id, so a
user's send rate is capped across both the socket and the file-upload endpoint.
Both helpers fail open (allow) if Redis is unavailable, so messaging keeps
working without Redis (presence/limits just degrade).
"""
import hashlib
import time
import unicodedata


# Maximum characters allowed in a single message body.
MAX_MESSAGE_LENGTH = 4000

# At most RATE_LIMIT_MAX messages per RATE_LIMIT_WINDOW seconds, per user.
RATE_LIMIT_MAX = 15
RATE_LIMIT_WINDOW = 10

# API reads per authenticated user (or per IP for unauthenticated attempts).
API_READ_LIMIT_MAX = 120
API_READ_LIMIT_WINDOW = 60

REDIS_RETRY_COOLDOWN = 30  # seconds

# Increment counters and set the expiry atomically. TTL < 0 also repairs any
# counter left without an expiry by an earlier interrupted update.
_INCREMENT_LUA = """
local result = {}
for i, key in ipairs(KEYS) do
    local count = redis.call('INCR', key)
    if redis.call('TTL', key) < 0 then
        redis.call('EXPIRE', key, ARGV[1])
    end
    result[i] = count
end
return result
"""


def _increment(redis_client, window, *keys):
    counts = redis_client.eval(_INCREMENT_LUA, len(keys), *keys, window)
    return [int(c) for c in counts]


def _rate_key(user_id):
    return f'rate_msg_{user_id}'


async def check_rate_async(redis_client, user_id):
    """Async fixed-window check. Returns True if the send is allowed."""
    if not redis_client:
        return True
    try:
        key = _rate_key(user_id)
        counts = await redis_client.eval(_INCREMENT_LUA, 1, key, RATE_LIMIT_WINDOW)
        return int(counts[0]) <= RATE_LIMIT_MAX
    except Exception:
        return True


def check_rate_sync(redis_client, user_id):
    """Sync fixed-window check (HTTP path). Returns True if allowed."""
    if not redis_client:
        return True
    try:
        key = _rate_key(user_id)
        count = _increment(redis_client, RATE_LIMIT_WINDOW, key)[0]
        return count <= RATE_LIMIT_MAX
    except Exception:
        return True


# --- Login brute-force protection -------------------------------------------
# Lock an (IP, username) pair after too many failed logins, and cap all failed
# logins from one IP across usernames. Fails open if Redis is down.
LOGIN_MAX_ATTEMPTS = 8
LOGIN_IP_MAX_ATTEMPTS = 40
LOGIN_LOCKOUT_WINDOW = 900  # seconds (15 minutes)

_login_redis_client = None
_login_redis_retry_at = 0.0


def _login_redis():
    """Lazily create a sync Redis client for throttles, retrying after a cooldown."""
    global _login_redis_client, _login_redis_retry_at
    if _login_redis_client is None or (
        _login_redis_client is False and time.monotonic() >= _login_redis_retry_at
    ):
        try:
            import redis
            from .redis_config import redis_params
            _login_redis_client = redis.Redis(**redis_params())
        except Exception:
            _login_redis_client = False
            _login_redis_retry_at = time.monotonic() + REDIS_RETRY_COOLDOWN
    return _login_redis_client or None


def _login_key(ip, username):
    normalized = unicodedata.normalize('NFKC', '' if username is None else str(username)).strip().casefold()
    digest = hashlib.sha256(normalized.encode('utf-8', 'surrogatepass')).hexdigest()
    return f'login_fails_{ip}:user:{digest}'


def _login_ip_key(ip):
    return f'login_fails_{ip}:ip'


def _login_counters(ip, username):
    return (
        (_login_key(ip, username), LOGIN_MAX_ATTEMPTS),
        (_login_ip_key(ip), LOGIN_IP_MAX_ATTEMPTS),
    )


def record_login_failure(ip, username=None):
    """Count a failed login for this (IP, username) pair and for the IP."""
    r = _login_redis()
    if not r or not ip:
        return
    try:
        _increment(r, LOGIN_LOCKOUT_WINDOW, _login_key(ip, username), _login_ip_key(ip))
    except Exception:
        pass


def is_login_locked(ip, username=None):
    r = _login_redis()
    if not r or not ip:
        return False
    try:
        counters = _login_counters(ip, username)
        values = r.mget([key for key, _ in counters])
        return any(
            val and int(val) >= maximum
            for val, (_, maximum) in zip(values, counters)
        )
    except Exception:
        return False


def login_lockout_remaining(ip, username=None):
    """Seconds remaining on the lockout (0 if not locked)."""
    r = _login_redis()
    if not r or not ip:
        return 0
    try:
        remaining = 0
        for key, maximum in _login_counters(ip, username):
            val = r.get(key)
            if val and int(val) >= maximum:
                ttl = r.ttl(key)
                if ttl and ttl > remaining:
                    remaining = ttl
        return remaining
    except Exception:
        return 0


def clear_login_failures(ip, username=None):
    """Clear this (IP, username) counter after a successful login.

    The per-IP counter is kept so that signing in to one account cannot reset
    the cap on failures across many usernames.
    """
    r = _login_redis()
    if not r or not ip:
        return
    try:
        r.delete(_login_key(ip, username))
    except Exception:
        pass


def check_api_read(user_id=None, ip=None):
    """Count an API read. Returns (allowed, retry_after_seconds). Fails open."""
    if user_id is not None:
        key = f'rate_api_read_user_{user_id}'
    elif ip:
        key = f'rate_api_read_ip_{ip}'
    else:
        return True, 0
    r = _login_redis()
    if not r:
        return True, 0
    try:
        count = _increment(r, API_READ_LIMIT_WINDOW, key)[0]
        if count <= API_READ_LIMIT_MAX:
            return True, 0
        ttl = r.ttl(key)
        return False, ttl if ttl and ttl > 0 else API_READ_LIMIT_WINDOW
    except Exception:
        return True, 0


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
        count = _increment(r, REGISTER_WINDOW, key)[0]
        return count <= REGISTER_MAX_ATTEMPTS
    except Exception:
        return True
