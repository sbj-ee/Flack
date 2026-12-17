"""Runtime application settings backed by a JSON file (e.g. app_settings.json).

These are feature toggles that can be flipped without a code change or restart —
the file is re-read when its modification time changes. Distinct from Django's
``settings.py`` (deployment config); this is for app-level on/off switches such as
the age gate.
"""
import json
import logging
import os
import threading

from django.conf import settings as dj_settings

logger = logging.getLogger(__name__)

# Known toggles and their safe defaults (used when the file is missing/invalid
# or a key is absent).
DEFAULTS = {
    'age_gate_enabled': True,
    # Closed by default: admins open sign-up explicitly (or add users themselves).
    'registration_enabled': False,
    'geofence_enabled': False,
}

_lock = threading.Lock()
_cache = {'path': None, 'mtime': None, 'data': None}


def _path():
    return str(getattr(dj_settings, 'APP_SETTINGS_PATH', 'app_settings.json'))


def get_all():
    """Return all settings (defaults merged with the file), cached by mtime."""
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None

    with _lock:
        if (
            _cache['data'] is not None
            and _cache['path'] == path
            and _cache['mtime'] == mtime
        ):
            return dict(_cache['data'])

        data = dict(DEFAULTS)
        if mtime is not None:
            try:
                with open(path) as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data.update(loaded)
                else:
                    logger.warning("App settings %s is not a JSON object; ignoring.", path)
            except (OSError, ValueError) as exc:
                logger.warning("Could not read app settings %s: %s", path, exc)

        _cache.update(path=path, mtime=mtime, data=dict(data))
        return data


def get(key, default=None):
    """Return a single setting, falling back to its default."""
    return get_all().get(key, default)


def update(values):
    """Merge ``values`` into the settings file and persist them."""
    path = _path()
    data = get_all()
    data.update(values)
    with _lock:
        with open(path, 'w') as fh:
            json.dump(data, fh, indent=2)
        _cache.update(path=path, mtime=os.path.getmtime(path), data=dict(data))
    return data


def set(key, value):
    """Set and persist a single setting."""
    return update({key: value})
