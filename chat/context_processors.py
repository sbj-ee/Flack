"""Template context processors for the chat app."""

DEFAULT_THEME = 'agua'


def _app_version():
    from django.conf import settings
    return getattr(settings, 'APP_VERSION', 'unknown')


def theme(request):
    ctx = _theme(request)
    ctx['app_version'] = _app_version()
    return ctx


def _theme(request):
    """Expose the current user's UI theme to every template.

    Falls back to the default theme for anonymous users or when the user has
    no UserStatus row yet.
    """
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        from . import app_settings
        return {
            'current_theme': DEFAULT_THEME,
            'user_timezone': '',
            'registration_enabled': bool(app_settings.get('registration_enabled', False)),
        }
    try:
        status = user.status
    except Exception:
        return {'current_theme': DEFAULT_THEME, 'user_timezone': ''}
    return {
        'current_theme': status.theme or DEFAULT_THEME,
        'user_timezone': status.timezone or '',
    }
