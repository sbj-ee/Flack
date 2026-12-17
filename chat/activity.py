"""Live unread-badge notifications (the channel_activity event).

Whenever a new message is created (WebSocket new_message, the HTTP
send_message upload path, or a scheduled message), a lightweight
channel_activity event goes to the global_presence group, which both
GlobalPresenceConsumer and ChatConsumer join. Each consumer then decides
server-side whether its user may hear about that channel (see
BasePresenceConsumer.channel_activity): the sender, users who muted the
channel and users without access never receive it, so private/group/DM channel
ids are not leaked.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

GLOBAL_GROUP = 'global_presence'


def activity_event(channel_id, sender_id):
    return {
        'type': 'channel_activity',
        'channel_id': int(channel_id),
        'sender_id': int(sender_id),
    }


def emit_channel_activity(channel_id, sender_id):
    """Synchronous emit for HTTP views and the scheduler. Never raises."""
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        async_to_sync(layer.group_send)(GLOBAL_GROUP, activity_event(channel_id, sender_id))
    except Exception:
        logger.exception("Could not broadcast channel_activity")
