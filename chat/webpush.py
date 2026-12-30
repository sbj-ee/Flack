"""Web Push (VAPID) delivery for new-message notifications.

`notify_new_message()` / `anotify_new_message()` in chat/notifications.py
compute the recipient list once (channel access, mute, do-not-disturb, sender
exclusion and mention/dm/message classification) and hand that same list to
`dispatch_message_push()`. This module never widens it.

Delivery is non-blocking: payloads and subscription rows are gathered in the
caller, then each HTTP request to a push service runs on a small bounded
thread pool, so a slow or unreachable push endpoint never stalls WebSocket
delivery or an HTTP request. Set FLACK_PUSH_SYNC=True (tests) to send inline.

Subscriptions the push service reports as gone (HTTP 404 / 410) are deleted.

With FLACK_VAPID_PUBLIC_KEY / FLACK_VAPID_PRIVATE_KEY unset, push is disabled
and every function here is a silent no-op.
"""
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings

logger = logging.getLogger(__name__)

PUSH_TTL_SECONDS = 60 * 60 * 12  # push services drop undelivered pushes after 12h
PUSH_TIMEOUT_SECONDS = 10
BODY_LENGTH = 180
GONE_STATUSES = (404, 410)

_executor = None
_executor_lock = threading.Lock()


def vapid_public_key():
    return (getattr(settings, 'FLACK_VAPID_PUBLIC_KEY', '') or '').strip()


def vapid_private_key():
    return (getattr(settings, 'FLACK_VAPID_PRIVATE_KEY', '') or '').strip()


def vapid_subject():
    subject = (getattr(settings, 'FLACK_VAPID_SUBJECT', '') or '').strip()
    return subject or 'mailto:admin@example.com'


def push_configured():
    """True when the server admin has set a VAPID keypair."""
    return bool(vapid_public_key() and vapid_private_key())


def _get_executor():
    global _executor
    with _executor_lock:
        if _executor is None:
            workers = int(getattr(settings, 'FLACK_PUSH_MAX_WORKERS', 4) or 4)
            _executor = ThreadPoolExecutor(max_workers=max(1, workers),
                                           thread_name_prefix='flack-push')
        return _executor


def build_payload(message, kind, attachment_name=''):
    """The JSON object the service worker turns into a notification."""
    from django.templatetags.static import static

    channel = message.channel
    sender = message.user.username
    content = message.content or (f'Sent a file: {attachment_name}' if attachment_name else '')
    if kind == 'dm':
        title = f'New message from {sender}'
    elif kind == 'mention':
        title = f'{sender} mentioned you in #{channel.name}'
    else:
        title = f'{sender} in #{channel.name}'
    body = content if len(content) <= BODY_LENGTH else content[:BODY_LENGTH - 1] + '\u2026'
    return {
        'title': title,
        'body': body,
        'url': f'/chat/{channel.id}/',
        'tag': f'flack-channel-{channel.id}',
        'icon': static('chat/images/icons/icon-192.png'),
        'kind': kind,
        'message_id': message.id,
    }


def dispatch_message_push(message, recipients, attachment_name=''):
    """Queue Web Push delivery for ``recipients`` (``[(user, kind)]``) as
    already filtered by notifications.message_recipients(). Never raises.
    Returns the number of push requests queued (or sent, in sync mode)."""
    if not push_configured() or not recipients:
        return 0
    try:
        from .models import PushSubscription

        kinds = {user.id: kind for user, kind in recipients}
        subs = list(PushSubscription.objects.filter(user_id__in=list(kinds)))
        if not subs:
            return 0
        payloads = {}
        jobs = []
        for sub in subs:
            kind = kinds[sub.user_id]
            if kind not in payloads:
                payloads[kind] = json.dumps(build_payload(message, kind, attachment_name))
            jobs.append((sub.id, sub.subscription_info(), payloads[kind]))
        sync = bool(getattr(settings, 'FLACK_PUSH_SYNC', False))
        for job in jobs:
            if sync:
                send_push(*job)
            else:
                _get_executor().submit(_send_in_worker, *job)
        return len(jobs)
    except Exception:
        logger.exception("Could not queue Web Push notifications")
        return 0


def _send_in_worker(sub_id, subscription_info, payload):
    from django.db import close_old_connections, connection
    close_old_connections()
    try:
        send_push(sub_id, subscription_info, payload)
    finally:
        connection.close()


def send_push(sub_id, subscription_info, payload):
    """Send one push. Prunes the subscription on 404/410. Returns True on
    success. Never raises."""
    from django.utils import timezone
    from .models import PushSubscription

    # Re-check stored endpoints before connecting, so rows saved before the
    # push-service allowlist (or pointing at an internal address now) are
    # never contacted.
    from .pwa import validate_endpoint
    endpoint = (subscription_info or {}).get('endpoint')
    error = validate_endpoint(endpoint)
    if error:
        logger.warning("Skipping Web Push to subscription %s: %s", sub_id, error)
        return False

    try:
        from pywebpush import WebPushException, webpush
    except ImportError:  # pragma: no cover - dependency missing
        logger.warning("pywebpush is not installed; skipping Web Push")
        return False

    try:
        webpush(
            subscription_info=subscription_info,
            data=payload,
            vapid_private_key=vapid_private_key(),
            vapid_claims={'sub': vapid_subject()},
            ttl=PUSH_TTL_SECONDS,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
    except WebPushException as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        if status in GONE_STATUSES:
            PushSubscription.objects.filter(id=sub_id).delete()
            logger.info("Pruned expired push subscription %s (HTTP %s)", sub_id, status)
        else:
            logger.warning("Web Push to subscription %s failed: %s", sub_id, status or exc)
        return False
    except Exception:
        logger.exception("Web Push to subscription %s failed", sub_id)
        return False
    PushSubscription.objects.filter(id=sub_id).update(last_used_at=timezone.now())
    return True
