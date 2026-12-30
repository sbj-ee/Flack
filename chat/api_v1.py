"""JSON REST API under /api/v1, plus the OpenAPI spec and docs page.

Auth: `Authorization: Bearer flk_<token>` (CSRF not needed; see
chat.api_middleware), or the browser session cookie. Session-authenticated
POST/PATCH/DELETE requests need the CSRF token (`X-CSRFToken` header or
`csrfmiddlewaretoken` form field). A Bearer header always takes precedence
over the session, and an invalid or revoked token is rejected with 401.
Read-only tokens may only use GET/HEAD.

Access rules reuse chat.permissions, so channel, group, private-channel and DM
visibility matches the web UI and WebSockets. Messages created, edited or
deleted here are broadcast to WebSocket clients and (for new messages) trigger
the same notifications, Web Push and outgoing webhooks as WebSocket messages.
"""
import json
import os
from functools import wraps

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

from . import apitokens, limits
from .activity import emit_channel_activity
from .models import APIToken, Channel, Message
from .permissions import is_dm_channel, user_can_access_channel, visible_channels_q
from .search import search_messages
from .templatetags.chat_extras import iso_utc

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_SEARCH_OFFSET = 1000
MAX_SEARCH_COUNT = 1000
MAX_SEARCH_QUERY_LENGTH = 500
SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')

SPEC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'openapi.json')

DOCS_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class ApiError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code or {
            400: 'bad_request', 401: 'unauthorized', 403: 'forbidden',
            404: 'not_found', 405: 'method_not_allowed', 409: 'conflict',
            429: 'rate_limited',
        }.get(status, 'error')


def error_response(status, message, code=None):
    err = ApiError(status, message, code)
    resp = JsonResponse({'error': {'code': err.code, 'message': err.message}}, status=status)
    if status == 401:
        resp.headers['WWW-Authenticate'] = 'Bearer realm="Flack API"'
    return resp


def api_view(methods):
    """Authenticate, enforce token scope and allowed methods, and turn errors into JSON."""
    methods = tuple(m.upper() for m in methods)

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                if request.method != 'OPTIONS' and request.method not in methods:
                    resp = error_response(405, 'Method ' + request.method + ' not allowed.')
                    resp['Allow'] = ', '.join(methods)
                    return resp
                bearer = apitokens.bearer_from_request(request)
                request.api_token = None
                is_read = request.method in SAFE_METHODS

                def limited(user_id=None):
                    from .geofence import client_ip_from_request
                    allowed, retry_after = limits.check_api_read(
                        user_id=user_id,
                        ip=client_ip_from_request(request) if user_id is None else None,
                    )
                    if allowed:
                        return None
                    resp = error_response(429, 'Too many API requests. Please slow down.')
                    resp['Retry-After'] = str(retry_after)
                    return resp

                def unauthorized(message):
                    if is_read:
                        resp = limited()
                        if resp is not None:
                            return resp
                    return error_response(401, message)

                if bearer is not None:
                    token = apitokens.lookup_token(bearer)
                    if token is None:
                        return unauthorized('Invalid or revoked API token.')
                    request.user = token.user
                    request.api_token = token
                elif not request.user.is_authenticated:
                    return unauthorized(
                        "Authentication required. Send an API token as "
                        "'Authorization: Bearer flk_...' or sign in.")
                if is_read:
                    resp = limited(user_id=request.user.id)
                    if resp is not None:
                        return resp
                if (request.method not in SAFE_METHODS and request.api_token is not None
                        and request.api_token.scope == APIToken.SCOPE_READ):
                    return error_response(403, 'This API token is read-only.', 'read_only_token')
                return view(request, *args, **kwargs)
            except ApiError as e:
                return error_response(e.status, e.message, e.code)
            except Http404:
                return error_response(404, 'Not found.')
        return wrapped
    return decorator


def json_body(request):
    if not request.body:
        return {}
    if not (request.content_type or '').startswith('application/json'):
        raise ApiError(400, 'Request body must be JSON (Content-Type: application/json).')
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, 'Request body is not valid JSON.')
    if not isinstance(data, dict):
        raise ApiError(400, 'Request body must be a JSON object.')
    return data


def int_param(request, name, default, minimum, maximum):
    raw = request.GET.get(name)
    if raw in (None, ''):
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ApiError(400, "'" + name + "' must be an integer.")
    if value < minimum or value > maximum:
        raise ApiError(400, "'" + name + "' must be between %d and %d." % (minimum, maximum))
    return value


def optional_int(request, name):
    raw = request.GET.get(name)
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except ValueError:
        raise ApiError(400, "'" + name + "' must be an integer.")


# --- Serialization -----------------------------------------------------------

def user_json(user):
    status = getattr(user, 'status', None)
    return {
        'id': user.id,
        'username': user.username,
        'is_admin': user.is_superuser,
        'is_online': bool(status and status.is_online),
        'status_emoji': (status.status_emoji or '') if status else '',
        'status_message': (status.status_message or '') if status else '',
    }


def channel_json(channel, user):
    dm = is_dm_channel(channel)
    data = {
        'id': channel.id,
        'name': channel.name,
        'topic': channel.topic,
        'is_private': channel.is_private,
        'is_dm': dm,
        'group': {'id': channel.group_id, 'name': channel.group.name} if channel.group_id else None,
    }
    if dm:
        others = [m for m in channel.members.all() if m.id != user.id]
        data['dm_users'] = [{'id': m.id, 'username': m.username} for m in others]
        if len(others) == 1:
            data['name'] = others[0].username
    return data


def message_json(msg):
    reply_count = getattr(msg, 'reply_count', None)
    if reply_count is None:
        reply_count = msg.replies.count()
    return {
        'id': msg.id,
        'channel_id': msg.channel_id,
        'parent_id': msg.parent_id,
        'user': {'id': msg.user_id, 'username': msg.user.username},
        'content': msg.content,
        'timestamp': iso_utc(msg.timestamp),
        'updated_at': iso_utc(msg.updated_at),
        'is_edited': msg.is_edited,
        'is_pinned': msg.is_pinned,
        'reply_count': reply_count,
        'attachments': [
            {'id': a.id, 'name': a.filename, 'url': a.file.url} for a in msg.attachments.all()
        ],
    }


def messages_qs():
    return Message.objects.select_related('user').prefetch_related('attachments').annotate(
        reply_count=Count('replies'))


# --- Access helpers ----------------------------------------------------------

def get_channel_or_404(channel_id, user, dm=None):
    channel = Channel.objects.select_related('group').filter(pk=channel_id).first()
    if channel is None or not user_can_access_channel(user, channel):
        # Don't reveal whether an inaccessible channel exists.
        raise ApiError(404, 'Direct message not found.' if dm else 'Channel not found.')
    if dm is True and not is_dm_channel(channel):
        raise ApiError(404, 'Direct message not found.')
    if dm is False and is_dm_channel(channel):
        raise ApiError(404, 'Channel not found.')
    return channel


def get_message_or_404(message_id, user):
    msg = messages_qs().select_related('channel', 'channel__group').filter(pk=message_id).first()
    if msg is None or not user_can_access_channel(user, msg.channel):
        raise ApiError(404, 'Message not found.')
    return msg


# --- Broadcast helpers (parity with WebSocket / HTTP paths) -------------------

def broadcast_new_message(msg):
    layer = get_channel_layer()
    if layer is not None:
        async_to_sync(layer.group_send)('chat_%d' % msg.channel_id, {
            'type': 'chat_message',
            'id': msg.id,
            'message': msg.content,
            'user': msg.user.username,
            'user_id': msg.user_id,
            'is_superuser': msg.user.is_superuser,
            'is_staff': msg.user.is_staff,
            'is_edited': msg.is_edited,
            'timestamp': iso_utc(msg.timestamp),
            'parent_id': msg.parent_id,
        })
    emit_channel_activity(msg.channel_id, msg.user_id)
    from .notifications import notify_new_message
    notify_new_message(msg)


def broadcast_message_updated(msg):
    layer = get_channel_layer()
    if layer is not None:
        async_to_sync(layer.group_send)('chat_%d' % msg.channel_id, {
            'type': 'message_updated',
            'id': msg.id,
            'message': msg.content,
            'is_edited': True,
            'edited_at': iso_utc(msg.updated_at),
        })


def broadcast_message_deleted(channel_id, msg_id, parent_id):
    layer = get_channel_layer()
    if layer is not None:
        async_to_sync(layer.group_send)('chat_%d' % channel_id, {
            'type': 'message_deleted',
            'id': msg_id,
            'parent_id': parent_id,
        })


def check_rate(user):
    from .views import _sync_redis
    if not limits.check_rate_sync(_sync_redis, user.id):
        raise ApiError(429, 'You are sending messages too quickly. Please slow down.')


def clean_content(data):
    content = data.get('content')
    if not isinstance(content, str):
        raise ApiError(400, "'content' must be a string.")
    if not content.strip():
        raise ApiError(400, "'content' must not be empty.")
    if len(content) > limits.MAX_MESSAGE_LENGTH:
        raise ApiError(400, 'Message too long (max %d characters).' % limits.MAX_MESSAGE_LENGTH)
    return content


# --- Users -------------------------------------------------------------------

@api_view(['GET'])
def me(request):
    data = user_json(request.user)
    data['auth'] = 'token' if request.api_token is not None else 'session'
    data['token_scope'] = request.api_token.scope if request.api_token is not None else None
    return JsonResponse(data)


@api_view(['GET'])
def users(request):
    qs = User.objects.filter(is_active=True).select_related('status').order_by('username')
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(username__icontains=q)
    limit = int_param(request, 'limit', 100, 1, 500)
    return JsonResponse({'users': [user_json(u) for u in qs[:limit]]})


# --- Channels ----------------------------------------------------------------

@api_view(['GET', 'POST'])
def channels(request):
    if request.method == 'GET':
        qs = Channel.objects.filter(visible_channels_q(request.user)).select_related('group')
        qs = qs.distinct().order_by('name', 'id')
        return JsonResponse({'channels': [channel_json(c, request.user) for c in qs]})

    data = json_body(request)
    name = data.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, "'name' is required.")
    name = name.strip()
    if len(name) > 100:
        raise ApiError(400, "'name' must be at most 100 characters.")
    topic = data.get('topic') or ''
    if not isinstance(topic, str) or len(topic) > 255:
        raise ApiError(400, "'topic' must be a string of at most 255 characters.")
    group = None
    if data.get('group_id') is not None:
        try:
            group_id = int(data['group_id'])
        except (TypeError, ValueError):
            raise ApiError(400, "'group_id' must be an integer.")
        group = Group.objects.filter(pk=group_id).first()
        if group is None:
            raise ApiError(400, 'Unknown group_id.')
        # Same rule as the channel form: non-admins may only use their own groups.
        if not request.user.is_superuser and not request.user.groups.filter(pk=group.pk).exists():
            raise ApiError(403, 'You can only create channels in groups you belong to.')
    channel = Channel.objects.create(name=name, topic=topic.strip(), group=group)
    channel.members.add(request.user)
    return JsonResponse(channel_json(channel, request.user), status=201)


@api_view(['GET'])
def channel_detail(request, channel_id):
    channel = get_channel_or_404(channel_id, request.user, dm=False)
    return JsonResponse(channel_json(channel, request.user))


def _members_response(channel):
    if channel.group_id is not None:
        members = User.objects.filter(
            Q(groups=channel.group_id) | Q(pk__in=channel.members.all())
        ).distinct()
    elif is_dm_channel(channel):
        members = channel.members.all()
    else:
        members = User.objects.filter(is_active=True)
    members = members.select_related('status').order_by('username')
    return JsonResponse({'channel_id': channel.id,
                         'members': [user_json(u) for u in members]})


@api_view(['GET'])
def channel_members(request, channel_id):
    return _members_response(get_channel_or_404(channel_id, request.user, dm=False))


# --- Messages ----------------------------------------------------------------

def _list_messages(request, channel):
    limit = int_param(request, 'limit', DEFAULT_LIMIT, 1, MAX_LIMIT)
    before = optional_int(request, 'before')
    after = optional_int(request, 'after')
    if before is not None and after is not None:
        raise ApiError(400, "Use either 'before' or 'after', not both.")
    qs = messages_qs().filter(channel=channel)
    thread = optional_int(request, 'thread')
    if thread is not None:
        if not Message.objects.filter(pk=thread, channel=channel, parent__isnull=True).exists():
            raise ApiError(404, 'Thread not found.')
        qs = qs.filter(parent_id=thread)
    else:
        qs = qs.filter(parent__isnull=True)
    if after is not None:
        page = list(qs.filter(id__gt=after).order_by('id')[:limit + 1])
        has_more = len(page) > limit
        page = page[:limit]
    else:
        if before is not None:
            qs = qs.filter(id__lt=before)
        page = list(qs.order_by('-id')[:limit + 1])
        has_more = len(page) > limit
        page = page[:limit]
        page.reverse()
    return JsonResponse({
        'channel_id': channel.id,
        'messages': [message_json(m) for m in page],
        'has_more': has_more,
        'oldest_id': page[0].id if page else None,
        'newest_id': page[-1].id if page else None,
    })


def _post_message(request, channel):
    data = json_body(request)
    content = clean_content(data)
    parent = None
    if data.get('parent_id') is not None:
        try:
            parent_id = int(data['parent_id'])
        except (TypeError, ValueError):
            raise ApiError(400, "'parent_id' must be an integer.")
        parent = Message.objects.filter(pk=parent_id, channel=channel).first()
        if parent is None:
            raise ApiError(400, 'parent_id must be a message in this channel.')
        if parent.parent_id is not None:
            parent = parent.parent
    check_rate(request.user)
    msg = Message.objects.create(
        channel=channel, user=request.user, content=content, parent=parent)
    broadcast_new_message(msg)
    return JsonResponse(message_json(messages_qs().get(pk=msg.pk)), status=201)


@api_view(['GET', 'POST'])
def channel_messages(request, channel_id):
    channel = get_channel_or_404(channel_id, request.user, dm=False)
    if request.method == 'POST':
        return _post_message(request, channel)
    return _list_messages(request, channel)


@api_view(['GET', 'PATCH', 'DELETE'])
def message_detail(request, message_id):
    msg = get_message_or_404(message_id, request.user)
    if request.method == 'GET':
        return JsonResponse(message_json(msg))
    if request.method == 'PATCH':
        # Only the author may edit a message (same as the WebSocket path).
        if msg.user_id != request.user.id:
            raise ApiError(403, 'Only the author can edit a message.')
        content = clean_content(json_body(request))
        msg.content = content
        msg.is_edited = True
        msg.save()
        msg.refresh_from_db()
        broadcast_message_updated(msg)
        return JsonResponse(message_json(messages_qs().get(pk=msg.pk)))
    # DELETE: author or admin (same as the WebSocket path).
    if msg.user_id != request.user.id and not request.user.is_superuser:
        raise ApiError(403, 'Only the author or an admin can delete a message.')
    channel_id, parent_id = msg.channel_id, msg.parent_id
    msg.delete()
    broadcast_message_deleted(channel_id, message_id, parent_id)
    return HttpResponse(status=204)


# --- Direct messages ---------------------------------------------------------

def _dm_channels(user):
    return Channel.objects.filter(
        is_private=True, group__isnull=True, members=user).prefetch_related('members')


@api_view(['GET', 'POST'])
def dms(request):
    if request.method == 'GET':
        dms_ = _dm_channels(request.user).order_by('id')
        return JsonResponse({'dms': [channel_json(c, request.user) for c in dms_]})
    data = json_body(request)
    other = None
    if data.get('user_id') is not None:
        try:
            other = User.objects.filter(pk=int(data['user_id']), is_active=True).first()
        except (TypeError, ValueError):
            raise ApiError(400, "'user_id' must be an integer.")
    elif isinstance(data.get('username'), str):
        other = User.objects.filter(username=data['username'], is_active=True).first()
    else:
        raise ApiError(400, "'user_id' or 'username' is required.")
    if other is None:
        raise ApiError(404, 'User not found.')
    existing = _dm_channels(request.user).filter(members=other).first()
    if existing is not None:
        return JsonResponse(channel_json(existing, request.user))
    name = 'DM: %s & %s' % (request.user.username, other.username)
    channel = Channel.objects.create(name=name, is_private=True)
    channel.members.add(request.user, other)
    layer = get_channel_layer()
    if layer is not None and other.id != request.user.id:
        async_to_sync(layer.group_send)('user_%d' % other.id, {
            'type': 'channel_created',
            'channel_id': channel.id,
            'channel_name': name,
            'created_by': request.user.username,
            'created_by_id': request.user.id,
            'is_dm': True,
        })
    return JsonResponse(channel_json(channel, request.user), status=201)


@api_view(['GET'])
def dm_detail(request, channel_id):
    channel = get_channel_or_404(channel_id, request.user, dm=True)
    return JsonResponse(channel_json(channel, request.user))


@api_view(['GET'])
def dm_members(request, channel_id):
    return _members_response(get_channel_or_404(channel_id, request.user, dm=True))


@api_view(['GET', 'POST'])
def dm_messages(request, channel_id):
    channel = get_channel_or_404(channel_id, request.user, dm=True)
    if request.method == 'POST':
        return _post_message(request, channel)
    return _list_messages(request, channel)


# --- Search ------------------------------------------------------------------

@api_view(['GET'])
def search(request):
    query = (request.GET.get('q') or '').strip()
    if not query:
        raise ApiError(400, "'q' is required.")
    if len(query) > MAX_SEARCH_QUERY_LENGTH:
        raise ApiError(400, "'q' must be at most %d characters." % MAX_SEARCH_QUERY_LENGTH)
    limit = int_param(request, 'limit', DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = int_param(request, 'offset', 0, 0, MAX_SEARCH_OFFSET)
    qs = search_messages(request.user, query)
    # Bound counting work; report whether more matches exist.
    counted = list(qs.order_by().values_list('pk', flat=True)[:MAX_SEARCH_COUNT + 1])
    total_capped = len(counted) > MAX_SEARCH_COUNT
    total = min(len(counted), MAX_SEARCH_COUNT)
    ids = list(qs.order_by('-timestamp', '-id').values_list('id', flat=True)[offset:offset + limit])
    by_id = {m.id: m for m in messages_qs().filter(id__in=ids).select_related('channel')}
    results = []
    for i in ids:
        m = by_id[i]
        item = message_json(m)
        item['channel_name'] = m.channel.name
        item['is_dm'] = is_dm_channel(m.channel)
        results.append(item)
    return JsonResponse({'query': query, 'total': total, 'total_capped': total_capped,
                         'offset': offset, 'limit': limit, 'results': results})


# --- OpenAPI spec and docs ---------------------------------------------------

def load_spec():
    with open(SPEC_PATH, encoding='utf-8') as fh:
        spec = json.load(fh)
    spec['info']['version'] = getattr(settings, 'APP_VERSION', '') or 'dev'
    return spec


def openapi_spec(request):
    if request.method not in ('GET', 'HEAD'):
        return error_response(405, 'Method not allowed.')
    resp = JsonResponse(load_spec())
    resp['Cache-Control'] = 'no-cache'
    return resp


@ensure_csrf_cookie
def docs(request):
    if request.method not in ('GET', 'HEAD'):
        return error_response(405, 'Method not allowed.')
    resp = render(request, 'chat/api_docs.html')
    resp['Content-Security-Policy'] = DOCS_CSP
    resp['Referrer-Policy'] = 'same-origin'
    return resp
