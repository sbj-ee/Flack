"""Build Django's DATABASES setting from the DATABASE_URL environment variable.

Zero dependencies (standard library only), so SQLite keeps working out of the
box with no new base requirements. See deploy/DATABASE.md.

Supported URLs (DATABASE_URL unset or blank -> SQLite at BASE_DIR/db.sqlite3):

    sqlite:///relative/path.sqlite3     relative to BASE_DIR
    sqlite:////absolute/path.sqlite3
    sqlite:///:memory:
    postgres://user:pass@host:5432/dbname[?sslmode=require&sslrootcert=...]  # pragma: allowlist secret
    postgresql://...                    (same as postgres://)
    mysql://user:pass@host:3306/dbname[?ssl-mode=REQUIRED&ssl_ca=...]  # pragma: allowlist secret

Connection behaviour:
    FLACK_DB_CONN_MAX_AGE         seconds to keep connections open
                                  (default 0 for SQLite, 60 for Postgres/MySQL;
                                  0 closes after each request, -1 keeps forever)
    FLACK_DB_CONN_HEALTH_CHECKS   True (default) / False
"""
import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

SQLITE = 'django.db.backends.sqlite3'
POSTGRESQL = 'django.db.backends.postgresql'
MYSQL = 'django.db.backends.mysql'

_SCHEMES = {
    'sqlite': SQLITE,
    'sqlite3': SQLITE,
    'postgres': POSTGRESQL,
    'postgresql': POSTGRESQL,
    'mysql': MYSQL,
}

# Query parameters passed through to libpq via OPTIONS.
_PG_OPTIONS = {
    'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'sslcrl', 'sslcrldir',
    'sslpassword', 'connect_timeout', 'application_name', 'target_session_attrs',
    'options', 'passfile', 'gssencmode', 'channel_binding', 'service',
}

# Query parameters for MySQL/MariaDB TLS (mysqlclient and PyMySQL).
_MYSQL_SSL_KEYS = {
    'ssl_ca': 'ca', 'ssl-ca': 'ca',
    'ssl_cert': 'cert', 'ssl-cert': 'cert',
    'ssl_key': 'key', 'ssl-key': 'key',
    'ssl_capath': 'capath', 'ssl-capath': 'capath',
}
_MYSQL_SSL_MODES = {
    'DISABLED', 'PREFERRED', 'REQUIRED', 'VERIFY_CA', 'VERIFY_IDENTITY',
}
_MYSQL_OPTIONS = {'charset', 'init_command', 'unix_socket', 'connect_timeout'}

_TRUE = ('1', 'true', 'yes', 'on')
_FALSE = ('0', 'false', 'no', 'off')

MYSQL_DEFAULT_CHARSET = 'utf8mb4'
MYSQL_DEFAULT_INIT_COMMAND = "SET sql_mode='STRICT_TRANS_TABLES'"


def _bool_env(name, default):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == '':
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ImproperlyConfigured(
        f"{name} must be a boolean (true/false, 1/0, yes/no, on/off); got {raw!r}"
    )


def _conn_max_age(engine):
    default = 0 if engine == SQLITE else 60
    raw = os.environ.get('FLACK_DB_CONN_MAX_AGE')
    if raw is None or raw.strip() == '':
        return default
    value = raw.strip().lower()
    if value in ('none', 'persistent'):
        return None
    try:
        age = int(value)
    except ValueError:
        raise ImproperlyConfigured(
            "FLACK_DB_CONN_MAX_AGE must be an integer number of seconds "
            f"(or 'none' for persistent connections); got {raw!r}"
        ) from None
    if age == -1:
        return None  # Django spells persistent connections as None
    if age < -1:
        raise ImproperlyConfigured(
            "FLACK_DB_CONN_MAX_AGE must be >= -1 (-1 = persistent connections)"
        )
    return age


def _split(url):
    try:
        parts = urlsplit(url)
        # Accessing .port validates that it is numeric and in range.
        parts.port
    except ValueError as exc:
        raise ImproperlyConfigured(f"DATABASE_URL is malformed: {exc}") from None
    if parts.fragment:
        raise ImproperlyConfigured(
            "DATABASE_URL must not contain a '#' fragment "
            "(percent-encode '#' in a password as %23)"
        )
    return parts


def _query(parts):
    try:
        return parse_qsl(parts.query, keep_blank_values=True, strict_parsing=bool(parts.query))
    except ValueError:
        raise ImproperlyConfigured("DATABASE_URL has a malformed query string") from None


def _sqlite(parts, base_dir):
    if parts.netloc:
        raise ImproperlyConfigured(
            "SQLite DATABASE_URL must not include a host: use sqlite:///relative.sqlite3, "
            "sqlite:////absolute/path.sqlite3 or sqlite:///:memory:"
        )
    path = unquote(parts.path)
    if not path.startswith('/'):
        raise ImproperlyConfigured(
            "SQLite DATABASE_URL needs a path: sqlite:///relative.sqlite3, "
            "sqlite:////absolute/path.sqlite3 or sqlite:///:memory:"
        )
    path = path[1:]
    if not path:
        raise ImproperlyConfigured("SQLite DATABASE_URL is missing the database file path")
    options = {}
    for key, value in _query(parts):
        if key == 'timeout':
            try:
                options['timeout'] = float(value)
            except ValueError:
                raise ImproperlyConfigured("SQLite DATABASE_URL timeout must be a number") from None
        else:
            raise ImproperlyConfigured(f"Unsupported SQLite DATABASE_URL parameter {key!r}")
    if path in (':memory:', 'file::memory:'):
        name = ':memory:'
    elif path.startswith('/'):
        name = path  # sqlite:////abs -> path was //abs
    else:
        name = str(Path(base_dir) / path)
    config = {'ENGINE': SQLITE, 'NAME': name}
    if options:
        config['OPTIONS'] = options
    return config


def _credentials(parts):
    cfg = {}
    if parts.username is not None:
        cfg['USER'] = unquote(parts.username)
    if parts.password is not None:
        cfg['PASSWORD'] = unquote(parts.password)
    if parts.hostname:
        cfg['HOST'] = unquote(parts.hostname)
    if parts.port:
        cfg['PORT'] = str(parts.port)
    return cfg


def _dbname(parts, kind):
    name = unquote(parts.path[1:]) if parts.path.startswith('/') else unquote(parts.path)
    if not name:
        raise ImproperlyConfigured(f"{kind} DATABASE_URL is missing the database name")
    if '/' in name:
        raise ImproperlyConfigured(f"{kind} DATABASE_URL database name must not contain '/'")
    return name


def _postgres(parts):
    config = {'ENGINE': POSTGRESQL, 'NAME': _dbname(parts, 'PostgreSQL')}
    config.update(_credentials(parts))
    options = {}
    for key, value in _query(parts):
        if key == 'host':
            # libpq style: ?host=/var/run/postgresql for a Unix socket.
            config['HOST'] = value
        elif key == 'port':
            config['PORT'] = value
        elif key in _PG_OPTIONS:
            options[key] = value
        else:
            raise ImproperlyConfigured(f"Unsupported PostgreSQL DATABASE_URL parameter {key!r}")
    if 'sslmode' in options and options['sslmode'] not in (
        'disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full'
    ):
        raise ImproperlyConfigured(
            "PostgreSQL sslmode must be one of disable, allow, prefer, require, "
            "verify-ca, verify-full"
        )
    if options:
        config['OPTIONS'] = options
    return config


def _mysql(parts):
    config = {'ENGINE': MYSQL, 'NAME': _dbname(parts, 'MySQL')}
    config.update(_credentials(parts))
    options = {
        'charset': MYSQL_DEFAULT_CHARSET,
        'init_command': MYSQL_DEFAULT_INIT_COMMAND,
    }
    ssl = {}
    ssl_flag = None
    ssl_mode = None
    for key, value in _query(parts):
        if key in _MYSQL_SSL_KEYS:
            ssl[_MYSQL_SSL_KEYS[key]] = value
        elif key in ('ssl-mode', 'ssl_mode'):
            ssl_mode = value.strip().upper().replace('-', '_')
            if ssl_mode not in _MYSQL_SSL_MODES:
                raise ImproperlyConfigured(
                    "MySQL ssl-mode must be one of " + ', '.join(sorted(_MYSQL_SSL_MODES))
                )
        elif key == 'ssl':
            v = value.strip().lower()
            if v in _TRUE:
                ssl_flag = True
            elif v in _FALSE:
                ssl_flag = False
            else:
                raise ImproperlyConfigured("MySQL DATABASE_URL ssl must be true or false")
        elif key in _MYSQL_OPTIONS:
            if key == 'connect_timeout':
                try:
                    options[key] = int(value)
                except ValueError:
                    raise ImproperlyConfigured("MySQL connect_timeout must be an integer") from None
            elif key == 'unix_socket':
                config['HOST'] = value
            else:
                options[key] = value
        else:
            raise ImproperlyConfigured(f"Unsupported MySQL DATABASE_URL parameter {key!r}")

    tls_off = ssl_flag is False or ssl_mode == 'DISABLED'
    tls_on = bool(ssl) or ssl_flag is True or (ssl_mode is not None and ssl_mode != 'DISABLED')
    if tls_off and (tls_on or (ssl_flag is False and ssl_mode not in (None, 'DISABLED'))):
        raise ImproperlyConfigured(
            "MySQL DATABASE_URL disables TLS but also enables it or supplies ssl_ca/ssl_cert/ssl_key"
        )
    if tls_off:
        # ssl=False is understood by both mysqlclient and PyMySQL.
        options['ssl'] = False
    elif tls_on:
        if ssl_mode in ('VERIFY_CA', 'VERIFY_IDENTITY'):
            if 'ca' not in ssl and 'capath' not in ssl:
                raise ImproperlyConfigured(
                    f"MySQL ssl-mode={ssl_mode} requires ssl_ca=<path to CA certificate>"
                )
            # PyMySQL verifies the CA whenever 'ca' is given; mysqlclient verifies
            # the server certificate when ssl is configured with a CA.
            ssl['verify_mode'] = 'required'
            if ssl_mode == 'VERIFY_IDENTITY':
                ssl['check_hostname'] = True
        elif ssl_mode in ('REQUIRED', 'PREFERRED'):
            # Encrypt, but do not require a verifiable server certificate.
            ssl.setdefault('verify_mode', 'none')
            ssl.setdefault('check_hostname', False)
        if not ssl:
            # ssl=true with no certificates: encrypt without verifying the
            # server certificate (a non-empty dict so PyMySQL enables TLS).
            ssl.update({'verify_mode': 'none', 'check_hostname': False})
        options['ssl'] = ssl
    config['OPTIONS'] = options
    return config


def database_config(url=None, base_dir=None):
    """Return a Django database config dict for `url` (default: $DATABASE_URL)."""
    if base_dir is None:
        base_dir = Path(__file__).resolve().parent.parent
    if url is None:
        url = os.environ.get('DATABASE_URL', '')
    url = (url or '').strip()

    if not url:
        config = {'ENGINE': SQLITE, 'NAME': str(Path(base_dir) / 'db.sqlite3')}
    else:
        if '://' not in url:
            raise ImproperlyConfigured(
                "DATABASE_URL must be a URL such as sqlite:///db.sqlite3, "
                "postgres://user:pass@host/dbname or mysql://user:pass@host/dbname"  # pragma: allowlist secret
            )
        parts = _split(url)
        engine = _SCHEMES.get(parts.scheme.lower())
        if engine is None:
            raise ImproperlyConfigured(
                f"Unsupported DATABASE_URL scheme {parts.scheme!r}; supported schemes: "
                "sqlite, postgres, postgresql, mysql"
            )
        if engine == SQLITE:
            config = _sqlite(parts, base_dir)
        elif engine == POSTGRESQL:
            config = _postgres(parts)
        else:
            config = _mysql(parts)

    config['CONN_MAX_AGE'] = _conn_max_age(config['ENGINE'])
    config['CONN_HEALTH_CHECKS'] = _bool_env('FLACK_DB_CONN_HEALTH_CHECKS', True)
    return config


def install_pymysql_if_needed():
    """Let Django's MySQL backend use the pure-Python PyMySQL driver when
    mysqlclient (MySQLdb) is not installed. No-op when neither is installed
    (Django then raises its usual "Did you install mysqlclient?" error)."""
    import sys
    if 'MySQLdb' in sys.modules:
        return False
    try:
        import MySQLdb  # noqa: F401
        return False
    except ImportError:
        pass
    try:
        import pymysql
    except ImportError:
        return False
    pymysql.install_as_MySQLdb()
    return True
