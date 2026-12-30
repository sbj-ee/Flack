# Database backends: SQLite, PostgreSQL, MySQL/MariaDB

Flack stores its data in **SQLite by default** and can use **PostgreSQL** or
**MySQL/MariaDB** instead, chosen with the `DATABASE_URL` environment variable.
Redis is still required for WebSockets and presence regardless of the database.

- [Default: SQLite](#default-sqlite)
- [Choosing a backend](#choosing-a-backend)
- [DATABASE_URL reference](#database_url-reference)
- [PostgreSQL](#postgresql)
- [MySQL / MariaDB](#mysql--mariadb)
- [Connection handling](#connection-handling)
- [Migrating existing SQLite data](#migrating-existing-sqlite-data)
- [Running the test suite on PostgreSQL or MariaDB](#running-the-test-suite-on-postgresql-or-mariadb)

## Default: SQLite

With `DATABASE_URL` unset or empty, Flack uses SQLite at `db.sqlite3` in the
project directory, exactly as before. SQLite ships with Python, needs no extra
packages or services, and is a good fit for a single-server install.

Consider PostgreSQL or MySQL/MariaDB when you want:

- a database managed separately from the app host (backups, replication, monitoring);
- several app servers sharing one database;
- database-level access control, TLS connections, or existing DBA tooling.

SQLite serializes writers; for a typical small Flack deployment this is not a
problem.

## Choosing a backend

| Backend | `DATABASE_URL` scheme | Driver to install |
|---------|----------------------|-------------------|
| SQLite (default) | `sqlite` | none (built into Python) |
| PostgreSQL | `postgres` or `postgresql` | `pip install -r requirements-postgres.txt` |
| MySQL / MariaDB | `mysql` | `pip install -r requirements-mysql.txt` |

Set `DATABASE_URL` in the environment file used by the services
(`/etc/flack/flack.env`, template [`flack.env.sample`](flack.env.sample)), then run
`python manage.py migrate` and restart both tiers (web and scheduler).
Percent-encode special characters in usernames and passwords
(`@` → `%40`, `:` → `%3A`, `/` → `%2F`, `#` → `%23`, `%` → `%25`).

## DATABASE_URL reference

| URL | Result |
|-----|--------|
| *(unset or blank)* | SQLite at `<project>/db.sqlite3` |
| `sqlite:///data/flack.sqlite3` | SQLite, path relative to the project directory |
| `sqlite:////var/lib/flack/db.sqlite3` | SQLite, absolute path |
| `sqlite:///:memory:` | SQLite in memory (lost when the process exits) |
| `postgres://flack:secret@db.example.com:5432/flack` | PostgreSQL | <!-- pragma: allowlist secret -->
| `postgresql://flack:secret@db.example.com/flack?sslmode=verify-full&sslrootcert=/etc/flack/db-ca.pem` | PostgreSQL over TLS | <!-- pragma: allowlist secret -->
| `mysql://flack:secret@db.example.com:3306/flack` | MySQL/MariaDB | <!-- pragma: allowlist secret -->
| `mysql://flack:secret@db.example.com/flack?ssl-mode=VERIFY_IDENTITY&ssl_ca=/etc/flack/db-ca.pem` | MySQL/MariaDB over TLS | <!-- pragma: allowlist secret -->

SQLite accepts an optional `?timeout=<seconds>` (the sqlite3 busy timeout).

PostgreSQL query parameters passed to the driver: `sslmode` (`disable`,
`allow`, `prefer`, `require`, `verify-ca`, `verify-full`), `sslrootcert`,
`sslcert`, `sslkey`, `sslcrl`, `connect_timeout`, `application_name`, and
`host`/`port` (e.g. `postgres:///flack?host=/var/run/postgresql` for a Unix socket).

MySQL/MariaDB defaults and parameters:

- `charset=utf8mb4` and `init_command=SET sql_mode='STRICT_TRANS_TABLES'` are set
  unless the URL overrides them.
- TLS: `ssl_ca`/`ssl-ca`, `ssl_cert`/`ssl-cert`, `ssl_key`/`ssl-key`,
  `ssl_capath`, `ssl=true`/`ssl=false`, and
  `ssl-mode=DISABLED|PREFERRED|REQUIRED|VERIFY_CA|VERIFY_IDENTITY`
  (`VERIFY_CA`/`VERIFY_IDENTITY` require `ssl_ca`).
- `unix_socket=/run/mysqld/mysqld.sock`, `connect_timeout=<seconds>`.

Unknown schemes, unknown query parameters, missing database names and malformed
URLs stop startup with `django.core.exceptions.ImproperlyConfigured` and a
message that does not repeat the password. Parsing lives in
[`chat/db_config.py`](../chat/db_config.py) and uses only the Python standard
library, so SQLite installs gain no new dependency.

## PostgreSQL

1. Install the driver into Flack's virtualenv:

   ```bash
   pip install -r requirements-postgres.txt   # psycopg 3 (binary wheels)
   ```

2. Create a role and database (as a PostgreSQL administrator):

   ```sql
   CREATE ROLE flack LOGIN PASSWORD 'replace-with-a-strong-password';  -- pragma: allowlist secret
   CREATE DATABASE flack OWNER flack ENCODING 'UTF8';
   ```

3. Set `DATABASE_URL`:

   ```bash
   # Same host, TCP:
   DATABASE_URL=postgres://flack:replace-with-a-strong-password@127.0.0.1:5432/flack  # pragma: allowlist secret
   # Same host, Unix socket:
   DATABASE_URL=postgres:///flack?host=/var/run/postgresql
   # Remote host with verified TLS:
   DATABASE_URL=postgresql://flack:replace-with-a-strong-password@db.example.com:5432/flack?sslmode=verify-full&sslrootcert=/etc/flack/db-ca.pem  # pragma: allowlist secret
   ```

4. Create the schema and restart:

   ```bash
   python manage.py migrate
   ```

## MySQL / MariaDB

1. Install a driver into Flack's virtualenv:

   ```bash
   pip install -r requirements-mysql.txt   # PyMySQL, pure Python, no system libraries
   ```

   `requirements-mysql.txt` installs **PyMySQL**, a pure-Python driver, so no
   compiler or client libraries are needed. `settings.py` registers PyMySQL as
   `MySQLdb` automatically when `mysqlclient` is not installed.
   **mysqlclient** (a C extension) also works if you prefer it:
   `pip install mysqlclient==2.3.2`. It needs the MariaDB/MySQL client
   development files and a compiler (Debian/Ubuntu:
   `sudo apt install default-libmysqlclient-dev build-essential pkg-config`;
   Fedora/RHEL: `sudo dnf install mariadb-connector-c-devel gcc pkgconf-pkg-config`).
   If both are installed, mysqlclient is used.

2. Create the database with `utf8mb4` and a user:

   ```sql
   CREATE DATABASE flack CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'flack'@'localhost' IDENTIFIED BY 'replace-with-a-strong-password';
   GRANT ALL PRIVILEGES ON flack.* TO 'flack'@'localhost';
   ```

   Use an InnoDB **DYNAMIC** (or COMPRESSED) row format, the default on
   MySQL 5.7.7+ and MariaDB 10.2+. It allows index keys up to 3072 bytes.
   Two built-in unique keys are larger than the legacy 767-byte limit with
   `utf8mb4`: Django's `django_content_type (app_label, model)` (200
   characters) and django-apscheduler's `django_apscheduler_djangojob.id`
   (255 characters). Supported server versions: MySQL 8.0.11+ or MariaDB 10.5+.

3. Set `DATABASE_URL`:

   ```bash
   # Same host, TCP:
   DATABASE_URL=mysql://flack:replace-with-a-strong-password@127.0.0.1:3306/flack  # pragma: allowlist secret
   # Same host, Unix socket:
   DATABASE_URL=mysql://flack:replace-with-a-strong-password@localhost/flack?unix_socket=/run/mysqld/mysqld.sock  # pragma: allowlist secret
   # Remote host with verified TLS:
   DATABASE_URL=mysql://flack:replace-with-a-strong-password@db.example.com:3306/flack?ssl-mode=VERIFY_IDENTITY&ssl_ca=/etc/flack/db-ca.pem  # pragma: allowlist secret
   ```

   We recommend `ssl-mode=VERIFY_IDENTITY` together with `ssl_ca` whenever Flack
   connects to MySQL/MariaDB over the network. It encrypts the connection and verifies
   both the server certificate and the host name. `ssl-mode=REQUIRED` only encrypts
   the connection and does not check the server certificate.

4. Create the schema and restart:

   ```bash
   python manage.py migrate
   ```

MariaDB note: Django's MySQL backend warns if a MariaDB server is older than
Django's minimum supported version.

## Connection handling

| Variable | Default | Meaning |
|----------|---------|---------|
| `FLACK_DB_CONN_MAX_AGE` | `0` for SQLite, `60` for PostgreSQL/MySQL | Seconds a connection is kept open and reused. `0` opens a connection per request; `-1` or `none` keeps it open indefinitely. |
| `FLACK_DB_CONN_HEALTH_CHECKS` | `True` | Ping reused persistent connections and reconnect if the server dropped them. |

Persistent connections reduce connection setup overhead for PostgreSQL and
MySQL. Each gunicorn worker and the scheduler keep their own connections, so
make sure the database's `max_connections` covers
`workers × connections per worker`. Django's persistent connections are not a
pool shared across workers; for many workers, an external pooler such as
PgBouncer (transaction pooling needs care with server-side cursors) can sit in
front of PostgreSQL.

## Migrating existing SQLite data

Django's `dumpdata`/`loaddata` moves the data between backends. Do this during
a maintenance window.

1. **Stop Flack** (web and scheduler) so nothing writes during the export.

   ```bash
   sudo systemctl stop flack-web flack-scheduler
   ```

2. **Back up the SQLite database** (and keep the backup):

   ```bash
   cp db.sqlite3 db.sqlite3.backup-$(date +%Y%m%d)
   ```

3. **Export** from SQLite, with `DATABASE_URL` still unset so the source is
   `db.sqlite3`:

   ```bash
   python manage.py dumpdata --natural-foreign --natural-primary \
       -e contenttypes -e auth.Permission --indent 2 > flack-export.json
   ```

4. **Prepare the new database** (create it and install the driver, see above)
   and point `DATABASE_URL` at it.

5. **Create the schema** in the new database:

   ```bash
   python manage.py migrate
   ```

6. **Import** the export:

   ```bash
   python manage.py loaddata flack-export.json
   ```

   `loaddata` resets PostgreSQL ID sequences. On MySQL/MariaDB, IDs are stored
   explicitly and `AUTO_INCREMENT` continues after the largest imported ID.

7. **Verify**: compare counts, e.g.

   ```bash
   python manage.py shell -c "from django.contrib.auth.models import User; from chat.models import Channel, Message; print(User.objects.count(), Channel.objects.count(), Message.objects.count())"
   ```

   against the same command run earlier on SQLite, then log in and check a few
   channels, DMs, attachments and the admin pages.

8. **Restart** Flack:

   ```bash
   sudo systemctl start flack-web flack-scheduler
   ```

Keep `db.sqlite3` and the export until you are satisfied; to roll back, unset
`DATABASE_URL` and restart. Store the export securely: it contains password
hashes and messages. Delete it when no longer needed.

Uploaded files (`media/`) and `app_settings.json` are not in the database and
do not need to move.

## Running the test suite on PostgreSQL or MariaDB

`python manage.py test chat` passes on SQLite, which is what CI uses. On
PostgreSQL and MariaDB the WebSocket tests that use Channels'
`WebsocketCommunicator` inside Django's `TestCase` fail for a test-harness
reason, not an application bug: `TestCase` wraps each test in a transaction,
and Channels' `database_sync_to_async` calls `close_old_connections()`, which
closes a connection whose autocommit state differs from the default (as it does
inside that transaction). SQLite's test database is in-memory, where Django
ignores `close()` to avoid destroying it, so the SQLite suite is unaffected.
The application itself does not keep a transaction open across
`database_sync_to_async` calls.

To run the suite against another backend anyway, use a throwaway test-only
shim on `PYTHONPATH` that skips closing connections inside an atomic block,
for example `sitecustomize.py`:

```python
from django.db.backends.base.base import BaseDatabaseWrapper

_close = BaseDatabaseWrapper.close

def close(self):
    if self.in_atomic_block:
        return
    return _close(self)

BaseDatabaseWrapper.close = close
```

The database user needs permission to create the test database
(PostgreSQL: `ALTER ROLE flack CREATEDB`).
