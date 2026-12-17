import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings')

# Populate the app registry (django.setup()) BEFORE importing anything that
# touches models. Under `runserver`/`daphne` the management command already
# did this, but a cold ASGI import (e.g. gunicorn loading asgi:application in a
# fresh worker) does not — importing chat.routing first would then raise
# AppRegistryNotReady. Calling get_asgi_application() here does the setup.
from django.core.asgi import get_asgi_application
django_asgi_app = get_asgi_application()

from django.conf import settings

if settings.DEBUG:
    # runserver serves /static/ itself, but gunicorn/daphne don't. Mirror
    # runserver's behavior in DEBUG so the app is styled without a reverse
    # proxy; in production (DEBUG=False) nginx serves STATIC_ROOT (see deploy/).
    from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
    django_asgi_app = ASGIStaticFilesHandler(django_asgi_app)

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.auth import AuthMiddlewareStack
from channels.db import database_sync_to_async
from channels.security.websocket import AllowedHostsOriginValidator, WebsocketDenier
import chat.routing


class GeofenceChannelsMiddleware:
    """Reject WebSocket handshakes from outside the configured geofence.

    Runs inside AuthMiddlewareStack so scope['user'] is available for the
    per-user override. The local LAN is always allowed; with the feature off
    this is a no-op.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'websocket':
            from chat import geofence
            allowed = await database_sync_to_async(geofence.is_scope_allowed)(scope)
            if not allowed:
                denier = WebsocketDenier()
                return await denier(scope, receive, send)
        return await self.app(scope, receive, send)


application = ProtocolTypeRouter({
    'http': django_asgi_app,
    # AllowedHostsOriginValidator rejects WebSocket handshakes whose Origin
    # isn't in settings.ALLOWED_HOSTS, preventing cross-site WebSocket
    # hijacking (the socket authenticates via the session cookie).
    'websocket': AllowedHostsOriginValidator(
        AuthMiddlewareStack(
            GeofenceChannelsMiddleware(
                URLRouter(
                    chat.routing.websocket_urlpatterns
                )
            )
        )
    ),
})
