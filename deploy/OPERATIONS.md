# File permissions and log rotation

Keep the SQLite database and the service logs readable only by the account that
runs Flack (and, if needed, its administrative group).

```bash
# Run from the application directory as the service account or an administrator.
chmod 600 db.sqlite3
# Also restrict SQLite sidecar files if they exist: db.sqlite3-wal, db.sqlite3-shm,
# and db.sqlite3-journal.
chmod 640 gunicorn.log scheduler.log logs/flack.log*
```

Use `0600` for logs that only the service account needs, or `0640` when a trusted
group must read them. Set the service's umask to `027` (or `077`) so newly created
files stay restricted.

`restart_app.sh` appends output to `gunicorn.log` and `scheduler.log`, which do
not rotate on their own. Install a logrotate configuration such as
`/etc/logrotate.d/flack`, replacing `/srv/flack` and the account names with your own:

```text
/srv/flack/gunicorn.log /srv/flack/scheduler.log {
    daily
    maxsize 10M
    rotate 14
    missingok
    notifempty
    compress
    delaycompress
    copytruncate
    su flack flack
}
```

`copytruncate` works because both processes hold their log files open in append
mode when started by `restart_app.sh`. Flack rotates `logs/flack.log` itself.
