"""
Scheduler module for handling scheduled messages using APScheduler.
"""
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.executors.pool import ThreadPoolExecutor
from django_apscheduler.jobstores import DjangoJobStore
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync
from django.utils import timezone
from .templatetags.chat_extras import iso_utc

logger = logging.getLogger(__name__)

# Global scheduler instance
_scheduler = None


def get_scheduler():
    """Get or create the scheduler instance."""
    global _scheduler
    if _scheduler is None:
        _scheduler = BackgroundScheduler(
            timezone=timezone.get_current_timezone(),
            executors={
                'default': ThreadPoolExecutor(max_workers=5)
            },
            job_defaults={
                'coalesce': False,
                'max_instances': 3
            }
        )
        _scheduler.add_jobstore(DjangoJobStore(), "default")
    return _scheduler


def send_scheduled_message(scheduled_message_id):
    """
    Job function executed at the scheduled time.
    Creates the actual message and broadcasts it via WebSocket.
    """
    from .models import ScheduledMessage, Message

    sm = None
    try:
        sm = ScheduledMessage.objects.get(id=scheduled_message_id, status='pending')

        # Create the actual message in the database
        msg = Message.objects.create(
            channel=sm.channel,
            user=sm.user,
            content=sm.content
        )

        # Broadcast via channel layer to all connected clients
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                f'chat_{sm.channel.id}',
                {
                    'type': 'chat_message',
                    'id': msg.id,
                    'message': msg.content,
                    'user': sm.user.username,
                    'user_id': sm.user.id,
                    'is_superuser': sm.user.is_superuser,
                    'is_staff': sm.user.is_staff,
                    'timestamp': iso_utc(msg.timestamp),
                    'is_edited': False,
                    'is_pinned': False,
                    'parent_id': None,
                }
            )

        # Live unread badges for everyone else who can see the channel.
        from .activity import emit_channel_activity
        emit_channel_activity(sm.channel.id, sm.user.id)

        # Notifications for mentions, DM members and channel members, the same
        # as messages sent live.
        from .notifications import notify_new_message
        notify_new_message(msg)

        # Mark as sent
        sm.status = 'sent'
        sm.sent_at = timezone.now()
        sm.save()
        logger.info(f"Scheduled message {scheduled_message_id} sent successfully")

    except ScheduledMessage.DoesNotExist:
        logger.warning(f"Scheduled message {scheduled_message_id} not found or already processed")
    except Exception as e:
        logger.error(f"Error sending scheduled message {scheduled_message_id}: {e}")
        if sm:
            sm.status = 'failed'
            sm.error_message = str(e)
            sm.save()


# A connection whose liveness timestamp is older than this is treated as dead.
# Must match chat.consumers.PRESENCE_TTL_SECONDS.
PRESENCE_TTL_SECONDS = 150


def _sync_redis():
    import redis
    from .redis_config import redis_params
    try:
        client = redis.Redis(**redis_params())
        client.ping()
        return client
    except Exception:
        return None


def reap_stale_presence():
    """Mark users offline whose connections stopped heartbeating.

    Presence is otherwise only cleared on a clean WebSocket disconnect, so an
    unclean drop (sleep, crash, network loss) would leave a user "online"
    forever. This expires those zombie connections.
    """
    import time
    r = _sync_redis()
    if not r:
        return
    try:
        cutoff = time.time() - PRESENCE_TTL_SECONDS
        stale = r.zrangebyscore('conn_alive', '-inf', cutoff)
    except Exception:
        return
    if not stale:
        return

    from .models import UserStatus
    channel_layer = get_channel_layer()
    now_offline = set()
    for conn in stale:
        conn = conn.decode() if isinstance(conn, bytes) else conn
        uid = r.hget('conn_user', conn)
        r.zrem('conn_alive', conn)
        r.hdel('conn_user', conn)
        if uid is None:
            continue
        uid = uid.decode() if isinstance(uid, bytes) else uid
        r.srem(f'user_conns_{uid}', conn)
        if r.scard(f'user_conns_{uid}') == 0:
            r.srem('online_users', uid)
            now_offline.add(uid)

    for uid in now_offline:
        try:
            UserStatus.objects.filter(user_id=int(uid)).update(is_online=False)
            if channel_layer:
                async_to_sync(channel_layer.group_send)(
                    'global_presence',
                    {'type': 'user_status', 'user_id': int(uid), 'status': 'offline'},
                )
        except Exception as e:
            logger.error("Presence reaper failed for user %s: %s", uid, e)
    logger.info("Presence reaper marked %d user(s) offline", len(now_offline))


def dispatch_due_messages():
    """Send any pending scheduled messages whose time has arrived.

    `cmd_schedule` runs in the web/WebSocket process and calls
    ``get_scheduler().add_job(...)`` there — but APScheduler only flushes a job
    to its jobstore when *that* process's scheduler is started, which it isn't
    in a multi-process (gunicorn) deployment. So we don't rely on those jobs:
    this sweep, run by the single scheduler process on a short interval, is the
    source of truth for delivery. ``send_scheduled_message`` filters on
    ``status='pending'`` so it's safe even if an in-process date job also fires
    (single-process dev), making delivery idempotent across both paths.
    """
    from .models import ScheduledMessage

    due = ScheduledMessage.objects.filter(
        status='pending', scheduled_for__lte=timezone.now(),
    ).values_list('id', flat=True)
    for sm_id in list(due):
        send_scheduled_message(sm_id)


def reset_presence_on_startup():
    """A restart kills every live socket, so all presence state is stale. Clear it
    so nobody is shown online until they reconnect (and start heartbeating)."""
    r = _sync_redis()
    if r:
        try:
            r.delete('online_users', 'conn_alive', 'conn_user')
            for key in r.scan_iter('user_conns_*'):
                r.delete(key)
        except Exception as e:
            logger.warning("Presence startup reset (redis) failed: %s", e)
    try:
        from .models import UserStatus
        UserStatus.objects.filter(is_online=True).update(is_online=False)
    except Exception as e:
        logger.warning("Presence startup reset (db) failed: %s", e)


def start_scheduler():
    """Start the background scheduler if not already running."""
    sched = get_scheduler()
    if not sched.running:
        # Fresh process => clear stale presence, then reap on an interval.
        reset_presence_on_startup()
        sched.add_job(
            reap_stale_presence, 'interval', seconds=30,
            id='presence_reaper', replace_existing=True, max_instances=1,
        )
        # Deliver scheduled messages from the DB; works across processes
        # (see dispatch_due_messages) so it's reliable under gunicorn too.
        sched.add_job(
            dispatch_due_messages, 'interval', seconds=30,
            id='scheduled_message_dispatch', replace_existing=True, max_instances=1,
        )
        sched.start()
        logger.info("APScheduler started successfully")


def stop_scheduler():
    """Stop the scheduler gracefully."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("APScheduler stopped")
