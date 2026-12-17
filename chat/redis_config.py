"""Single source of truth for how the app reaches Redis.

Configuration (environment), in order of precedence:

- REDIS_URL, e.g. redis://:password@127.0.0.1:6379/0 (use this to supply a
  password; rediss:// enables TLS). When set it overrides the fields below.
- REDIS_HOST / REDIS_PORT / REDIS_DB / REDIS_PASSWORD, defaulting to an
  unauthenticated local Redis on 127.0.0.1:6379, db 0.

Used by the channel layer (settings.py) and every direct Redis client
(presence, rate limits, login lockout, the reaper). Keep Redis bound to
localhost (bind 127.0.0.1 ::1 in redis.conf) unless it is password-protected.
"""
import os
from urllib.parse import unquote, urlparse


def _from_url():
    url = os.environ.get('REDIS_URL', '').strip()
    if not url:
        return None
    parsed = urlparse(url)
    db = 0
    path = (parsed.path or '').lstrip('/')
    if path.isdigit():
        db = int(path)
    return {
        'host': parsed.hostname or '127.0.0.1',
        'port': parsed.port or 6379,
        'db': db,
        'password': unquote(parsed.password) if parsed.password else None,
        'ssl': parsed.scheme == 'rediss',
    }


def redis_host():
    cfg = _from_url()
    return cfg['host'] if cfg else os.environ.get('REDIS_HOST', '127.0.0.1')


def redis_port():
    cfg = _from_url()
    return cfg['port'] if cfg else int(os.environ.get('REDIS_PORT', '6379'))


def redis_db():
    cfg = _from_url()
    return cfg['db'] if cfg else int(os.environ.get('REDIS_DB', '0'))


def redis_password():
    cfg = _from_url()
    if cfg:
        return cfg['password']
    return os.environ.get('REDIS_PASSWORD') or None


def redis_params():
    """kwargs for redis.Redis(...) / aioredis.Redis(...)."""
    params = {'host': redis_host(), 'port': redis_port(), 'db': redis_db()}
    password = redis_password()
    if password:
        params['password'] = password
    cfg = _from_url()
    if cfg and cfg['ssl']:
        params['ssl'] = True
    return params


def channel_layer_hosts():
    """The CHANNEL_LAYERS 'hosts' entry matching redis_params()."""
    url = os.environ.get('REDIS_URL', '').strip()
    if url:
        return [url]
    password = redis_password()
    if password:
        return [{'address': (redis_host(), redis_port()), 'db': redis_db(), 'password': password}]
    return [(redis_host(), redis_port())]
