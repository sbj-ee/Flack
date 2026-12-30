"""PWA endpoints (manifest, service worker, offline page) and the Web Push
subscription API.

/manifest.webmanifest, /sw.js and /offline/ are public: browsers and OS
installers fetch them without cookies, and they contain nothing private.
The /api/push/ endpoints require a login and (for POSTs) a CSRF token.
"""
import base64
import binascii
import ipaddress
import json
import os
from urllib.parse import urlparse

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.http import require_GET, require_POST

from . import webpush
from .models import PushSubscription

SW_PATH = os.path.join(os.path.dirname(__file__), 'serviceworker', 'sw.js')
THEME_COLOR = '#4489c0'
BACKGROUND_COLOR = '#1a1f2c'
MAX_ENDPOINT_LENGTH = 2000
MAX_SUBSCRIPTIONS_PER_USER = 20
# Keep in step with the ?v= on style.css in base.html / offline.html.
STYLE_VERSION = '28'


def manifest(request):
    data = {
        'id': '/',
        'name': 'Flack',
        'short_name': 'Flack',
        'description': 'Flack team chat',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': BACKGROUND_COLOR,
        'theme_color': THEME_COLOR,
        'icons': [
            {'src': static('chat/images/icons/icon-192.png'), 'sizes': '192x192',
             'type': 'image/png', 'purpose': 'any'},
            {'src': static('chat/images/icons/icon-512.png'), 'sizes': '512x512',
             'type': 'image/png', 'purpose': 'any'},
            {'src': static('chat/images/icons/icon-maskable-512.png'), 'sizes': '512x512',
             'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    response = HttpResponse(json.dumps(data, indent=2),
                            content_type='application/manifest+json')
    response['Cache-Control'] = 'public, max-age=3600'
    return response


def _service_worker_source():
    with open(SW_PATH, encoding='utf-8') as fh:
        source = fh.read()
    return (source
            .replace('__FLACK_VERSION__', str(getattr(settings, 'APP_VERSION', '')))
            .replace('__FLACK_ICON__', static('chat/images/icons/icon-192.png'))
            .replace('__FLACK_STYLE__', f"{static('chat/style.css')}?v={STYLE_VERSION}"))


def service_worker(request):
    response = HttpResponse(_service_worker_source(),
                            content_type='application/javascript; charset=utf-8')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache'
    return response


def offline(request):
    return render(request, 'chat/offline.html')


# --- Web Push subscription API --------------------------------------------

def _api_login_required(view):
    """Like login_required, but answers 401 JSON instead of redirecting."""
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'error': 'authentication required'}, status=401)
        return view(request, *args, **kwargs)
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def _b64url_decode(value):
    value = (value or '').strip()
    if not value or len(value) > 255:
        return None
    try:
        return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
    except (binascii.Error, ValueError):
        return None


def validate_endpoint(endpoint):
    """Return an error string, or None if ``endpoint`` looks like a real
    push-service URL: https, a public DNS hostname, no credentials."""
    if not isinstance(endpoint, str) or not endpoint:
        return 'endpoint is required'
    if len(endpoint) > MAX_ENDPOINT_LENGTH:
        return 'endpoint is too long'
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return 'endpoint is not a valid URL'
    if parsed.scheme != 'https':
        return 'endpoint must use https'
    host = (parsed.hostname or '').lower()
    if not host or parsed.username or parsed.password:
        return 'endpoint is not a valid URL'
    try:
        ipaddress.ip_address(host)
        return 'endpoint must use a hostname'
    except ValueError:
        pass
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal', '.lan')) \
            or '.' not in host:
        return 'endpoint must be a public push service'
    try:
        port = parsed.port
    except ValueError:
        return 'endpoint is not a valid URL'
    if port not in (None, 443):
        return 'endpoint must use port 443'
    if not is_known_push_host(host):
        return 'endpoint must be a known browser push service'
    # Resolve the name and require every address to be public, so a
    # push-service-looking name that points at an internal address is refused.
    import socket
    from .utils import _is_public_ip
    try:
        infos = socket.getaddrinfo(host.rstrip('.'), 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        return 'endpoint host could not be resolved'
    addrs = {info[4][0] for info in infos}
    if not addrs or not all(_is_public_ip(addr) for addr in addrs):
        return 'endpoint must be a public push service'
    return None


# Browser push services. A host matches when it equals a suffix or is a
# subdomain of one.
PUSH_SERVICE_HOST_SUFFIXES = (
    'fcm.googleapis.com',            # Chrome / Chromium (FCM)
    'android.googleapis.com',        # older Chrome (GCM)
    'push.services.mozilla.com',     # Firefox autopush
    'push.apple.com',                # Safari (web.push.apple.com)
    'notify.windows.com',            # Edge / Windows (WNS)
)


def is_known_push_host(host):
    host = (host or '').rstrip('.').lower()
    return any(host == suffix or host.endswith('.' + suffix)
               for suffix in PUSH_SERVICE_HOST_SUFFIXES)


def validate_keys(p256dh, auth):
    raw_key = _b64url_decode(p256dh)
    if raw_key is None or len(raw_key) != 65 or raw_key[0] != 0x04:
        return 'invalid p256dh key'
    raw_auth = _b64url_decode(auth)
    if raw_auth is None or len(raw_auth) != 16:
        return 'invalid auth secret'
    return None


def _json_body(request):
    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


@require_GET
@_api_login_required
def push_config(request):
    configured = webpush.push_configured()
    return JsonResponse({
        'configured': configured,
        'public_key': webpush.vapid_public_key() if configured else '',
        'subscriptions': PushSubscription.objects.filter(user=request.user).count(),
    })


@require_POST
@_api_login_required
def push_subscribe(request):
    if not webpush.push_configured():
        return JsonResponse({'error': 'push notifications are not configured'}, status=503)
    data = _json_body(request)
    if data is None:
        return JsonResponse({'error': 'invalid JSON'}, status=400)
    endpoint = data.get('endpoint')
    keys = data.get('keys') if isinstance(data.get('keys'), dict) else {}
    p256dh, auth = keys.get('p256dh', ''), keys.get('auth', '')
    error = validate_endpoint(endpoint) or validate_keys(p256dh, auth)
    if error:
        return JsonResponse({'error': error}, status=400)

    user_agent = request.META.get('HTTP_USER_AGENT', '')[:255]
    sub = PushSubscription.objects.filter(
        endpoint_hash=PushSubscription.hash_endpoint(endpoint)).first()
    if sub is None:
        if PushSubscription.objects.filter(user=request.user).count() >= MAX_SUBSCRIPTIONS_PER_USER:
            oldest = PushSubscription.objects.filter(user=request.user).order_by('created_at').first()
            oldest.delete()
        sub = PushSubscription(endpoint=endpoint)
        created = True
    else:
        created = False
    # Same browser, possibly a different account now: re-associate it.
    sub.user = request.user
    sub.p256dh = p256dh.strip()
    sub.auth = auth.strip()
    sub.user_agent = user_agent
    sub.save()
    return JsonResponse({
        'ok': True,
        'created': created,
        'subscriptions': PushSubscription.objects.filter(user=request.user).count(),
    }, status=201 if created else 200)


@require_POST
@_api_login_required
def push_unsubscribe(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({'error': 'invalid JSON'}, status=400)
    endpoint = data.get('endpoint')
    if not isinstance(endpoint, str) or not endpoint:
        return JsonResponse({'error': 'endpoint is required'}, status=400)
    removed, _ = PushSubscription.objects.filter(
        user=request.user,
        endpoint_hash=PushSubscription.hash_endpoint(endpoint),
    ).delete()
    return JsonResponse({
        'ok': True,
        'removed': removed,
        'subscriptions': PushSubscription.objects.filter(user=request.user).count(),
    })
