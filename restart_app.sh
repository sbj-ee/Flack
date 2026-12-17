#!/usr/bin/env bash
# Start or restart the Flack web tier (gunicorn + uvicorn workers) and the
# dedicated scheduler process (presence reaper + scheduled-message dispatch).
# Safe to run whether or not the app is already running.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$APP_DIR/.venv/bin/python"
GUNICORN="$APP_DIR/.venv/bin/gunicorn"
PID_FILE="$APP_DIR/gunicorn.pid"
LOG_FILE="$APP_DIR/gunicorn.log"
SCHED_PID_FILE="$APP_DIR/scheduler.pid"
SCHED_LOG_FILE="$APP_DIR/scheduler.log"
BIND="${GUNICORN_BIND:-127.0.0.1:8000}"

# Optional env file (same format as deploy/flack.env.sample), loaded first so
# DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, etc. are available.
ENV_FILE="${FLACK_ENV_FILE:-/etc/flack/flack.env}"
if [[ -r "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi

# Production-safe default: never fall back to DEBUG (dev SECRET_KEY,
# ALLOWED_HOSTS=*). Export DJANGO_DEBUG=True explicitly for local development.
export DJANGO_DEBUG="${DJANGO_DEBUG:-False}"

cd "$APP_DIR"

[[ -x "$GUNICORN" ]] || { echo "error: $GUNICORN not found — create the venv first (see CLAUDE.md)" >&2; exit 1; }

# At boot (cron @reboot) Redis may still be coming up; give it a moment.
for _ in $(seq 1 30); do
    redis-cli ping >/dev/null 2>&1 && break
    sleep 1
done
if ! redis-cli ping >/dev/null 2>&1; then
    echo "warning: Redis is not responding — WebSockets/presence will not work" >&2
fi

# Print the pids matching a cmdline pattern whose cwd is this app directory,
# however they were launched (absolute or relative path, pidfile or not).
find_app_procs() {
    local pattern="$1" pid cwd
    for pid in $(pgrep -f "$pattern" || true); do
        cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null)" || continue
        [[ "$cwd" == "$APP_DIR" ]] || continue
        echo "$pid"
    done
}

find_masters() {
    # Workers have a gunicorn parent; masters are the ones whose parent is
    # not gunicorn.
    local pid ppid
    for pid in $(find_app_procs "gunicorn asgi:application"); do
        ppid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')" || continue
        # A worker exiting mid-scan (gunicorn recycles them) yields an empty
        # ppid; skip it rather than mistake it for a master.
        [[ -n "$ppid" ]] || continue
        ps -o cmd= -p "$ppid" 2>/dev/null | grep -q gunicorn && continue
        echo "$pid"
    done
}

stop_pid() {
    local pid="$1" what="$2"
    echo "Stopping $what (pid $pid)..."
    kill -TERM "$pid" 2>/dev/null || return 0  # may have exited since the scan
    for _ in $(seq 1 40); do
        kill -0 "$pid" 2>/dev/null || return 0
        sleep 0.5
    done
    echo "Graceful stop of $what timed out after 20s; sending SIGKILL." >&2
    kill -KILL "$pid" 2>/dev/null || true
    sleep 1
}

# Stop everything before starting anything: the scheduler clears ALL presence
# state when it starts (reset_presence_on_startup), which is only correct
# while the web tier is down — so the order below is stop web+scheduler,
# start scheduler, then start web.
for pid in $(find_app_procs "manage.py run_scheduler"); do
    stop_pid "$pid" "scheduler"
done
for pid in $(find_masters); do
    stop_pid "$pid" "web tier (gunicorn master)"
done

echo "Starting scheduler (logs: $SCHED_LOG_FILE)..."
rm -f "$SCHED_PID_FILE"
nohup "$PYTHON" manage.py run_scheduler >>"$SCHED_LOG_FILE" 2>&1 &
echo $! > "$SCHED_PID_FILE"
SCHED_PID="$(cat "$SCHED_PID_FILE")"
for _ in $(seq 1 40); do
    if ! kill -0 "$SCHED_PID" 2>/dev/null; then
        echo "error: scheduler (pid $SCHED_PID) died after starting — check $SCHED_LOG_FILE" >&2
        exit 1
    fi
    tail -n 5 "$SCHED_LOG_FILE" 2>/dev/null | grep -q "Scheduler running" && break
    sleep 0.5
done

echo "Starting gunicorn on $BIND (logs: $LOG_FILE)..."
rm -f "$PID_FILE"
nohup "$GUNICORN" asgi:application -c gunicorn.conf.py -p "$PID_FILE" >>"$LOG_FILE" 2>&1 &

# Wait for the master to write its pidfile and the port to answer.
for _ in $(seq 1 40); do
    [[ -s "$PID_FILE" ]] && break
    sleep 0.5
done
[[ -s "$PID_FILE" ]] || { echo "error: app failed to start — check $LOG_FILE" >&2; exit 1; }

NEW_PID="$(cat "$PID_FILE")"
for _ in $(seq 1 40); do
    # The port answering isn't enough — a leftover instance could be the one
    # answering. Require the master we just started to still be alive too.
    if ! kill -0 "$NEW_PID" 2>/dev/null; then
        echo "error: new master (pid $NEW_PID) died after starting — check $LOG_FILE" >&2
        exit 1
    fi
    if curl -s -o /dev/null --max-time 2 "http://$BIND/health"; then
        echo "App is up (web master pid $NEW_PID, scheduler pid $SCHED_PID)."
        exit 0
    fi
    sleep 0.5
done
echo "error: app started (pid $NEW_PID) but $BIND is not answering — check $LOG_FILE" >&2
exit 1
