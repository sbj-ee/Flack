"""Structured logging of user/security events.

Emits to the ``flack.events`` logger (configured in settings.LOGGING to write to
console + a rotating file), giving an audit trail for registrations, the 21+ age
acknowledgment, logins/logouts, and admin actions.
"""
import logging
import unicodedata

logger = logging.getLogger('flack.events')


def client_ip(request):
    """Client IP for logging and IP-based throttles (sign-up rate limit).

    Delegates to geofence.client_ip_from_request so X-Forwarded-For is only
    honoured for the configured number of trusted proxies
    (GEOFENCE_TRUSTED_PROXY_COUNT). Trusting the client-supplied first hop
    would let anyone bypass the sign-up throttle by rotating a fake header.
    """
    from .geofence import client_ip_from_request
    return client_ip_from_request(request) or '-'



def _clean(value):
    '''Remove control characters and Unicode line separators so each event stays on one line.'''
    return ''.join(
        ch for ch in str(value)
        if unicodedata.category(ch) not in ('Cc', 'Cf', 'Zl', 'Zp')
    )


def _format(action, fields):
    parts = [f'action={_clean(action)}']
    for key, value in fields.items():
        if value is None:
            continue
        text = _clean(value).replace(' ', '_')
        parts.append(f'{_clean(key)}={text}')
    return ' '.join(parts)


def log_user_event(action, request=None, user=None, level=logging.INFO, **fields):
    """Record a user event.

    ``request`` (if given) contributes the client IP and, when authenticated and
    no explicit ``user`` is passed, the acting username.
    """
    base = {}
    if request is not None:
        base['ip'] = client_ip(request)
        if user is None and getattr(request, 'user', None) and request.user.is_authenticated:
            user = request.user
    if user is not None:
        base['user'] = getattr(user, 'username', user)
    base.update(fields)
    logger.log(level, _format(action, base))
