"""Shared message-search logic used by both the HTTP search view and the
`/search` slash command, so the two can't drift apart.
"""
import datetime
import re

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import Message, Channel


def accessible_channels(user):
    """Channels the user may search. Mirrors permissions.user_can_access_channel:

    - public channels (no group, not private);
    - group channels only while the user is in that group;
    - admins (is_superuser) may search every non-DM channel;
    - private non-group channels (DMs) where the user is a member.

    Channel.members is deliberately NOT honoured for group channels: the creator
    of a group channel is added to members, but access to a group channel depends
    on group membership alone, so a user removed from the group must not keep
    finding its messages through search.
    """
    from .permissions import visible_channels_q

    return Channel.objects.filter(
        visible_channels_q(user)
        | Q(group__isnull=True, is_private=True, members=user)
    ).distinct()


def search_messages(user, query):
    """Return a Message queryset for ``query`` scoped to channels ``user`` can access.

    Supports the filters `from:`, `in:`, `after:YYYY-MM-DD`, `has:link`, and
    `has:file|attachment`, with any remaining text matched against content.
    Results are not ordered/sliced here — callers decide.
    """
    qs = Message.objects.filter(channel__in=accessible_channels(user), parent__isnull=True)

    from_match = re.search(r'from:(\S+)', query, re.IGNORECASE)
    if from_match:
        qs = qs.filter(user__username__iexact=from_match.group(1))
        query = query.replace(from_match.group(0), '')

    in_match = re.search(r'in:#?(\S+)', query, re.IGNORECASE)
    if in_match:
        qs = qs.filter(channel__name__iexact=in_match.group(1))
        query = query.replace(in_match.group(0), '')

    after_match = re.search(r'after:(\d{4}-\d{2}-\d{2})', query, re.IGNORECASE)
    if after_match:
        date_obj = parse_date(after_match.group(1))
        if date_obj:
            # Compare against the start of that day in the current timezone
            # instead of timestamp__date: on MySQL/MariaDB the __date lookup
            # compiles to CONVERT_TZ(), which returns NULL (matching nothing)
            # unless the server's timezone tables are loaded.
            start = datetime.datetime.combine(date_obj, datetime.time.min)
            if settings.USE_TZ:
                start = timezone.make_aware(start, timezone.get_current_timezone())
            qs = qs.filter(timestamp__gte=start)
        query = query.replace(after_match.group(0), '')

    has_link = re.search(r'has:link', query, re.IGNORECASE)
    if has_link:
        qs = qs.filter(content__iregex=r'https?://')
        query = query.replace(has_link.group(0), '')

    has_file = re.search(r'has:(file|attachment)', query, re.IGNORECASE)
    if has_file:
        qs = qs.filter(attachments__isnull=False).distinct()
        query = query.replace(has_file.group(0), '')

    remaining = query.strip()
    if remaining:
        qs = qs.filter(content__icontains=remaining)

    return qs


# Operator patterns stripped to leave the free-text part of a query. Kept in
# sync with the `search_messages` filters above.
_OPERATOR_PATTERNS = [
    r'from:\S+',
    r'in:#?\S+',
    r'after:\d{4}-\d{2}-\d{2}',
    r'has:link',
    r'has:(?:file|attachment)',
]


def search_terms(query):
    """The free-text remainder of a query (operators removed), for highlighting.

    Mirrors what `search_messages` matches with `content__icontains`, so the
    highlighted span is exactly what the result set was filtered on.
    """
    for pat in _OPERATOR_PATTERNS:
        query = re.sub(pat, '', query, flags=re.IGNORECASE)
    return query.strip()
