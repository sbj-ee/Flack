"""HTTP middleware: site-entry age gate and the IP geofence.

The age gate redirects visitors without the age-verification cookie to a 21+
splash. The geofence blocks requests originating outside the configured region
(the local LAN is always allowed).
"""
from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.urls import reverse

from . import app_settings
from . import geofence

AGE_GATE_COOKIE = 'age_verified'
AGE_GATE_MAX_AGE = 60 * 60 * 24 * 30  # Remember the acknowledgment for ~30 days.

# Path prefixes that stay reachable without passing the gate (assets, Django
# admin, and the unauthenticated health probe). '/health' has no trailing
# slash so probes hitting '/health' get APPEND_SLASH's 301 instead of the gate.
# '/media/' is NOT exempt: uploads require a login (chat.views.protected_media),
# and logged-in users skip the gate anyway.
EXEMPT_PREFIXES = ('/static/', '/admin/', '/health', '/api/')
# Public PWA files (manifest, service worker, offline page) that browsers and
# OS installers fetch without cookies. They contain nothing private.
PWA_PUBLIC_PATHS = ('/manifest.webmanifest', '/sw.js', '/offline/')


class GeofenceMiddleware:
    """Block HTTP requests from outside the configured geofence.

    Auth/onboarding routes are exempt so an out-of-region user with a per-user
    override can still authenticate (the override is then evaluated on every other
    page, and at the WebSocket layer). The local LAN is always allowed, and with
    the feature off this is a no-op.
    """
    def __init__(self, get_response):
        self.get_response = get_response
        self._exempt_paths = None

    def __call__(self, request):
        if self._blocked(request):
            return render(request, 'chat/geofence_blocked.html', status=403)
        return self.get_response(request)

    def exempt_paths(self):
        if self._exempt_paths is None:
            self._exempt_paths = {
                reverse('login'), reverse('logout'),
                reverse('register'), reverse('age_gate'),
            }
        return self._exempt_paths

    def _blocked(self, request):
        path = request.path
        # Uploaded media is NOT exempt: a request from outside the geofence
        # must not be able to fetch attachments/avatars either.
        if path.startswith(('/static/', '/health')):
            return False
        if path in PWA_PUBLIC_PATHS:
            return False
        if path in self.exempt_paths():
            return False
        # Invite links are onboarding routes, like /register/.
        if path.startswith('/invite/'):
            return False
        return not geofence.is_request_allowed(request)


class AgeGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self._gate_path = None

    @property
    def gate_path(self):
        # Resolved lazily so the URLconf is fully loaded on first use.
        if self._gate_path is None:
            self._gate_path = reverse('age_gate')
        return self._gate_path

    def __call__(self, request):
        if self._needs_gate(request):
            query = urlencode({'next': request.get_full_path()})
            return redirect(f'{self.gate_path}?{query}')
        return self.get_response(request)

    def _needs_gate(self, request):
        # Feature toggle: the age gate can be disabled at runtime.
        if not app_settings.get('age_gate_enabled', True):
            return False
        # Authenticated users registered with a verified 21+ birth date already.
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            return False
        if request.COOKIES.get(AGE_GATE_COOKIE) == '1':
            return False
        path = request.path
        if path == self.gate_path or path in PWA_PUBLIC_PATHS:
            return False
        return not any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES)


class SecurityHeadersMiddleware:
    """Add a Content-Security-Policy (settings.CONTENT_SECURITY_POLICY) and
    X-Content-Type-Options to every response that doesn't already set them.

    X-Frame-Options, Referrer-Policy and (when DEBUG is off) HSTS come from
    Django's own SecurityMiddleware / XFrameOptionsMiddleware.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        response = self.get_response(request)
        policy = getattr(settings, 'CONTENT_SECURITY_POLICY', '')
        if policy and 'Content-Security-Policy' not in response:
            response['Content-Security-Policy'] = policy
        if 'X-Content-Type-Options' not in response:
            response['X-Content-Type-Options'] = 'nosniff'
        permissions = getattr(settings, 'PERMISSIONS_POLICY', '')
        if permissions and 'Permissions-Policy' not in response:
            response['Permissions-Policy'] = permissions
        return response


class InvitePrivacyMiddleware:
    """Prevent caching and cross-site referrers for responses involving an invite link.

    Runs before the age gate so it also covers the age-gate redirect and page,
    which carry the original registration URL in their next parameter.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if self._has_invite(request):
            response['Cache-Control'] = 'no-store, private'
            response['Referrer-Policy'] = 'same-origin'
        return response

    @staticmethod
    def _has_invite(request):
        from urllib.parse import parse_qs, urlsplit

        path = request.path
        if path.startswith('/invite/'):
            return True
        try:
            if path == reverse('register'):
                return bool(request.GET.get('invite') or (
                    request.method == 'POST' and request.POST.get('invite')))
            if path == reverse('age_gate'):
                target = request.GET.get('next') or (
                    request.POST.get('next') if request.method == 'POST' else ''
                ) or ''
                parts = urlsplit(target)
                return bool(parts.path == reverse('register') and parse_qs(parts.query).get('invite'))
        except Exception:
            return path == reverse('register')
        return False
