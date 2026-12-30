import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent

# App version: single source of truth is the VERSION file at the repo root.
# Shown in the UI footer (context processor chat.context_processors.theme)
# and in /health/. FLACK_VERSION, if set, overrides it (e.g. a build label).
def _read_app_version():
    try:
        with open(os.path.join(BASE_DIR, 'VERSION')) as fh:
            return fh.read().strip() or 'unknown'
    except OSError:
        return 'unknown'


APP_VERSION = os.environ.get('FLACK_VERSION') or _read_app_version()

INSTALLED_APPS = [
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'channels',  # For real-time
    'django_apscheduler',  # For scheduled messages
    'chat',  # Your app
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'chat.middleware.InvitePrivacyMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'chat.api_middleware.BearerCSRFExemptMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'chat.middleware.GeofenceMiddleware',
    'chat.middleware.AgeGateMiddleware',
    'chat.middleware.SecurityHeadersMiddleware',
]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Database: SQLite at BASE_DIR/db.sqlite3 unless DATABASE_URL selects another
# backend (sqlite:///..., postgres://... / postgresql://..., mysql://...).
# Parsed by chat/db_config.py (standard library only); optional drivers live in
# requirements-postgres.txt / requirements-mysql.txt. See deploy/DATABASE.md.
from chat.db_config import database_config as _database_config, install_pymysql_if_needed as _install_pymysql

DATABASES = {
    'default': _database_config(base_dir=BASE_DIR),
}
if DATABASES['default']['ENGINE'] == 'django.db.backends.mysql':
    # Pure-Python PyMySQL can stand in for mysqlclient (requirements-mysql.txt).
    _install_pymysql()

ROOT_URLCONF = 'urls'

# Channels configuration
ASGI_APPLICATION = 'asgi.application'
MODEL_BACKEND = 'channels_redis.core.RedisChannelLayer'

# Redis location (channel layer + direct clients) is env-configurable so the
# app runs unchanged in dev and against a remote/containerized Redis. See
# chat/redis_config.py for the matching helper used by the direct clients.
# REDIS_URL (with an optional password) takes precedence over REDIS_HOST/PORT.
from chat.redis_config import channel_layer_hosts as _channel_layer_hosts
REDIS_HOST = os.environ.get('REDIS_HOST', '127.0.0.1')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {
            "hosts": _channel_layer_hosts(),
        },
    },
}

# Static and media files (for file sharing)
STATIC_URL = '/static/'
# Destination for `collectstatic` in production; a reverse proxy (nginx)
# serves this directory at STATIC_URL. Unused by the dev server, which
# serves app static files directly.
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')


def _env_bool(name, default=False):
    """Parse a boolean environment variable ('1', 'true', 'yes', 'on' = True)."""
    value = os.environ.get(name)
    if value is None or value.strip() == '':
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_list(name):
    """Parse a comma-separated environment variable into a list of strings."""
    return [item.strip() for item in os.environ.get(name, '').split(',') if item.strip()]


# Uploaded media is never served unauthenticated: /media/<path> goes through
# chat.views.protected_media, which checks the login and (for attachments)
# channel access. By default the view streams the file itself, which is what
# you want when gunicorn sits directly behind tailscale serve. Behind nginx,
# set DJANGO_USE_X_ACCEL_REDIRECT=True so the view only authorizes and nginx
# sends the bytes from an internal-only location (see deploy/nginx.conf.sample).
USE_X_ACCEL_REDIRECT = _env_bool('DJANGO_USE_X_ACCEL_REDIRECT', False)
MEDIA_ACCEL_PREFIX = os.environ.get('DJANGO_MEDIA_ACCEL_PREFIX', '/internal-media').rstrip('/')

# Security settings — configured via environment variables for production.
# DEBUG defaults to True for local development; set DJANGO_DEBUG=False in prod.
DEBUG = os.environ.get('DJANGO_DEBUG', 'True').lower() not in ('0', 'false', 'no')

# SECRET_KEY must come from the environment in production. A throwaway value is
# only used when DEBUG is on, so local development works out of the box.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'django-insecure-dev-only-do-not-use-in-production'  # pragma: allowlist secret
    else:
        raise ImproperlyConfigured(
            'DJANGO_SECRET_KEY environment variable must be set when DEBUG is False'
        )

# Comma-separated allowed hosts. Wildcard is permitted only in dev mode.
_allowed_hosts = os.environ.get('DJANGO_ALLOWED_HOSTS', '')
if _allowed_hosts:
    ALLOWED_HOSTS = [h.strip() for h in _allowed_hosts.split(',') if h.strip()]
else:
    ALLOWED_HOSTS = ['*'] if DEBUG else []

# Sessions expire two weeks after they are created (Django's default lifetime).
SESSION_COOKIE_AGE = 14 * 24 * 60 * 60

# Browser features Flack does not use.
PERMISSIONS_POLICY = (
    'camera=(), microphone=(), geolocation=(), payment=(), usb=(), '
    'serial=(), bluetooth=(), magnetometer=(), gyroscope=(), accelerometer=()'
)

# Production security hardening (no-ops in local dev). Secure cookies assume
# HTTPS, which is the production expectation.
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_HSTS_SECONDS = 31536000  # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # Opt-in (avoids redirect loops when TLS termination isn't yet wired up).
    SECURE_SSL_REDIRECT = _env_bool('DJANGO_SSL_REDIRECT', False)

# Behind a TLS-terminating proxy (tailscale serve, nginx) that sets
# X-Forwarded-Proto: https. Only enable when the app port is reachable solely
# through that proxy (gunicorn binds 127.0.0.1 by default), otherwise a client
# could forge the header.
if _env_bool('DJANGO_BEHIND_TLS_PROXY', False):
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Comma-separated scheme+host origins allowed to POST, e.g.
# CSRF_TRUSTED_ORIGINS=https://flack.example.ts.net
CSRF_TRUSTED_ORIGINS = _env_list('CSRF_TRUSTED_ORIGINS')

# Content-Security-Policy, sent by chat.middleware.SecurityHeadersMiddleware.
# All scripts are served from 'self' (third-party libraries are vendored under
# chat/static/chat/vendor/). Scripts are external files only, so script-src does not allow 'unsafe-inline'.
# 'unsafe-inline' is still allowed for styles because templates use style attributes. img-src allows https: for link-preview thumbnails.
# Override the whole policy with DJANGO_CSP; set it to an empty string to disable.
CONTENT_SECURITY_POLICY = os.environ.get('DJANGO_CSP', "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",
    "font-src 'self' data:",
    "connect-src 'self' ws: wss:",
    "worker-src 'self'",
    "manifest-src 'self'",
    "media-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
]))
SECURE_REFERRER_POLICY = 'same-origin'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'chat.context_processors.theme',
            ],
        },
    },
]

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'channel_list'
LOGOUT_REDIRECT_URL = 'login'

# Password strength: at least 8 characters, with letters, numbers and a special
# character. Enforced wherever Django validates a password (registration,
# password change) and explicitly on the admin password set/reset paths.
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {'NAME': 'chat.validators.LetterValidator'},
    {'NAME': 'chat.validators.NumberValidator'},
    {'NAME': 'chat.validators.SpecialCharacterValidator'},
]

# Runtime app settings file (feature toggles like the age gate). Editable at
# runtime; changes are picked up live. See chat/app_settings.py.
APP_SETTINGS_PATH = BASE_DIR / 'app_settings.json'

# Geofence: path to the MaxMind GeoLite2-City database, and how many trusted
# reverse proxies sit in front of the app (0 = trust only the direct peer).
# The geofence master switch is the `geofence_enabled` app setting (default off).
GEOFENCE_DB_PATH = os.environ.get(
    'GEOFENCE_DB_PATH', str(BASE_DIR / 'geoip' / 'GeoLite2-City.mmdb')
)
GEOFENCE_TRUSTED_PROXY_COUNT = int(os.environ.get('GEOFENCE_TRUSTED_PROXY_COUNT', '0'))

# Logging — console + rotating file. `flack.events` is the user/security audit
# trail (registrations, 21+ age ack, logins, admin actions); `chat` is app/operational.
LOGS_DIR = BASE_DIR / 'logs'
os.makedirs(LOGS_DIR, exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{asctime} [{levelname}] {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(LOGS_DIR / 'flack.log'),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'chat': {
            'handlers': ['console', 'file'],
            'level': os.environ.get('FLACK_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'flack.events': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# --- Web Push (VAPID) ---
# Generate a keypair with `python manage.py generate_vapid_keys` and put the
# printed lines in /etc/flack/flack.env. Never commit real keys. With either
# key unset, Web Push is disabled and the rest of Flack runs normally.
FLACK_VAPID_PUBLIC_KEY = os.environ.get('FLACK_VAPID_PUBLIC_KEY', '').strip()
FLACK_VAPID_PRIVATE_KEY = os.environ.get('FLACK_VAPID_PRIVATE_KEY', '').strip()
FLACK_VAPID_SUBJECT = os.environ.get('FLACK_VAPID_SUBJECT', '').strip() or 'mailto:admin@example.com'
# Push requests run on a small thread pool so slow push services never stall
# WebSocket delivery. FLACK_PUSH_SYNC sends inline (used by tests).
FLACK_PUSH_MAX_WORKERS = int(os.environ.get('FLACK_PUSH_MAX_WORKERS', '4'))
FLACK_PUSH_SYNC = _env_bool('FLACK_PUSH_SYNC', False)

# Outgoing webhooks: allow targets on private or loopback addresses (for a
# receiver on the same LAN). Link-local addresses stay blocked. Off by default.
FLACK_WEBHOOK_ALLOW_PRIVATE = _env_bool('FLACK_WEBHOOK_ALLOW_PRIVATE', False)
