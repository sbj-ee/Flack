"""Admin-issued invite links and their branded QR codes."""
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import InviteToken
from .events import log_user_event

EXPIRY_PRESETS = [
    (24, '24 hours'),
    (72, '3 days (72 hours)'),
    (168, '7 days'),
    (720, '30 days'),
]

INVITE_ERRORS = {
    'invalid': "This invite link isn't valid. Check that you copied the whole link, or ask for a new invite.",
    'expired': "This invite link has expired. Ask for a new invite.",
    'revoked': "This invite link was revoked. Ask for a new invite.",
    'used': "This invite link has already been used. Each invite works only once.",
}


def lookup_invite(raw_token):
    """Return (invite, None) if the raw token is usable, else (invite_or_None, error_key)."""
    if not raw_token or len(raw_token) > 128:
        return None, 'invalid'
    invite = InviteToken.objects.filter(token_hash=InviteToken.hash_token(raw_token)).first()
    if invite is None:
        return None, 'invalid'
    status = invite.status
    if status == 'Active':
        return invite, None
    return invite, status.lower()


def parse_expiry_hours(post):
    """Read the expiry choice from the create form. Returns (hours, error)."""
    choice = (post.get('expiry') or str(InviteToken.DEFAULT_EXPIRY_HOURS)).strip()
    raw = post.get('custom_hours', '') if choice == 'custom' else choice
    try:
        hours = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, 'Choose a valid expiry.'
    if not InviteToken.MIN_EXPIRY_HOURS <= hours <= InviteToken.MAX_EXPIRY_HOURS:
        return None, f'Choose a valid expiry between {InviteToken.MIN_EXPIRY_HOURS} and {InviteToken.MAX_EXPIRY_HOURS} hours.'
    return hours, None


def invite_list(limit=100):
    invites = list(
        InviteToken.objects.select_related('created_by', 'used_by')[:limit]
    )
    for inv in invites:
        inv.status_label = inv.status
    return invites


@login_required
@require_POST
def admin_invite_create(request):
    if not request.user.is_superuser:
        return redirect('channel_list')
    from .views import _render_admin_with_state

    label = (request.POST.get('label') or '').strip()[:120]
    hours, error = parse_expiry_hours(request.POST)
    if error:
        messages.error(request, error)
        return redirect('custom_admin')

    raw_token = secrets.token_urlsafe(32)
    digest = InviteToken.hash_token(raw_token)
    invite = InviteToken.objects.create(
        token_hash=digest,
        token_prefix=digest[:6],
        label=label,
        created_by=request.user,
        expires_at=timezone.now() + timedelta(hours=hours),
    )
    invite_url = request.build_absolute_uri(reverse('invite_landing', args=[raw_token]))
    log_user_event('admin_invite_create', request, invite_id=invite.pk, label=label)

    from .invite_qr import branded_qr_data_uri
    # Render directly (no redirect) so the raw link is shown exactly once and
    # never stored in the session or database.
    response = _render_admin_with_state(
        request,
        new_invite={
            'id': invite.pk,
            'label': label,
            'url': invite_url,
            'qr_data_uri': branded_qr_data_uri(invite_url),
            'expires_at': invite.expires_at,
        },
    )
    response['Cache-Control'] = 'no-store, private'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@login_required
@require_POST
def admin_invite_revoke(request, invite_id):
    if not request.user.is_superuser:
        return redirect('channel_list')
    invite = InviteToken.objects.filter(pk=invite_id).first()
    if invite is None:
        messages.error(request, 'That invite no longer exists.')
    elif invite.status == 'Active':
        InviteToken.objects.filter(pk=invite.pk, revoked_at__isnull=True, used_at__isnull=True).update(
            revoked_at=timezone.now())
        log_user_event('admin_invite_revoke', request, invite_id=invite.pk)
        messages.success(request, f'Invite #{invite.pk} revoked.')
    else:
        messages.error(request, f'Invite #{invite.pk} is {invite.status.lower()} and cannot be revoked.')
    return redirect('custom_admin')


def invite_landing(request, token):
    """Short invite link encoded in the QR code: /invite/<token>/."""
    return redirect(f"{reverse('register')}?{urlencode({'invite': token})}")


def consume_invite(invite_pk, user):
    """Atomically mark an invite used. Returns True if this call claimed it."""
    now = timezone.now()
    claimed = InviteToken.objects.filter(
        pk=invite_pk,
        used_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=now,
    ).update(used_at=now, used_by=user)
    return claimed == 1
