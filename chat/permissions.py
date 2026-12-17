"""Centralized channel access control.

Both the HTTP views and the WebSocket consumers must agree on who may read
or post in a channel, so the rule lives in one place. The sidebar, quick
switcher and search querysets use the matching ``visible_channels_q`` helper
so list visibility can't drift from per-channel access.
"""

from django.db.models import Q


def is_dm_channel(channel):
    """A direct message is a private channel that belongs to no group."""
    return bool(channel.is_private) and channel.group_id is None


def user_can_access_channel(user, channel):
    """Return True if ``user`` is allowed to view/participate in ``channel``.

    Rules:
      - Admins (``is_superuser``) may access every non-DM channel, including
        group channels of groups they don't belong to and private group
        channels. DMs are NOT included: an admin only reaches DMs they are a
        member of, like everyone else.
      - Group-restricted channels: the user must belong to that group.
      - Private channels with no group (DMs): the user must be a member.
      - Public channels (no group, not private): anyone authenticated.
    """
    if not user.is_authenticated:
        return False

    # Admins see and can use every channel/group except other users' DMs.
    if user.is_superuser and not is_dm_channel(channel):
        return True

    # Group-restricted channel: membership in the group is required.
    if channel.group_id is not None:
        return user.groups.filter(id=channel.group_id).exists()

    # No group. Private channels (DMs) require explicit membership.
    if channel.is_private:
        return channel.members.filter(id=user.id).exists()

    # Public channel.
    return True


def visible_channels_q(user):
    """Q object (on Channel) for the non-DM channels ``user`` may see.

    Mirrors ``user_can_access_channel`` for non-DM channels. DMs are listed
    separately (``is_private=True, group__isnull=True, members=user``) and are
    never matched here, for admins or anyone else.
    """
    non_dm = Q(group__isnull=False) | Q(is_private=False)
    if user.is_authenticated and user.is_superuser:
        return non_dm
    return (Q(group__isnull=True) & Q(is_private=False)) | Q(group__in=user.groups.all())
