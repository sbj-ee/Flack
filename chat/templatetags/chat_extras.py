from django import template
from django.db.models import Count
from django.utils import timezone as djtz
from django.utils.html import escape
from django.utils.safestring import mark_safe
from datetime import datetime
import os
import re

register = template.Library()


@register.filter
def highlight(text, term):
    """HTML-escape ``text`` and wrap case-insensitive occurrences of ``term``
    in <mark>. Used to highlight search matches. Returns safe HTML."""
    if not text:
        return ''
    escaped = escape(text)
    term = (term or '').strip()
    if not term:
        return mark_safe(escaped)
    # Match against the escaped text using the escaped term, so entities line up.
    pattern = re.escape(escape(term))
    return mark_safe(re.sub(f'({pattern})', r'<mark>\1</mark>', escaped, flags=re.IGNORECASE))


def _to_tz(value, tz_name=''):
    """Render a stored timestamp in the viewer's timezone.

    Naive timestamps (USE_TZ=False) are assumed to be in the server's local
    zone; `astimezone()` attaches that zone. An explicit `tz_name` (IANA, e.g.
    'America/Chicago') then converts to the user's chosen zone; blank leaves it
    in server-local time.
    """
    try:
        if value.tzinfo is None:
            value = value.astimezone()  # naive -> aware in server-local tz
        if tz_name:
            from zoneinfo import ZoneInfo
            value = value.astimezone(ZoneInfo(tz_name))
    except Exception:
        pass
    return value


def _utc(value):
    """Return ``value`` as an aware UTC datetime (naive = current timezone)."""
    from datetime import timezone as dt_timezone
    if djtz.is_naive(value):
        value = djtz.make_aware(value, djtz.get_current_timezone())
    return value.astimezone(dt_timezone.utc)


def iso_utc(value):
    """ISO-8601 UTC string for a datetime, e.g. '2026-12-17T18:41:00.123456+00:00'.

    Used for WebSocket/JSON payloads and <time datetime="..."> attributes so
    the browser can render the instant in the viewer's own timezone.
    """
    if not value:
        return ''
    return _utc(value).isoformat()


@register.filter
def utc_iso(value):
    return iso_utc(value)


@register.filter
def utc_time(value):
    """No-JS fallback for chat message times: '6:41 PM UTC'."""
    if not value:
        return ''
    return _utc(value).strftime('%-I:%M %p') + ' UTC'


@register.filter
def utc_datetime(value):
    """No-JS fallback for list timestamps: 'Dec 17, 2026, 6:41 PM UTC'."""
    if not value:
        return ''
    v = _utc(value)
    return v.strftime('%b %-d, %Y, ') + v.strftime('%-I:%M %p') + ' UTC'


@register.filter
def utc_date(value):
    """No-JS fallback for date-only spots: 'Dec 17, 2026 UTC'."""
    if not value:
        return ''
    return _utc(value).strftime('%b %-d, %Y') + ' UTC'


@register.filter
def utc_full(value):
    """No-JS fallback tooltip: 'Thursday, December 17, 2026 at 6:41 PM UTC'."""
    if not value:
        return ''
    v = _utc(value)
    return v.strftime('%A, %B %-d, %Y at ') + v.strftime('%-I:%M %p') + ' UTC'


def _now(tz_name=''):
    now = datetime.now().astimezone()
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            now = now.astimezone(ZoneInfo(tz_name))
        except Exception:
            pass
    return now


@register.filter
def msg_time(value, tz_name=''):
    """Compact, human-friendly message time in the viewer's timezone.

    Today -> '3:42 PM'; this year -> 'Jun 9, 3:42 PM';
    older -> 'Jun 9, 2025, 3:42 PM'.
    """
    if not value:
        return ''
    value = _to_tz(value, tz_name)
    now = _now(tz_name)
    time_str = value.strftime('%-I:%M %p')
    if value.date() == now.date():
        return time_str
    if value.year == now.year:
        return value.strftime('%b %-d, ') + time_str
    return value.strftime('%b %-d, %Y, ') + time_str


@register.filter
def msg_time_full(value, tz_name=''):
    """Full timestamp for hover tooltips, e.g. 'Monday, June 9, 2025 at 3:42 PM'."""
    if not value:
        return ''
    value = _to_tz(value, tz_name)
    return value.strftime('%A, %B %-d, %Y at %-I:%M %p')


@register.filter
def day_key(value, tz_name=''):
    """Stable per-day key (YYYY-MM-DD) in the viewer's timezone, for date dividers."""
    if not value:
        return ''
    return _to_tz(value, tz_name).strftime('%Y-%m-%d')

@register.filter
def group_reactions(reactions):
    """
    Groups a list of Reaction objects by emoji.
    Returns a dictionary: {'emoji': count}
    Actually, to make it iterable in template easily:
    [{'emoji': '👍', 'count': 5, 'users': [...]}, ...]
    """
    counts = {}
    for reaction in reactions:
        if reaction.emoji not in counts:
            counts[reaction.emoji] = {'emoji': reaction.emoji, 'count': 0, 'user_ids': []}
        counts[reaction.emoji]['count'] += 1
        counts[reaction.emoji]['user_ids'].append(reaction.user.id)
    
    return counts.values()

@register.filter
def user_reacted(reactions, user):
    """
    Returns true if user has reacted in this list. 
    This is naive; better to check in the grouped dict.
    """
    return any(r.user.id == user.id for r in reactions)

@register.filter
def get_dm_user(channel, current_user):
    """
    Returns the 'other' user object in a DM channel.
    If it's a self-DM (only current_user in members), returns current_user.
    """
    members = list(channel.members.all())
    for member in members:
        if member.id != current_user.id:
            return member
    # Fallback: if there's only one member and it's the current user, return them
    if members:
        return members[0]
    return None

@register.filter
def get_dm_name(channel, current_user):
    user = get_dm_user(channel, current_user)
    return user.username if user else channel.name

@register.filter
def is_image(filename):
    """
    Checks if a filename has an image extension.
    """
    if not filename:
        return False
    ext = os.path.splitext(filename)[1].lower()
    return ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg']

import redis
r = None
try:
    from chat.redis_config import redis_params
    r = redis.Redis(**redis_params())
    # Lazy connection, but let's assume it works until used, or we could ping.
    # We won't ping on module load to avoid startup delay/error, we will handle usage.
except Exception:
    pass

@register.filter
def is_online(user):
    # Check Redis first (Source of Truth for real-time)
    if r:
        try:
            # Check if user ID is in Redis set 'online_users'
            # Convert ID to string just in case, though Redis stores/returns bytes usually?
            # sismember handles int/str key.
            if r.sismember('online_users', user.id or 0):
                return True
        except Exception:
            pass

    # Fallback to DB (Prefetched or Query)
    try:
        if hasattr(user, 'status'):
            return user.status.is_online
    except Exception:
        pass
    
    # Final fallback if not prefetched and Redis failed/empty
    from chat.models import UserStatus
    status = UserStatus.objects.filter(user=user).first()
    return status.is_online if status else False

@register.filter
def get_item(dictionary, key):
    return dictionary.get(key)


@register.filter
def http_url(value):
    """Return value if it is an absolute http(s) URL, otherwise an empty string."""
    from ..utils import safe_http_url
    return safe_http_url(value) or ''
