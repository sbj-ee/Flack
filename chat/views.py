import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.template.loader import render_to_string
from .templatetags.chat_extras import iso_utc
from .models import Channel, Message
from django.http import JsonResponse
from django.conf import settings

logger = logging.getLogger(__name__)

# Number of top-level messages loaded per page (initial render and scroll-up).
MESSAGE_PAGE_SIZE = 50
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync

from .forms import MessageForm, ChannelForm, RegistrationForm
from .permissions import user_can_access_channel, visible_channels_q
from .events import log_user_event, client_ip
from . import app_settings
from .search import search_messages as search_messages_qs
from .limits import check_rate_sync, MAX_MESSAGE_LENGTH

import redis as _redis_lib
try:
    from .redis_config import redis_params
    _sync_redis = _redis_lib.Redis(**redis_params())
except Exception:
    _sync_redis = None

from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from django.db.models import Q, Count, F
import re
from django.utils import timezone
from .models import ChannelReadState, UserStatus, Contact, InviteToken

def health(request):
    """Liveness/readiness probe for load balancers, uptime monitors and systemd.

    Checks the database and Redis. Returns 200 when both are reachable, else
    503, with per-component detail. Unauthenticated and exempt from the age
    gate / geofence (see chat/middleware.py).
    """
    import os
    from django.db import connection

    components = {}
    healthy = True

    try:
        with connection.cursor() as cur:
            cur.execute('SELECT 1')
            cur.fetchone()
        components['database'] = 'ok'
    except Exception:
        components['database'] = 'down'
        healthy = False

    try:
        from .redis_config import redis_params
        client = _redis_lib.Redis(
            socket_connect_timeout=1, socket_timeout=1, **redis_params()
        )
        client.ping()
        components['redis'] = 'ok'
    except Exception:
        components['redis'] = 'down'
        healthy = False

    return JsonResponse(
        {
            'status': 'ok' if healthy else 'unhealthy',
            'components': components,
            'version': os.environ.get('FLACK_VERSION') or settings.APP_VERSION,
        },
        status=200 if healthy else 503,
    )


def calculate_unread_counts(user, channels):
    """
    Returns a dictionary {channel_id: unread_count}.

    Computed in a single aggregate query (plus the read-state lookup) rather than
    one COUNT per channel: messages newer than the channel's last_read are unread,
    and every message counts for a channel never opened.
    """
    channels = list(channels)
    if not channels:
        return {}

    channel_ids = [c.id for c in channels]
    read_states = {
        rs.channel_id: rs.last_read_at
        for rs in ChannelReadState.objects.filter(user=user, channel_id__in=channel_ids)
    }

    unread_q = Q()
    for channel_id in channel_ids:
        last_read = read_states.get(channel_id)
        if last_read:
            unread_q |= Q(channel_id=channel_id, timestamp__gt=last_read)
        else:
            unread_q |= Q(channel_id=channel_id)

    counts = {
        row['channel_id']: row['n']
        for row in Message.objects.filter(unread_q).values('channel_id').annotate(n=Count('id'))
    }
    return {channel_id: counts.get(channel_id, 0) for channel_id in channel_ids}


def muted_channel_ids(user):
    """Ids of channels the user has muted."""
    from .models import ChannelMute
    return set(ChannelMute.objects.filter(user=user).values_list('channel_id', flat=True))


def visible_unread_total(unread_counts, muted_ids, exclude_channel_id=None):
    """Sum of unread counts, skipping muted channels and an optional channel."""
    return sum(
        n for cid, n in unread_counts.items()
        if cid not in muted_ids and cid != exclude_channel_id
    )

@login_required
def channel_list(request):
    # Public channels (no group) or channels in user's groups, excluding private non-group channels (DMs)
    public_group_channels = Channel.objects.filter(
        visible_channels_q(request.user)
    ).distinct()

    # Direct Messages: Private, no group, member
    dms = Channel.objects.filter(
        is_private=True,
        group__isnull=True,
        members=request.user
    ).prefetch_related('members')

    # Users for the "Start DM" modal (exclude self)
    users = User.objects.exclude(id=request.user.id).select_related('status')

    # Private contact list (owner-only).
    contacts = Contact.objects.filter(owner=request.user).select_related(
        'contact_user', 'contact_user__status'
    )
    contact_ids = set(contacts.values_list('contact_user_id', flat=True))

    # Calculate unread counts
    all_channels = list(public_group_channels) + list(dms)
    unread_counts = calculate_unread_counts(request.user, all_channels)
    muted_ids = muted_channel_ids(request.user)
    # Muted channels keep their own count out of the badges and the total.
    total_unread_count = visible_unread_total(unread_counts, muted_ids)

    return render(request, 'chat/channel_list.html', {
        'channels': public_group_channels,
        'dms': dms,
        'users': users,
        'contacts': contacts,
        'contact_ids': contact_ids,
        'unread_counts': unread_counts,
        'total_unread_count': total_unread_count,
        'muted_channel_ids': muted_ids,
    })


@login_required
def toggle_contact(request, user_id):
    """Add or remove a user from the requester's private contact list."""
    if request.method != 'POST':
        return redirect('channel_list')
    if user_id == request.user.id:
        messages.error(request, "You can't add yourself as a contact.")
        return redirect('channel_list')

    other = get_object_or_404(User, id=user_id)
    contact, created = Contact.objects.get_or_create(
        owner=request.user, contact_user=other
    )
    if created:
        messages.success(request, f"Added {other.username} to your contacts.")
    else:
        contact.delete()
        messages.success(request, f"Removed {other.username} from your contacts.")
    return redirect('channel_list')


@login_required
def start_dm(request, user_id):
    other_user = get_object_or_404(User, id=user_id)

    # Check if DM exists
    # A DM is a private channel with EXACTLY these two members
    # Finding exact match with M2M is slightly complex, but we can iterate or use intersect logic
    # Simplified approach: Look for private channels containing current user, then filter by other user.

    candidates = Channel.objects.filter(
        is_private=True,
        group__isnull=True,
        members=request.user
    ).filter(members=other_user)

    # Further filter for count=2 to avoid group DMs if we ever have them?
    # For now, just take the first matching one
    if candidates.exists():
        return redirect('chat_room', channel_id=candidates.first().id)

    # Starting a new DM creates a channel, so it requires POST (CSRF-protected).
    # A GET for a DM that doesn't exist yet just returns to the channel list.
    if request.method != 'POST':
        return redirect('channel_list')

    # Create new DM
    # Name isn't strictly used for display in DMs usually, but we need one.
    # We'll calculate display name in template.
    chat_name = f"DM: {request.user.username} & {other_user.username}"
    channel = Channel.objects.create(name=chat_name, is_private=True)
    channel.members.add(request.user, other_user)

    # Notify the other user about the new DM
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        f"user_{other_user.id}",
        {
            'type': 'channel_created',
            'channel_id': channel.id,
            'channel_name': chat_name,
            'created_by': request.user.username,
            'created_by_id': request.user.id,
            'is_dm': True
        }
    )

    return redirect('chat_room', channel_id=channel.id)

from django.utils.dateparse import parse_date
from .forms import UserProfileForm

def _invite_error_page(request, error_key):
    from .invites import INVITE_ERRORS
    return render(request, 'chat/invite_invalid.html', {
        'invite_error': INVITE_ERRORS.get(error_key, INVITE_ERRORS['invalid']),
    }, status=200)


def register(request):
    from .invites import lookup_invite, consume_invite

    # An invite token may arrive in the query string (GET) or the hidden field (POST).
    if request.method == 'POST':
        raw_invite = (request.POST.get('invite') or '').strip()
    else:
        raw_invite = (request.GET.get('invite') or '').strip()

    invite = None
    if raw_invite:
        invite, invite_error = lookup_invite(raw_invite)
        if invite_error:
            return _invite_error_page(request, invite_error)
    elif not app_settings.get('registration_enabled', False):
        messages.error(request, "Registration is currently disabled.")
        return redirect('login')

    invite_ctx = {'invite_token': raw_invite} if invite is not None else {}

    if request.method == 'POST':
        # Throttle sign-ups per IP to blunt automated account-creation spam.
        from .limits import register_allowed
        if not register_allowed(client_ip(request)):
            messages.error(request, "Too many sign-up attempts. Please try again later.")
            return render(request, 'chat/register.html', {'form': RegistrationForm(), **invite_ctx})
        form = RegistrationForm(request.POST)
        if form.is_valid():
            from django.db import transaction
            invite_failed = None
            user = None
            with transaction.atomic():
                if invite is not None:
                    # Row lock where the database supports it; the conditional
                    # UPDATE in consume_invite() guarantees single use everywhere.
                    list(InviteToken.objects.select_for_update().filter(pk=invite.pk))
                user = form.save()
                if invite is not None and not consume_invite(invite.pk, user):
                    invite_failed = True
                    transaction.set_rollback(True)
                    user = None
            if invite_failed:
                _, err = lookup_invite(raw_invite)
                return _invite_error_page(request, err or 'used')
            # Persist the verified birth date and location on the status profile.
            UserStatus.objects.update_or_create(
                user=user,
                defaults={
                    'birth_date': form.cleaned_data['birth_date'],
                    'gender': form.cleaned_data['gender'],
                    'city': form.cleaned_data['city'],
                    'state': form.cleaned_data['state'],
                },
            )
            log_user_event(
                'user_registered', request, user=user,
                age_ack='21+',
                city=form.cleaned_data['city'],
                state=form.cleaned_data['state'],
                **({'invite_id': invite.pk} if invite is not None else {}),
            )
            login(request, user)
            return redirect('channel_list')
    else:
        form = RegistrationForm()
    # Password-strength errors (Django attaches them to password2), listed in
    # the alert banner at the top of the form.
    password_errors = []
    if form.is_bound:
        for err in form.errors.as_data().get('password1', []):
            for msg in err.messages:
                if msg not in password_errors:
                    password_errors.append(msg)
    return render(request, 'chat/register.html', {'form': form, 'password_errors': password_errors, **invite_ctx})

def age_gate(request):
    """One-time 21+ acknowledgment splash shown before site entry.

    Confirming sets a cookie (remembered ~30 days) and returns the visitor to
    wherever they were headed; declining shows a blocked message.
    """
    from django.utils.http import url_has_allowed_host_and_scheme
    from .middleware import AGE_GATE_COOKIE, AGE_GATE_MAX_AGE

    next_url = request.POST.get('next') or request.GET.get('next') or '/'
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = '/'

    if request.method == 'POST':
        if request.POST.get('confirm') == 'yes':
            log_user_event('age_gate_confirmed', request)
            response = redirect(next_url)
            response.set_cookie(
                AGE_GATE_COOKIE, '1',
                max_age=AGE_GATE_MAX_AGE,
                httponly=True,
                secure=not settings.DEBUG,
                samesite='Lax',
            )
            return response
        # Declined — do not set the cookie.
        log_user_event('age_gate_declined', request)
        return render(request, 'chat/age_gate.html', {'declined': True, 'next': next_url})

    return render(request, 'chat/age_gate.html', {'next': next_url})


@login_required
def chat_room(request, channel_id):
    channel = get_object_or_404(Channel, id=channel_id)

    # Check permission before touching read state: Public, or User in Group,
    # or User in Members (for DMs).
    if not user_can_access_channel(request.user, channel):
        return redirect('channel_list')

    # Capture the previous read position before advancing it, so we can show an
    # "unread" divider before the first message the user hasn't seen yet.
    _prev_state = ChannelReadState.objects.filter(user=request.user, channel=channel).first()
    last_read_at = _prev_state.last_read_at if _prev_state else None

    # Update Read State
    ChannelReadState.objects.update_or_create(
        user=request.user,
        channel=channel,
        defaults={'last_read_at': timezone.now()}
    )
    
    # Get sidebar data with unread counts
    public_group_channels = Channel.objects.filter(
        visible_channels_q(request.user)
    ).distinct()

    dms = Channel.objects.filter(
        is_private=True,
        group__isnull=True,
        members=request.user
    ).prefetch_related('members')
    
    all_channels = list(public_group_channels) + list(dms)
    unread_counts = calculate_unread_counts(request.user, all_channels)

    # Force unread count to 0 for current channel in context
    unread_counts[channel.id] = 0

    # Unread messages waiting in the user's OTHER channels (muted excluded),
    # shown as a badge on "Back to Channels".
    muted_ids = muted_channel_ids(request.user)
    other_unread_count = visible_unread_total(unread_counts, muted_ids, exclude_channel_id=channel.id)

    # Only load the most recent page of messages; older ones are lazy-loaded on
    # scroll-up via load_older_messages. Fetch newest-first then reverse to show
    # oldest→newest, grabbing one extra to know whether older messages exist.
    base_qs = channel.messages.filter(parent__isnull=True).annotate(
        reply_count=Count('replies')
    ).select_related('user', 'user__status').prefetch_related(
        'attachments', 'reactions', 'reactions__user', 'link_previews'
    )
    recent = list(base_qs.order_by('-id')[:MESSAGE_PAGE_SIZE + 1])
    has_older = len(recent) > MESSAGE_PAGE_SIZE
    recent = recent[:MESSAGE_PAGE_SIZE]
    recent.reverse()
    messages = recent
    oldest_id = messages[0].id if messages else ''

    # First message (from someone else) newer than the last read position — the
    # "New messages" divider is rendered right before it.
    first_unread_id = None
    if last_read_at:
        for m in messages:
            if m.timestamp > last_read_at and m.user_id != request.user.id:
                first_unread_id = m.id
                break

    # Usernames offered by the @mention autocomplete (everyone but the
    # current user, matching the server-side mention parser).
    mention_users = list(
        User.objects.exclude(id=request.user.id)
        .order_by('username')
        .values_list('username', flat=True)
    )

    from .models import ChannelMute, MessageBookmark
    is_muted = ChannelMute.objects.filter(user=request.user, channel=channel).exists()

    # Which of the rendered messages the viewer has bookmarked (drives the 🔖
    # button's saved state on initial render).
    bookmarked_ids = set(
        MessageBookmark.objects.filter(user=request.user, message__in=messages)
        .values_list('message_id', flat=True)
    )

    # Slash commands offered by the "/" autocomplete.
    from . import commands as _commands
    slash_commands = [
        {'name': c.name, 'description': c.description, 'usage': c.usage}
        for c in sorted(_commands.COMMANDS.values(), key=lambda c: c.name)
    ]

    context = {
        'channel': channel,
        'messages': messages,
        'channels': public_group_channels,
        'dms': dms,
        'unread_counts': unread_counts,
        'other_unread_count': other_unread_count,
        'muted_channel_ids': muted_ids,
        'mention_users': mention_users,
        'slash_commands': slash_commands,
        'is_muted': is_muted,
        'bookmarked_ids': bookmarked_ids,
        'first_unread_id': first_unread_id,
        'has_older': has_older,
        'oldest_id': oldest_id,
        'max_message_length': MAX_MESSAGE_LENGTH,
    }
    return render(request, 'chat/chat_room.html', context)


@login_required
def load_older_messages(request, channel_id):
    """Return a page of messages older than ?before=<id> as rendered HTML, for
    the chat's scroll-up infinite history."""
    channel = get_object_or_404(Channel, id=channel_id)
    if not user_can_access_channel(request.user, channel):
        return JsonResponse({'error': 'forbidden'}, status=403)
    try:
        before = int(request.GET.get('before'))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'invalid cursor'}, status=400)

    qs = channel.messages.filter(parent__isnull=True, id__lt=before).annotate(
        reply_count=Count('replies')
    ).select_related('user', 'user__status').prefetch_related(
        'attachments', 'reactions', 'reactions__user', 'link_previews'
    ).order_by('-id')

    page = list(qs[:MESSAGE_PAGE_SIZE + 1])
    has_older = len(page) > MESSAGE_PAGE_SIZE
    page = page[:MESSAGE_PAGE_SIZE]
    page.reverse()  # oldest→newest for prepending

    from .models import MessageBookmark
    bookmarked_ids = set(
        MessageBookmark.objects.filter(user=request.user, message__in=page)
        .values_list('message_id', flat=True)
    )

    html = ''.join(
        render_to_string(
            'chat/_message.html',
            {'message': m, 'bookmarked_ids': bookmarked_ids},
            request=request,
        )
        for m in page
    )
    return JsonResponse({
        'html': html,
        'has_older': has_older,
        'oldest_id': page[0].id if page else None,
    })

@login_required
def send_message(request):
    if request.method == 'POST':
        # Throttle the HTTP send path too (shares the per-user window with WS).
        if not check_rate_sync(_sync_redis, request.user.id):
            return JsonResponse(
                {'success': False, 'error': 'Sending too quickly. Please slow down.'},
                status=429,
            )
        form = MessageForm(request.POST, request.FILES)
        if form.is_valid():
            message = form.save(commit=False)
            # Access control: don't let a user post into a channel they can't reach.
            if not user_can_access_channel(request.user, message.channel):
                return JsonResponse({'success': False, 'error': 'forbidden'}, status=403)
            message.user = request.user
            # Optional thread parent so file uploads can post into a thread.
            parent_id = request.POST.get('parent_id')
            if parent_id:
                try:
                    parent = Message.objects.get(id=parent_id, channel=message.channel)
                    # Threads are one level deep: replying to a reply attaches
                    # to the top-level parent (same as /api/v1).
                    if parent.parent_id is not None:
                        parent = parent.parent
                    message.parent = parent
                except (Message.DoesNotExist, ValueError, TypeError):
                    pass
            message.save()

            # Handle attachment
            attachment = request.FILES.get('attachment')
            attachment_data = None
            if attachment:
                from .models import FileAttachment
                att = FileAttachment.objects.create(message=message, file=attachment)
                attachment_data = {
                    'url': att.file.url,
                    'name': att.file.name.split('/')[-1]
                }
            
            # Broadcast to channel layer
            channel_layer = get_channel_layer()
            channel = message.channel
            async_to_sync(channel_layer.group_send)(
                f'chat_{channel.id}',
                {
                    'type': 'chat_message',
                    'id': message.id,
                    'message': message.content,
                    'user': message.user.username,
                    'user_id': message.user.id,
                    'is_superuser': message.user.is_superuser,
                    'is_staff': message.user.is_staff,
                    'timestamp': iso_utc(message.timestamp),
                    'attachment': attachment_data,
                    'parent_id': message.parent_id,
                }
            )
            # The sender is looking at this channel (or its thread), so it is read.
            ChannelReadState.objects.update_or_create(
                user=request.user, channel=channel,
                defaults={'last_read_at': timezone.now()},
            )
            from .activity import emit_channel_activity
            emit_channel_activity(channel.id, request.user.id)

            # Notify recipients (mentions, DM members, channel members), so
            # messages sent over HTTP (e.g. file uploads) reach recipients
            # like WebSocket messages do. One notification per recipient.
            from .notifications import notify_new_message
            notify_new_message(
                message,
                attachment_name=attachment_data['name'] if attachment_data else '',
            )

            return JsonResponse({'success': True})
        # Report why the upload/message was rejected so the client can show it.
        errors = []
        for field_errors in form.errors.values():
            errors.extend(str(e) for e in field_errors)
        return JsonResponse({'success': False, 'error': ' '.join(errors) or 'Invalid message.'}, status=400)
    return JsonResponse({'success': False, 'error': 'POST required.'}, status=405)


@login_required
def toggle_mute(request, channel_id):
    """Toggle whether the current user has muted notifications for a channel."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required.'}, status=405)
    channel = get_object_or_404(Channel, id=channel_id)
    if not user_can_access_channel(request.user, channel):
        return JsonResponse({'error': 'forbidden'}, status=403)
    from .models import ChannelMute
    existing = ChannelMute.objects.filter(user=request.user, channel=channel).first()
    if existing:
        existing.delete()
        muted = False
    else:
        ChannelMute.objects.create(user=request.user, channel=channel)
        muted = True
    return JsonResponse({'muted': muted})


@login_required
def request_group_access(request):
    """Let a user request to be added to a group; admins review it."""
    from .models import GroupAccessRequest, GroupBan as _GroupBan

    my_group_ids = set(request.user.groups.values_list('id', flat=True))
    banned_ids = set(_GroupBan.objects.filter(user=request.user).values_list('group_id', flat=True))
    pending_ids = set(
        GroupAccessRequest.objects.filter(user=request.user, status='pending')
        .values_list('group_id', flat=True)
    )

    if request.method == 'POST':
        group = Group.objects.filter(id=request.POST.get('group')).first()
        note = (request.POST.get('message') or '').strip()[:1000]
        if not group:
            messages.error(request, "Please choose a group.")
        elif group.id in my_group_ids:
            messages.error(request, "You're already a member of that group.")
        elif group.id in banned_ids:
            messages.error(request, "You can't request access to that group.")
        elif group.id in pending_ids:
            messages.error(request, "You already have a pending request for that group.")
        else:
            GroupAccessRequest.objects.create(user=request.user, group=group, message=note)
            log_user_event('group_access_requested', request, group=group.name)
            # Ping admins in real time.
            from .notifications import notify_user
            for admin in User.objects.filter(is_superuser=True):
                notify_user(
                    admin.id,
                    title='Group Request',
                    body=f'{request.user.username} requested access to {group.name}',
                    content=note,
                    link='/custom_admin/',
                )
            messages.success(request, f"Requested access to {group.name}. An admin will review it.")
            return redirect('request_group_access')

    available_groups = Group.objects.exclude(
        id__in=my_group_ids | banned_ids | pending_ids
    ).order_by('name')
    my_requests = GroupAccessRequest.objects.filter(user=request.user).select_related('group', 'resolved_by')[:25]
    return render(request, 'chat/request_group_access.html', {
        'available_groups': available_groups,
        'my_requests': my_requests,
    })


@login_required
def create_channel(request):
    if request.method == 'POST':
        form = ChannelForm(request.POST, user=request.user)
        if form.is_valid():
            channel = form.save()
            channel.members.add(request.user)
            return redirect('channel_list')
    else:
        form = ChannelForm(user=request.user)
    return render(request, 'chat/create_channel.html', {'form': form})

@login_required
def edit_channel(request, channel_id):
    try:
        channel = Channel.objects.get(id=channel_id)
    except Channel.DoesNotExist:
        return redirect('channel_list')

    # Authorization Check:
    # Only allow editing if user is a superuser
    if not request.user.is_superuser:
         messages.error(request, "Only admins can edit channels.")
         return redirect('chat_room', channel_id=channel.id)

    if request.method == 'POST':
        form = ChannelForm(request.POST, instance=channel, user=request.user)
        if form.is_valid():
            form.save()
            return redirect('chat_room', channel_id=channel.id)
    else:
        form = ChannelForm(instance=channel, user=request.user)
    
    return render(request, 'chat/edit_channel.html', {'form': form, 'channel': channel})

@login_required
def delete_channel(request, channel_id):
    channel = get_object_or_404(Channel, id=channel_id)

    # Check permissions: superusers can delete any channel,
    # DM members can delete their own DMs
    is_dm = channel.is_private and not channel.group
    is_dm_member = is_dm and channel.members.filter(id=request.user.id).exists()

    if not request.user.is_superuser and not is_dm_member:
        messages.error(request, "Only admins can delete channels.")
        return redirect('edit_channel', channel_id=channel.id)

    if request.method == 'POST':
        name = channel.name
        member_ids = list(channel.members.values_list('id', flat=True))
        if channel.group_id is not None:
            member_ids += list(channel.group.user_set.values_list('id', flat=True))
        member_ids = list(dict.fromkeys(member_ids))

        # Notify all members before deleting
        channel_layer = get_channel_layer()
        for member_id in member_ids:
            async_to_sync(channel_layer.group_send)(
                f"user_{member_id}",
                {
                    'type': 'channel_deleted',
                    'channel_id': channel_id,
                    'channel_name': name,
                    'deleted_by': request.user.username
                }
            )

        channel.delete()
        if is_dm:
            messages.success(request, "Conversation deleted.")
        else:
            messages.success(request, f"Channel #{name} deleted.")
        return redirect('channel_list')

    return redirect('chat_room', channel_id=channel.id)


from django.contrib.auth.models import User, Group
from django.contrib import messages
from .models import GroupBan

from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

@login_required
def custom_admin(request):
    if not request.user.is_superuser:
        return redirect('channel_list')
    
    # Most recently active users first; those who have never logged in sort last.
    user_list = User.objects.all().select_related('status').order_by(
        F('last_login').desc(nulls_last=True), '-date_joined'
    )
    groups = Group.objects.all().prefetch_related('channels')
    all_channels = Channel.objects.all().order_by('name')
    
    query = request.GET.get('q', '')
    if query:
        user_list = user_list.filter(username__icontains=query)

    # User-selectable page size, validated against a fixed allowlist.
    per_page_options = [10, 25, 50, 100]
    try:
        per_page = int(request.GET.get('per_page', 10))
    except (TypeError, ValueError):
        per_page = 10
    if per_page not in per_page_options:
        per_page = 10

    paginator = Paginator(user_list, per_page)
    page = request.GET.get('page')
    try:
        users = paginator.page(page)
    except PageNotAnInteger:
        users = paginator.page(1)
    except EmptyPage:
        users = paginator.page(paginator.num_pages)

    # Windowed page numbers (e.g. 1 … 4 5 6 … 12) for the pagination controls.
    page_range = paginator.get_elided_page_range(users.number, on_each_side=1, on_ends=1)

    from .models import GeofenceRule, GeofenceAllowlist, GroupAccessRequest
    from . import geofence as geofence_mod
    context = {
        'users': users,
        'page_range': page_range,
        'per_page': per_page,
        'per_page_options': per_page_options,
        'groups': groups,
        'group_requests': GroupAccessRequest.objects.filter(status='pending').select_related('user', 'group'),
        'channels': all_channels,
        'query': query,
        'geofence_enabled': app_settings.get('geofence_enabled', False),
        'geofence_rules': GeofenceRule.objects.all(),
        'geofence_allowlist': GeofenceAllowlist.objects.all(),
        'geofence_db_available': geofence_mod.get_reader() is not None,
    }
    from .invites import invite_list, EXPIRY_PRESETS
    context['invites'] = invite_list()
    context['invite_expiry_presets'] = EXPIRY_PRESETS
    from .models import OutgoingWebhook
    context['outgoing_webhooks'] = OutgoingWebhook.objects.all()
    # State from a failed create-user / reset-password POST, so the dashboard
    # can re-render with the error beside the form instead of redirecting.
    context.update(getattr(request, 'admin_form_state', None) or {})
    return render(request, 'chat/admin_dashboard.html', context)


def _render_admin_with_state(request, **state):
    request.admin_form_state = state
    return custom_admin(request)

def _username_error(username):
    """Return an error message if username isn't a valid Django username."""
    from django.contrib.auth.validators import UnicodeUsernameValidator
    if not username:
        return "Username is required."
    max_length = User._meta.get_field('username').max_length
    if len(username) > max_length:
        return f"Username must be {max_length} characters or fewer."
    try:
        UnicodeUsernameValidator()(username)
    except ValidationError:
        return "Enter a valid username. Letters, digits and @/./+/-/_ only."
    return None


@login_required
def admin_action(request):
    if not request.user.is_superuser:
        return redirect('channel_list')
        
    if request.method == 'POST':
        action = request.POST.get('action')
        user_id = request.POST.get('user_id')
        group_id = request.POST.get('group_id')
        
        try:
            if action == 'create_user':
                username = (request.POST.get('new_username') or '').strip()
                password = request.POST.get('new_password')
                errors = []
                password_invalid = False
                username_error = _username_error(username)
                if not username or not password:
                    errors.append("Username and password required")
                elif username_error:
                    errors.append(username_error)
                elif User.objects.filter(username=username).exists():
                    errors.append("Username already exists")
                else:
                    try:
                        validate_password(password, User(username=username))
                    except ValidationError as e:
                        errors.extend(e.messages)
                        password_invalid = True
                    else:
                        User.objects.create_user(username=username, password=password)
                        log_user_event('admin_create_user', request, target=username)
                        messages.success(request, f"User {username} created")
                        return redirect('custom_admin')
                # Re-render (no redirect) so the username is kept and the error
                # is shown right in the Create New User form for a quick retry.
                return _render_admin_with_state(
                    request,
                    create_username=username,
                    create_user_errors=errors,
                    create_user_password_invalid=password_invalid,
                )

            user = User.objects.get(id=user_id)
            
            if action == 'delete_user':
                if user.id == request.user.id:
                    messages.error(request, "You can't delete your own account.")
                    return redirect('custom_admin')
                username = user.username
                user.delete()
                log_user_event('admin_delete_user', request, target=username)
                messages.success(request, f"Deleted user {username}")
                return redirect('custom_admin')

            elif action == 'update_user_details':
                new_username = (request.POST.get('username') or '').strip()
                new_email = request.POST.get('email')
                username_error = _username_error(new_username)
                if username_error:
                    messages.error(request, username_error)
                    return redirect('custom_admin')
                if user.id == request.user.id:
                    if request.POST.get('is_active') != 'true':
                        messages.error(request, "You can't deactivate your own account.")
                        return redirect('custom_admin')
                    if request.POST.get('is_superuser') != 'true':
                        messages.error(request, "You can't remove your own admin role.")
                        return redirect('custom_admin')
                # 'true' from the select options
                user.is_active = request.POST.get('is_active') == 'true'
                user.is_staff = request.POST.get('is_staff') == 'true'
                user.is_superuser = request.POST.get('is_superuser') == 'true'
                
                if new_username != user.username and User.objects.exclude(id=user.id).filter(username=new_username).exists():
                    messages.error(request, "Username already exists")
                else:
                    user.username = new_username
                    user.email = new_email
                    user.save()
                    # Per-user fields stored on UserStatus.
                    override_on = request.POST.get('geofence_override') == 'true'
                    status_defaults = {'geofence_override': override_on}
                    # Birthday is optional and editable here; blank clears it.
                    birth_raw = (request.POST.get('birth_date') or '').strip()
                    if birth_raw:
                        from datetime import date as _date
                        try:
                            bd = _date.fromisoformat(birth_raw)
                            if bd > _date.today():
                                messages.error(request, "Birth date cannot be in the future.")
                            else:
                                status_defaults['birth_date'] = bd
                        except ValueError:
                            messages.error(request, "Invalid birth date.")
                    else:
                        status_defaults['birth_date'] = None
                    UserStatus.objects.update_or_create(
                        user=user,
                        defaults=status_defaults,
                    )
                    log_user_event(
                        'admin_update_user', request,
                        target=user.username, geofence_override=override_on,
                    )
                    messages.success(request, f"Updated details for {user.username}")
                return redirect('custom_admin')

            elif action == 'reset_password':
                new_password = request.POST.get('new_password')
                errors = []
                if not new_password:
                    errors.append("New password cannot be empty")
                else:
                    try:
                        validate_password(new_password, user)
                    except ValidationError as e:
                        errors.extend(e.messages)
                    else:
                        user.set_password(new_password)
                        user.save()
                        # Old API tokens must not outlive the password they
                        # were issued under.
                        from .models import APIToken
                        revoked = APIToken.objects.filter(
                            user=user, revoked_at__isnull=True,
                        ).update(revoked_at=timezone.now())
                        log_user_event('admin_reset_password', request,
                                       target=user.username, tokens_revoked=revoked)
                        messages.success(request, f"Password reset for {user.username}")
                if errors:
                    return _render_admin_with_state(
                        request,
                        reset_password_user_id=user.id,
                        reset_password_errors=errors,
                    )
                return redirect('custom_admin')

            group = Group.objects.get(id=group_id)
            
            if action == 'add':
                # Check if banned
                if GroupBan.objects.filter(user=user, group=group).exists():
                     messages.error(request, f"User {user.username} is banned from {group.name}")
                else:
                    user.groups.add(group)
                    log_user_event('admin_group_add', request, target=user.username, group=group.name)
                    messages.success(request, f"Added {user.username} to {group.name}")
            
            elif action == 'remove':
                user.groups.remove(group)
                log_user_event('admin_group_remove', request, target=user.username, group=group.name)
                messages.success(request, f"Removed {user.username} from {group.name}")
                
            elif action == 'ban':
                user.groups.remove(group)
                GroupBan.objects.get_or_create(user=user, group=group)
                log_user_event('admin_group_ban', request, target=user.username, group=group.name)
                messages.success(request, f"Banned {user.username} from {group.name}")
            
            elif action == 'unban':
                 GroupBan.objects.filter(user=user, group=group).delete()
                 log_user_event('admin_group_unban', request, target=user.username, group=group.name)
                 messages.success(request, f"Unbanned {user.username} from {group.name}")
            


        except Exception:
            logger.exception("Admin user action failed")
            messages.error(request, "Could not complete that action.")
            
    return redirect('custom_admin')

@login_required
def admin_request_action(request):
    """One-click approve/deny of a group access request (superuser only)."""
    if not request.user.is_superuser:
        return redirect('channel_list')
    if request.method == 'POST':
        from .models import GroupAccessRequest
        req = get_object_or_404(GroupAccessRequest, id=request.POST.get('request_id'))
        action = request.POST.get('action')
        if req.status != 'pending':
            messages.error(request, "That request was already resolved.")
        elif action == 'approve':
            if GroupBan.objects.filter(user=req.user, group=req.group).exists():
                messages.error(request, f"{req.user.username} is banned from {req.group.name}; can't approve.")
            else:
                req.user.groups.add(req.group)
                req.status = 'approved'
                req.resolved_by = request.user
                req.resolved_at = timezone.now()
                req.save()
                log_user_event('group_access_approved', request, target=req.user.username, group=req.group.name)
                from .notifications import notify_user
                notify_user(
                    req.user.id,
                    title='Group request approved',
                    body=f'You were added to {req.group.name}.',
                    link='/',
                )
                messages.success(request, f"Added {req.user.username} to {req.group.name}.")
        elif action == 'deny':
            req.status = 'denied'
            req.resolved_by = request.user
            req.resolved_at = timezone.now()
            req.save()
            log_user_event('group_access_denied', request, target=req.user.username, group=req.group.name)
            from .notifications import notify_user
            notify_user(
                req.user.id,
                title='Group request declined',
                body=f'Your request to join {req.group.name} was declined.',
                link='/groups/request/',
            )
            messages.success(request, f"Denied {req.user.username}'s request for {req.group.name}.")
    return redirect('custom_admin')


@login_required
def admin_group_action(request):
    if not request.user.is_superuser:
        return redirect('channel_list')

    if request.method == 'POST':
        action = request.POST.get('action')
        group_name = request.POST.get('group_name')
        group_id = request.POST.get('group_id')

        try:
            if action == 'create':
                if group_name:
                    Group.objects.create(name=group_name)
                    messages.success(request, f"Created group '{group_name}'")
                else:
                    messages.error(request, "Group name cannot be empty")

            elif action == 'update':
                group = Group.objects.get(id=group_id)
                if group_name:
                    group.name = group_name
                    group.save()
                    messages.success(request, f"Updated group to '{group_name}'")
                else:
                    messages.error(request, "Group name cannot be empty")

            elif action == 'delete':
                group = Group.objects.get(id=group_id)
                name = group.name
                group.delete()
                messages.success(request, f"Deleted group '{name}'")

        except Exception as e:
            messages.error(request, str(e))

    return redirect('custom_admin')

@login_required
def admin_channel_action(request):
    if not request.user.is_superuser:
        return redirect('channel_list')

    if request.method == 'POST':
        action = request.POST.get('action')
        channel_id = request.POST.get('channel_id')

        try:
            channel = get_object_or_404(Channel, id=channel_id)
            
            if action == 'jail':
                jail_group, created = Group.objects.get_or_create(name='Jail')
                # Ensure no users are in the Jail group
                jail_group.user_set.clear()
                
                channel.group = jail_group
                channel.save()
                log_user_event('admin_channel_jail', request, channel=channel.name)
                messages.success(request, f"Channel #{channel.name} has been jailed.")

        except Exception as e:
            messages.error(request, str(e))

    return redirect('custom_admin')

@login_required
def admin_geofence_action(request):
    if not request.user.is_superuser:
        return redirect('channel_list')

    from .models import GeofenceRule, GeofenceAllowlist
    from . import geofence

    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'set_enabled':
                enabled = request.POST.get('enabled') == 'true'
                app_settings.set('geofence_enabled', enabled)
                log_user_event('geofence_set_enabled', request, enabled=enabled)
                messages.success(request, f"Geofence {'enabled' if enabled else 'disabled'}.")

            elif action == 'add_rule':
                name = (request.POST.get('name') or '').strip()
                radius = float(request.POST.get('radius_miles') or 100)
                place = (request.POST.get('place') or '').strip()
                lat = request.POST.get('latitude')
                lon = request.POST.get('longitude')

                if place and not (lat and lon):
                    geo = geofence.geocode_place(place)
                    if not geo:
                        messages.error(request, f"Could not locate '{place}'. Enter coordinates manually.")
                        return redirect('custom_admin')
                    lat, lon, label = geo
                    if not name:
                        name = label
                else:
                    lat, lon = float(lat), float(lon)

                import math
                lat, lon = float(lat), float(lon)
                if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(radius)):
                    messages.error(request, "Latitude, longitude and radius must be finite numbers.")
                    return redirect('custom_admin')
                if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                    messages.error(request, "Latitude must be between -90 and 90, longitude between -180 and 180.")
                    return redirect('custom_admin')
                if radius <= 0:
                    messages.error(request, "Radius must be greater than 0.")
                    return redirect('custom_admin')

                if not name:
                    name = f"{lat:.3f},{lon:.3f}"
                GeofenceRule.objects.create(
                    name=name, latitude=float(lat), longitude=float(lon), radius_miles=radius,
                )
                log_user_event('geofence_add_rule', request, name=name, radius=radius)
                messages.success(request, f"Added geofence rule '{name}'.")

            elif action == 'toggle_rule':
                rule = get_object_or_404(GeofenceRule, id=request.POST.get('rule_id'))
                rule.enabled = not rule.enabled
                rule.save()
                messages.success(request, f"Rule '{rule.name}' {'enabled' if rule.enabled else 'disabled'}.")

            elif action == 'delete_rule':
                rule = get_object_or_404(GeofenceRule, id=request.POST.get('rule_id'))
                name = rule.name
                rule.delete()
                messages.success(request, f"Deleted rule '{name}'.")

            elif action == 'add_allow':
                cidr = (request.POST.get('cidr') or '').strip()
                note = (request.POST.get('note') or '').strip()
                import ipaddress
                ipaddress.ip_network(cidr, strict=False)  # validate
                GeofenceAllowlist.objects.get_or_create(cidr=cidr, defaults={'note': note})
                log_user_event('geofence_add_allow', request, cidr=cidr)
                messages.success(request, f"Allowlisted {cidr}.")

            elif action == 'delete_allow':
                entry = get_object_or_404(GeofenceAllowlist, id=request.POST.get('allow_id'))
                cidr = entry.cidr
                entry.delete()
                messages.success(request, f"Removed {cidr} from allowlist.")

        except (ValueError, TypeError) as e:
            messages.error(request, f"Invalid input: {e}")

    return redirect('custom_admin')


@login_required
def get_replies(request, message_id):
    try:
        parent = Message.objects.get(id=message_id)
        # Basic permission check: if user can access the channel of the message
        channel = parent.channel
        if not user_can_access_channel(request.user, channel):
            return JsonResponse({'error': 'Forbidden'}, status=403)

        replies = parent.replies.prefetch_related('user', 'reactions', 'attachments').all().order_by('timestamp')
        
        reply_list = []
        for r in replies:
            att = r.attachments.first()
            reply_list.append({
                'id': r.id,
                'user': r.user.username,
                'user_id': r.user_id,
                'message': r.content,
                'timestamp': iso_utc(r.timestamp),
                'is_edited': r.is_edited,
                'attachment': ({'url': att.file.url, 'name': att.filename} if att else None),
            })
        return JsonResponse({'replies': reply_list})
    except Message.DoesNotExist:
        return JsonResponse({'error': 'Not found'}, status=404)
@login_required
def search_messages(request):
    raw_query = request.GET.get('q', '')
    results = None
    page_range = []
    total = 0
    terms = ''
    if raw_query:
        from .search import search_terms
        qs = search_messages_qs(request.user, raw_query).select_related(
            'channel', 'user'
        ).order_by('-timestamp')
        total = qs.count()
        terms = search_terms(raw_query)
        paginator = Paginator(qs, 20)
        try:
            results = paginator.page(request.GET.get('page'))
        except PageNotAnInteger:
            results = paginator.page(1)
        except EmptyPage:
            results = paginator.page(paginator.num_pages)
        page_range = paginator.get_elided_page_range(
            results.number, on_each_side=1, on_ends=1
        )
    return render(request, 'chat/search_results.html', {
        'query': raw_query,
        'results': results,
        'page_range': page_range,
        'total': total,
        'terms': terms,
    })


@login_required
def quick_switch_channels(request):
    """JSON list of the channels/DMs the user can reach, for the Ctrl/Cmd-K
    quick switcher. Mirrors the sidebar's visibility rules."""
    public_group = Channel.objects.filter(
        visible_channels_q(request.user)
    ).distinct()
    dms = Channel.objects.filter(
        is_private=True, group__isnull=True, members=request.user
    ).prefetch_related('members')

    items = [
        {'id': c.id, 'name': c.name, 'type': 'channel', 'url': f'/chat/{c.id}/'}
        for c in public_group
    ]
    for c in dms:
        other = next((m for m in c.members.all() if m.id != request.user.id), None)
        items.append({
            'id': c.id,
            'name': other.username if other else c.name,
            'type': 'dm',
            'url': f'/chat/{c.id}/',
        })
    items.sort(key=lambda x: x['name'].lower())
    return JsonResponse({'channels': items})


@login_required
def profile_settings(request):
    user_status, created = UserStatus.objects.get_or_create(user=request.user)

    form = UserProfileForm(instance=user_status)
    password_form = PasswordChangeForm(request.user)
    open_password_modal = False

    if request.method == 'POST':
        if request.POST.get('form_type') == 'password':
            # Change-password modal: validates the current password, the new
            # password's strength, and the confirmation.
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)  # stay logged in
                messages.success(request, 'Password changed successfully')
                return redirect('profile_settings')
            open_password_modal = True  # re-open the modal showing errors
        else:
            form = UserProfileForm(request.POST, request.FILES, instance=user_status)
            if form.is_valid():
                form.save()
                messages.success(request, 'Profile updated successfully')
                return redirect('profile_settings')

    from .models import PushSubscription
    from .webpush import push_configured
    return render(request, 'chat/profile_settings.html', {
        'form': form,
        'password_form': password_form,
        'open_password_modal': open_password_modal,
        'push_configured': push_configured(),
        'push_device_count': PushSubscription.objects.filter(user=request.user).count(),
    })


@login_required
def bookmarks(request):
    """List the current user's bookmarked messages with links back to them.

    Bookmarks in channels the user can no longer access are hidden.
    """
    from .models import MessageBookmark
    qs = MessageBookmark.objects.filter(user=request.user).select_related(
        'message', 'message__user', 'message__channel'
    ).order_by('-created_at')
    items = [b for b in qs if user_can_access_channel(request.user, b.message.channel)]
    return render(request, 'chat/bookmarks.html', {'bookmarks': items})


@login_required
def user_info(request, user_id):
    """Public-ish profile snippet for the hover card shown over usernames.

    Returns only non-sensitive fields (no email, location, birth date or
    gender) for any authenticated viewer.
    """
    from django.contrib.auth.models import User
    user = get_object_or_404(User, id=user_id)
    status = getattr(user, 'status', None)

    avatar_url = ''
    if status:
        if status.avatar:
            avatar_url = status.avatar.url
        elif status.avatar_preset and status.avatar_preset in dict(UserStatus.AVATAR_PRESET_CHOICES):
            avatar_url = f"/static/chat/images/avatars/{status.avatar_preset}.png"

    if user.is_superuser:
        role = 'Admin'
    elif user.is_staff:
        role = 'Moderator'
    else:
        role = 'Member'

    return JsonResponse({
        'id': user.id,
        'username': user.username,
        'avatar_url': avatar_url,
        'initial': (user.username[:1] or '?').upper(),
        'role': role,
        'is_superuser': user.is_superuser,
        'is_staff': user.is_staff,
        'online': bool(status and status.is_online),
        'status_emoji': (status.status_emoji if status else '') or '',
        'status_message': (status.status_message if status else '') or '',
        'member_since': user.date_joined.strftime('%b %Y'),
    })


# --- Outgoing webhooks (Admin Dashboard) -------------------------------------

def _valid_webhook_url(url):
    """True if url is an absolute http:// or https:// URL with a host."""
    from urllib.parse import urlsplit
    if not url or len(url) > 500 or any(ch.isspace() for ch in url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ('http', 'https') or not host:
        return False
    from .webhooks import validate_webhook_url
    return validate_webhook_url(url) is None


@login_required
@require_POST
def admin_webhook_create(request):
    if not request.user.is_superuser:
        return redirect('channel_list')
    from .models import OutgoingWebhook

    name = (request.POST.get('name') or '').strip()
    url = (request.POST.get('url') or '').strip()
    secret = request.POST.get('secret') or ''
    targets = (request.POST.get('target_usernames') or '').strip()

    errors = []
    if not name:
        errors.append('Webhook name is required.')
    elif len(name) > 100:
        errors.append('Webhook name must be 100 characters or fewer.')
    if not _valid_webhook_url(url):
        errors.append('Webhook URL must be a valid http:// or https:// URL.')
    if len(secret) > 255:
        errors.append('Webhook secret must be 255 characters or fewer.')
    if len(targets) > 500:
        errors.append('Target usernames must be 500 characters or fewer.')
    if errors:
        for err in errors:
            messages.error(request, err)
        return redirect('custom_admin')

    OutgoingWebhook.objects.create(
        name=name,
        url=url,
        secret=secret,
        target_usernames=targets,
        enabled=request.POST.get('enabled') == 'on',
        on_mention=request.POST.get('on_mention') == 'on',
        on_dm=request.POST.get('on_dm') == 'on',
    )
    log_user_event('admin_webhook_create', request, webhook=name)
    messages.success(request, 'Outgoing webhook "' + name + '" created.')
    return redirect('custom_admin')


@login_required
@require_POST
def admin_webhook_toggle(request, webhook_id):
    if not request.user.is_superuser:
        return redirect('channel_list')
    from .models import OutgoingWebhook
    hook = get_object_or_404(OutgoingWebhook, id=webhook_id)
    hook.enabled = not hook.enabled
    hook.save(update_fields=['enabled'])
    log_user_event('admin_webhook_toggle', request, webhook=hook.name, enabled=hook.enabled)
    messages.success(
        request,
        'Outgoing webhook "' + hook.name + '" ' + ('enabled.' if hook.enabled else 'disabled.'),
    )
    return redirect('custom_admin')


@login_required
@require_POST
def admin_webhook_delete(request, webhook_id):
    if not request.user.is_superuser:
        return redirect('channel_list')
    from .models import OutgoingWebhook
    hook = get_object_or_404(OutgoingWebhook, id=webhook_id)
    name = hook.name
    hook.delete()
    log_user_event('admin_webhook_delete', request, webhook=name)
    messages.success(request, 'Outgoing webhook "' + name + '" deleted.')
    return redirect('custom_admin')
