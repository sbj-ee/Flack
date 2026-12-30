from django.apps import AppConfig


class ChatConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'chat'

    def ready(self):
        """Start the scheduler and connect signal receivers when ready."""
        import os
        import sys

        # Connect auth-event logging signals.
        from . import signals  # noqa: F401
        from . import geofence
        geofence.connect_cache_signals()

        # Start the scheduler in-process only for the single-process dev server
        # (`runserver`). In production the web tier runs multiple ASGI workers
        # (gunicorn/daphne) and must NOT each start a scheduler — that would
        # double-reap presence and double-send messages. There, run exactly one
        # dedicated `manage.py run_scheduler` process instead, which starts the
        # scheduler itself and is excluded here.
        argv = sys.argv
        argv0 = argv[0] if argv else ''
        is_runserver = 'runserver' in argv
        is_daphne = 'daphne' in argv0  # convenience for a single local daphne process

        # runserver's autoreloader spawns TWO processes (a watching parent + the
        # actual worker); only the worker has RUN_MAIN=true. Start the scheduler
        # just in the worker so it doesn't run twice. With --noreload there's no
        # worker subprocess, so start it in the single process instead.
        runserver_should_start = is_runserver and (
            os.environ.get('RUN_MAIN') == 'true' or '--noreload' in argv
        )

        if is_daphne or runserver_should_start:
            try:
                from . import scheduler
                scheduler.start_scheduler()
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"Could not start scheduler: {e}")
