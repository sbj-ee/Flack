"""Self-service API token management page (/tokens/)."""
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import apitokens
from .models import APIToken


def _render(request, new_token=None, error=None, status=200):
    return render(request, 'chat/api_tokens.html', {
        'tokens': APIToken.objects.filter(user=request.user),
        'new_token': new_token,
        'error': error,
    }, status=status)


@login_required
def api_tokens(request):
    if request.method == 'POST':
        try:
            expires_at = None
            days = (request.POST.get('expires_in_days') or '').strip()
            if days:
                try:
                    day_count = int(days)
                except ValueError:
                    raise ValueError("Expiration must be a whole number of days.")
                if day_count < 1 or day_count > 3650:
                    raise ValueError("Expiration must be between 1 and 3650 days.")
                expires_at = timezone.now() + timedelta(days=day_count)
            raw, _ = apitokens.create_token(
                request.user,
                request.POST.get('name'),
                request.POST.get('scope') or APIToken.SCOPE_FULL,
                expires_at=expires_at,
            )
        except ValueError as e:
            return _render(request, error=str(e), status=400)
        # Render directly (no redirect) so the raw token is shown exactly once.
        return _render(request, new_token=raw)
    if request.method != 'GET':
        return _render(request, error='Method not allowed.', status=405)
    return _render(request)


@login_required
@require_POST
def api_token_revoke(request, token_id):
    if not apitokens.revoke_token(token_id, request.user):
        raise Http404
    return redirect('api_tokens')
