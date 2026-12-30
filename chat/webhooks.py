"""Outgoing webhooks: notify external HTTP endpoints about @mentions and DMs.

Admins configure endpoints (chat.models.OutgoingWebhook) in the Admin
Dashboard. When a new message is saved (WebSocket, HTTP upload path or the
scheduler), dispatch_message_webhooks decides which enabled webhooks match
and POSTs a small JSON payload to each one from a background daemon thread.

Matching rules for each enabled webhook:
  - on_dm and the message is in a DM: matches when a DM participant other
    than the sender is a target (or any such participant, when no targets are
    configured).
  - on_mention: matches when a mentioned, existing user other than the
    sender is a target (or any such user, when no targets are configured).
The sender is never counted as a target, so a user mentioning themselves or
writing in their own DM never triggers a webhook for themselves.

The payload is built on the calling thread, so the delivery thread never
touches the database. Delivery failures are logged and never raised.
"""
import hashlib
import hmac
import json
import logging
import re
import threading
from datetime import timezone as dt_timezone

from django.utils import timezone

logger = logging.getLogger(__name__)

DELIVERY_TIMEOUT_SECONDS = 5
MENTION_RE = re.compile(r'@(\w+)')


def app_version():
    try:
        from django.conf import settings
        return getattr(settings, 'APP_VERSION', '') or 'dev'
    except Exception:
        return 'dev'


def iso_utc_z(value):
    """ISO-8601 UTC timestamp with a trailing 'Z'."""
    if value is None:
        value = timezone.now()
    if timezone.is_naive(value):
        value = timezone.make_aware(value, dt_timezone.utc)
    value = value.astimezone(dt_timezone.utc)
    return value.isoformat().replace('+00:00', 'Z')


def mentioned_usernames(content, sender_username):
    """Existing usernames @mentioned in content, excluding the sender.

    Matching against real users is case-insensitive (like the target list);
    the canonical stored username is returned, in order of first appearance.
    """
    from django.contrib.auth.models import User

    tokens = []
    for tok in MENTION_RE.findall(content or ''):
        low = tok.lower()
        if low not in tokens:
            tokens.append(low)
    if not tokens:
        return []
    sender_low = (sender_username or '').lower()
    found = {}
    for name in User.objects.filter(is_active=True).values_list('username', flat=True):
        low = name.lower()
        if low in tokens and low != sender_low:
            found[low] = name
    return [found[t] for t in tokens if t in found]


def dm_other_usernames(channel, sender_id):
    return [
        name for uid, name in channel.members.values_list('id', 'username')
        if uid != sender_id
    ]


def build_payload(message, event, mentions, is_dm):
    channel = message.channel
    return {
        'event': event,
        'timestamp': iso_utc_z(timezone.now()),
        'sender': message.user.username,
        'channel': {
            'id': channel.id,
            'name': channel.name,
            'is_dm': bool(is_dm),
        },
        'message': {
            'id': message.id,
            'body': message.content or '',
            'created_at': iso_utc_z(message.timestamp),
        },
        'mentioned_usernames': list(mentions),
    }


def sign_body(secret, raw_body):
    digest = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return 'sha256=' + digest


def build_headers(secret, raw_body):
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': 'Flack-Webhook/' + app_version(),
    }
    if secret:
        headers['X-Hub-Signature-256'] = sign_body(secret, raw_body)
    return headers


def webhooks_allow_private():
    """Opt-in (FLACK_WEBHOOK_ALLOW_PRIVATE) for webhook targets on private or
    loopback addresses, e.g. a receiver on the same LAN. Off by default."""
    from django.conf import settings
    return bool(getattr(settings, 'FLACK_WEBHOOK_ALLOW_PRIVATE', False))


def validate_webhook_url(url):
    """Return an error string, or None if url may receive webhook deliveries:
    http(s), port 80/443, and a host that resolves only to public addresses
    (unless FLACK_WEBHOOK_ALLOW_PRIVATE is set)."""
    from .outbound import check_url
    return check_url(url, allow_private=webhooks_allow_private())


def _deliver_webhook(url, raw_body, headers, timeout=DELIVERY_TIMEOUT_SECONDS):
    """POST raw_body to url. Never raises; returns True on 2xx.

    The target is re-validated (scheme, port, resolved addresses) at delivery
    time and the connection is pinned to the validated address. Redirects are
    not followed, so a 3xx response counts as a failed delivery.
    """
    from .outbound import UnsafeURL, request
    try:
        status, _, _ = request(
            'POST', url, allow_private=webhooks_allow_private(), timeout=timeout,
            body=raw_body, headers=headers, follow_redirects=False,
        )
    except UnsafeURL as exc:
        logger.warning('Outgoing webhook %s refused: %s', url, exc)
        return False
    except Exception as exc:  # timeout, OSError, bad URL, TLS error, ...
        logger.warning('Outgoing webhook %s delivery failed: %s', url, exc.__class__.__name__)
        return False
    if not 200 <= status < 300:
        logger.warning('Outgoing webhook %s returned HTTP %s', url, status)
        return False
    return True


def _deliver_many(deliveries):
    for url, raw_body, headers in deliveries:
        _deliver_webhook(url, raw_body, headers)


def _start_delivery_thread(deliveries):
    thread = threading.Thread(
        target=_deliver_many, args=(deliveries,), daemon=True,
        name='flack-outgoing-webhook',
    )
    thread.start()
    return thread


def plan_deliveries(message):
    """Return [(url, raw_body, headers)] for webhooks matching message."""
    from .models import OutgoingWebhook
    from .permissions import is_dm_channel

    hooks = list(OutgoingWebhook.objects.filter(enabled=True))
    hooks = [h for h in hooks if h.on_mention or h.on_dm]
    if not hooks:
        return []

    sender = message.user.username or ''
    sender_low = sender.lower()
    is_dm = is_dm_channel(message.channel)
    mentions = mentioned_usernames(message.content, sender)
    mentioned_low = {m.lower() for m in mentions}
    dm_others_low = set()
    if is_dm:
        dm_others_low = {n.lower() for n in dm_other_usernames(message.channel, message.user_id)}

    deliveries = []
    for hook in hooks:
        targets = hook.parsed_target_usernames()
        event = None
        if hook.on_dm and is_dm:
            candidates = dm_others_low - {sender_low}
            if (candidates & targets) if targets else candidates:
                event = 'dm'
        if event is None and hook.on_mention:
            candidates = mentioned_low - {sender_low}
            if (candidates & targets) if targets else candidates:
                event = 'mention'
        if event is None:
            continue
        payload = build_payload(message, event, mentions, is_dm)
        raw_body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
        deliveries.append((hook.url, raw_body, build_headers(hook.secret, raw_body)))
    return deliveries


def dispatch_message_webhooks(message):
    """Evaluate webhooks for a newly created message. Never raises."""
    try:
        deliveries = plan_deliveries(message)
        if deliveries:
            _start_delivery_thread(deliveries)
        return len(deliveries)
    except Exception:
        logger.warning('Could not dispatch outgoing webhooks', exc_info=True)
        return 0
