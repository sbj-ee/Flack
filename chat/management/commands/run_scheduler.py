"""Run the APScheduler jobs (presence reaper + scheduled-message dispatch) as a
single, dedicated foreground process.

In production the web tier runs under multiple ASGI workers (gunicorn +
UvicornWorker / multiple daphnes). The scheduler must NOT run inside those
workers — each would start its own copy, double-reaping presence and
double-sending messages. Instead, run exactly one of these:

    python manage.py run_scheduler

The web workers do not auto-start the scheduler (see chat/apps.py), so this is
the only process that does. It blocks until SIGINT/SIGTERM, then shuts the
scheduler down cleanly — suitable as a systemd service or a Procfile worker.

Dev convenience: `runserver` still starts the scheduler in-process, so you do
NOT need to run this separately during local development.
"""
import signal
import threading

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the background scheduler (presence reaper + scheduled messages) in a dedicated process."

    def handle(self, *args, **options):
        from chat import scheduler

        scheduler.start_scheduler()
        self.stdout.write(self.style.SUCCESS("Scheduler running. Press Ctrl+C to stop."))

        stop = threading.Event()

        def _shutdown(signum, frame):
            self.stdout.write("Shutting down scheduler...")
            stop.set()

        signal.signal(signal.SIGINT, _shutdown)
        signal.signal(signal.SIGTERM, _shutdown)

        stop.wait()
        scheduler.stop_scheduler()
        self.stdout.write(self.style.SUCCESS("Scheduler stopped."))
