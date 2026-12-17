"""Authenticated serving of user-uploaded media (attachments and avatars).

Nothing under MEDIA_ROOT is served without a login:

- attachments/<file>: the file must belong to a FileAttachment whose message's
  channel the requester can access (permissions.user_can_access_channel).
  Unknown files and files in channels the user can't reach both return 404, so
  the response never reveals whether a file exists in someone else's channel.
- avatars/<file>: any logged-in user, but only for files that are a user's
  current avatar.

Only safe raster images (PNG, JPEG, GIF, WebP) are served inline; everything
else is sent as a download (Content-Disposition: attachment) with
Content-Type application/octet-stream, so an uploaded HTML/SVG/PDF can never
render in the app's origin. X-Content-Type-Options: nosniff is always set.

Delivery: with settings.USE_X_ACCEL_REDIRECT the view only authorizes and hands
the file to nginx via X-Accel-Redirect (an internal-only location). Otherwise
(the default, e.g. gunicorn directly behind tailscale serve) Django streams the
file with FileResponse.
"""
import mimetypes
import os
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse
from django.utils._os import safe_join

from .models import FileAttachment, UserStatus
from .permissions import user_can_access_channel

# Content types that may render inline in the browser.
INLINE_SAFE_TYPES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


def _resolve(path):
    """Return the absolute on-disk path for a MEDIA_ROOT-relative path, or
    raise Http404 if it escapes MEDIA_ROOT, is malformed, or doesn't exist."""
    if not path or '\x00' in path or '\\' in path:
        raise Http404
    if any(part in ('', '.', '..') for part in path.split('/')):
        raise Http404
    root = os.path.realpath(settings.MEDIA_ROOT)
    try:
        full = os.path.realpath(safe_join(root, path))
    except (SuspiciousFileOperation, ValueError):
        raise Http404
    if full == root or os.path.commonpath([root, full]) != root:
        raise Http404
    if not os.path.isfile(full):
        raise Http404
    return full


def _authorize(user, path):
    """Raise Http404 unless user may read the MEDIA_ROOT-relative path."""
    if path.startswith('attachments/'):
        attachment = (
            FileAttachment.objects.select_related('message__channel')
            .filter(file=path)
            .first()
        )
        if attachment is None or not user_can_access_channel(user, attachment.message.channel):
            raise Http404
        return
    if path.startswith('avatars/'):
        if not UserStatus.objects.filter(avatar=path).exists():
            raise Http404
        return
    raise Http404


@login_required
def protected_media(request, path):
    _authorize(request.user, path)
    full = _resolve(path)

    content_type, _ = mimetypes.guess_type(full)
    inline = content_type in INLINE_SAFE_TYPES
    if not inline:
        # Never let the browser interpret active content from our origin.
        content_type = 'application/octet-stream'
    filename = os.path.basename(full)

    if getattr(settings, 'USE_X_ACCEL_REDIRECT', False):
        response = HttpResponse(content_type=content_type)
        prefix = getattr(settings, 'MEDIA_ACCEL_PREFIX', '/internal-media')
        response['X-Accel-Redirect'] = prefix + '/' + quote(path)
        disposition = 'inline' if inline else 'attachment'
        response['Content-Disposition'] = disposition + "; filename*=UTF-8''" + quote(filename)
    else:
        response = FileResponse(
            open(full, 'rb'),
            content_type=content_type,
            as_attachment=not inline,
            filename=filename,
        )
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, max-age=3600'
    return response
