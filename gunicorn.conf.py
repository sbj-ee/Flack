"""Gunicorn configuration for serving Flack's ASGI app in production.

Gunicorn here is a process manager for uvicorn workers — plain (WSGI) gunicorn
workers cannot serve WebSockets, which Flack's entire real-time layer needs.

Run with:
    gunicorn asgi:application -c gunicorn.conf.py

The scheduler is NOT started by these workers (see chat/apps.py); run one
dedicated `python manage.py run_scheduler` process alongside the web tier.
"""
import multiprocessing
import os

# asgi.py exposes `application`; the ASGI app is served via the uvicorn worker.
wsgi_app = "asgi:application"

# Bind to localhost by default; a reverse proxy (nginx) terminates TLS and
# forwards here. Override with GUNICORN_BIND (e.g. "0.0.0.0:8000").
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")

# uvicorn worker = ASGI + WebSocket support.
worker_class = "uvicorn.workers.UvicornWorker"

# A sensible default of (2 * CPU) + 1; override with WEB_CONCURRENCY.
workers = int(os.environ.get("WEB_CONCURRENCY", multiprocessing.cpu_count() * 2 + 1))

# WebSockets are long-lived; don't let gunicorn kill idle-but-connected workers.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))
graceful_timeout = 30
keepalive = 5

# Recycle workers periodically to bound memory growth.
max_requests = 1000
max_requests_jitter = 100

# Log to stdout/stderr so systemd / a container runtime captures them.
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
proc_name = "flack-web"
