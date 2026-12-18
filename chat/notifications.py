"""Notification delivery policy.

Channel mute and do-not-disturb drop notifications for a user. Used by the
WebSocket, HTTP and scheduler paths.

`notify_new_message` is the single place that decides who is told about a new
message. Every message-creation path calls it: WebSocket `new_message`
(including slash-command broadcasts), the HTTP `send_message` upload path,
and scheduled messages sent by the scheduler. Each recipient gets at most one
`notification` event per message, classified as:
  - ``mention``: the message @mentions the recipient (highest priority)
  - ``dm``: a direct message to the recipient
  - ``message``: any other new message in a channel the recipient can see
Recipients are limited to users who may access the channel
(permissions.user_can_access_channel), never include the sender, and exclude
users who muted the channel or have do-not-disturb on. (The live unread badge
uses the separate channel_activity event, which ignores do-not-disturb.)

The same recipient list also drives Web Push (chat/webpush.py): each recipient's
subscribed devices get one push per message, sent off the request path. Push is
skipped entirely when the server has no VAPID keys configured.
"""
import logging

from django.db.models import Q
import re

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

PREVIEW_LENGTH = 200


def filter_notifiable(users, channel_id):
    """Return the subset of ``users`` who should receive a notification for the
    given channel, i.e. they haven't muted it and aren't in do-not-disturb."""
    from .models import ChannelMute, UserStatus

    users = list(users)
    if not users:
        return []
    ids = [u.id for u in users]
    blocked = set(
        ChannelMute.objects.filter(channel_id=channel_id, user_id__in=ids)
        .values_list('user_id', flat=True)
    )
    blocked |= set(
        UserStatus.objects.filter(user_id__in=ids, do_not_disturb=True)
        .values_list('user_id', flat=True)
    )
    return [u for u in users if u.id not in blocked]


def channel_audience(channel):
    """Active users who may access ``channel`` (see permissions).

    For group channels this includes admins (is_superuser) even when they are
    not members of the group. DM audiences stay limited to DM members.
    """
    from django.contrib.auth.models import User

    users = User.objects.filter(is_active=True)
    if channel.group_id is not None:
        # Group members, plus admins, who can access every non-DM channel.
        return users.filter(Q(groups__id=channel.group_id) | Q(is_superuser=True)).distinct()
    if channel.is_private:
        return users.filter(channels=channel)
    return users


def message_recipients(message, attachment_name=''):
    """Return ``[(user, kind)]`` for a new message: one entry per recipient."""
    from .permissions import user_can_access_channel

    channel = message.channel
    sender_id = message.user_id
    is_dm = channel.is_private and channel.group_id is None

    audience = {
        u.id: u for u in channel_audience(channel).exclude(id=sender_id)
        if user_can_access_channel(u, channel)
    }
    mentioned_names = set(re.findall(r'@(\w+)', message.content or ''))
    recipients = []
    for uid, user in audience.items():
        if user.username in mentioned_names:
            kind = 'mention'
        elif is_dm:
            kind = 'dm'
        else:
            kind = 'message'
        recipients.append((user, kind))

    allowed = {u.id for u in filter_notifiable([u for u, _ in recipients], channel.id)}
    return [(u, kind) for u, kind in recipients if u.id in allowed]


def notification_event(message, kind, attachment_name=''):
    channel = message.channel
    content = message.content or (f'Sent a file: {attachment_name}' if attachment_name else '')
    return {
        'type': 'notification',
        'kind': kind,
        'channel_id': channel.id,
        'message_id': message.id,
        'sender': message.user.username,
        'content': content[:PREVIEW_LENGTH],
        'channel_name': channel.name,
        'is_dm': channel.is_private and channel.group_id is None,
    }


def _dispatch_webhooks(message):
    """Evaluate outgoing webhooks for a new message. Never raises."""
    try:
        from .webhooks import dispatch_message_webhooks
        dispatch_message_webhooks(message)
    except Exception:
        logger.exception("Could not dispatch outgoing webhooks")


def notify_new_message(message, attachment_name=''):
    """Send one notification event per eligible recipient. Never raises."""
    # Outgoing webhooks: evaluated once per new message, independent of the
    # channel layer and of mute/DND (they notify an external endpoint).
    _dispatch_webhooks(message)
    layer = get_channel_layer()
    if layer is None:
        return []
    sent = []
    recipients = []
    try:
        recipients = message_recipients(message, attachment_name)
        for user, kind in recipients:
            async_to_sync(layer.group_send)(
                f'user_{user.id}', notification_event(message, kind, attachment_name)
            )
            sent.append(user.id)
    except Exception:
        logger.exception("Could not send message notifications")
    _push(message, recipients, attachment_name)
    return sent


def _push(message, recipients, attachment_name=''):
    """Hand the already-filtered recipients to Web Push. Never raises."""
    try:
        from .webpush import dispatch_message_push
        dispatch_message_push(message, recipients, attachment_name)
    except Exception:
        logger.exception("Could not dispatch Web Push notifications")


async def anotify_new_message(message, attachment_name=''):
    """Async variant for WebSocket consumers. Never raises."""
    from channels.db import database_sync_to_async

    # Outgoing webhooks (once per new message); DB work runs in a thread.
    await database_sync_to_async(_dispatch_webhooks)(message)

    layer = get_channel_layer()
    if layer is None:
        return []
    sent = []
    recipients = []
    try:
        recipients = await database_sync_to_async(message_recipients)(message, attachment_name)
        events = await database_sync_to_async(
            lambda: [(u.id, notification_event(message, k, attachment_name)) for u, k in recipients]
        )()
        for uid, event in events:
            await layer.group_send(f'user_{uid}', event)
            sent.append(uid)
    except Exception:
        logger.exception("Could not send message notifications")
    if recipients:
        await database_sync_to_async(_push)(message, recipients, attachment_name)
    return sent


def notify_user(user_id, *, title, body, link='', sender='', content=''):
    """Send a real-time in-app notification toast to a single user (by id).

    Used for administrative notices (e.g. group access requests), distinct
    from message notifications, so it isn't subject to the channel mute/DND
    filter. No-op if the channel layer is unavailable.
    """
    channel_layer = get_channel_layer()
    if not channel_layer:
        return
    try:
        async_to_sync(channel_layer.group_send)(f'user_{user_id}', {
            'type': 'notification',
            'kind': 'notice',
            'channel_id': 0,
            'message_id': 0,
            'title': title,
            'body': body,
            'link': link,
            'sender': sender,
            'content': content,
            'channel_name': '',
        })
    except Exception:
        pass
