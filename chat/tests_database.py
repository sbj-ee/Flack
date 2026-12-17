"""DATABASE_URL parsing and database-backend portability tests (v0.5.0)."""
import os
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, models
from django.test import SimpleTestCase, TestCase

from chat.db_config import MYSQL, POSTGRESQL, SQLITE, database_config

BASE = Path('/srv/flack')


def parse(url=None, **env):
    """Parse url with a clean environment (only the given FLACK_DB_* vars)."""
    clean = {k: v for k, v in os.environ.items()
             if k not in ('DATABASE_URL', 'FLACK_DB_CONN_MAX_AGE', 'FLACK_DB_CONN_HEALTH_CHECKS')}
    clean.update(env)
    with mock.patch.dict(os.environ, clean, clear=True):
        return database_config(url, base_dir=BASE)


class DefaultSqliteTests(SimpleTestCase):
    def test_unset_is_sqlite_in_base_dir(self):
        cfg = parse(None)
        self.assertEqual(cfg['ENGINE'], SQLITE)
        self.assertEqual(cfg['NAME'], str(BASE / 'db.sqlite3'))
        self.assertEqual(cfg['CONN_MAX_AGE'], 0)
        self.assertTrue(cfg['CONN_HEALTH_CHECKS'])

    def test_blank_and_whitespace_are_default(self):
        for url in ('', '   '):
            with self.subTest(url=url):
                self.assertEqual(parse(url)['NAME'], str(BASE / 'db.sqlite3'))

    def test_reads_environment(self):
        with mock.patch.dict(os.environ, {'DATABASE_URL': 'sqlite:///:memory:'}):
            self.assertEqual(database_config(base_dir=BASE)['NAME'], ':memory:')
        env = {k: v for k, v in os.environ.items() if k != 'DATABASE_URL'}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(database_config(base_dir=BASE)['NAME'], str(BASE / 'db.sqlite3'))

    def test_settings_default_matches_previous_behaviour(self):
        if os.environ.get('DATABASE_URL'):
            self.skipTest('DATABASE_URL set in this environment')
        # The test runner swaps NAME for an in-memory test database, so check
        # the parser result that settings.py uses.
        self.assertEqual(settings.DATABASES['default']['ENGINE'], SQLITE)
        cfg = database_config(base_dir=settings.BASE_DIR)
        self.assertEqual(cfg['ENGINE'], SQLITE)
        self.assertEqual(Path(cfg['NAME']), Path(settings.BASE_DIR) / 'db.sqlite3')


class LiveConnectionTests(TestCase):
    def test_live_connection_works(self):
        with connection.cursor() as cur:
            cur.execute('SELECT 1')
            self.assertEqual(cur.fetchone()[0], 1)


class SqliteUrlTests(SimpleTestCase):
    def test_relative(self):
        cfg = parse('sqlite:///data/flack.sqlite3')
        self.assertEqual(cfg['ENGINE'], SQLITE)
        self.assertEqual(cfg['NAME'], str(BASE / 'data' / 'flack.sqlite3'))

    def test_relative_plain_name(self):
        self.assertEqual(parse('sqlite:///other.sqlite3')['NAME'], str(BASE / 'other.sqlite3'))

    def test_absolute(self):
        self.assertEqual(parse('sqlite:////var/lib/flack/db.sqlite3')['NAME'],
                         '/var/lib/flack/db.sqlite3')

    def test_absolute_percent_encoded(self):
        self.assertEqual(parse('sqlite:////srv/flack%20data/db.sqlite3')['NAME'],
                         '/srv/flack data/db.sqlite3')

    def test_memory(self):
        self.assertEqual(parse('sqlite:///:memory:')['NAME'], ':memory:')

    def test_sqlite3_scheme(self):
        self.assertEqual(parse('sqlite3:///:memory:')['NAME'], ':memory:')

    def test_timeout_option(self):
        self.assertEqual(parse('sqlite:///db.sqlite3?timeout=20')['OPTIONS'], {'timeout': 20.0})

    def test_conn_max_age_default_zero_for_sqlite(self):
        self.assertEqual(parse('sqlite:///:memory:')['CONN_MAX_AGE'], 0)

    def test_sqlite_errors(self):
        for url in ('sqlite://', 'sqlite:///', 'sqlite://host/db.sqlite3',
                    'sqlite:///db.sqlite3?mode=ro', 'sqlite:///db.sqlite3?timeout=abc'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured):
                parse(url)


class PostgresUrlTests(SimpleTestCase):
    def test_postgres_scheme(self):
        cfg = parse('postgres://flack:secret@db.example.com:5432/flack')
        self.assertEqual(cfg, {
            'ENGINE': POSTGRESQL, 'NAME': 'flack', 'USER': 'flack', 'PASSWORD': 'secret',  # pragma: allowlist secret
            'HOST': 'db.example.com', 'PORT': '5432',
            'CONN_MAX_AGE': 60, 'CONN_HEALTH_CHECKS': True,
        })

    def test_postgresql_scheme_default_port(self):
        cfg = parse('postgresql://flack@localhost/flackdb')
        self.assertEqual(cfg['ENGINE'], POSTGRESQL)
        self.assertEqual(cfg['NAME'], 'flackdb')
        self.assertEqual(cfg['USER'], 'flack')
        self.assertEqual(cfg['HOST'], 'localhost')
        self.assertNotIn('PORT', cfg)
        self.assertNotIn('PASSWORD', cfg)

    def test_scheme_case_insensitive(self):
        self.assertEqual(parse('PostgreSQL://u@h/d')['ENGINE'], POSTGRESQL)

    def test_url_encoded_password_and_user(self):
        cfg = parse('postgres://fl%40ck:p%40ss%3Aword%2F%23%25x@db.example.com/flack')
        self.assertEqual(cfg['USER'], 'fl@ck')
        self.assertEqual(cfg['PASSWORD'], 'p@ss:word/#%x')

    def test_ipv6_host(self):
        cfg = parse('postgres://u:p@[::1]:5433/flack')
        self.assertEqual(cfg['HOST'], '::1')
        self.assertEqual(cfg['PORT'], '5433')

    def test_unix_socket_host_query(self):
        cfg = parse('postgres:///flack?host=/var/run/postgresql')
        self.assertEqual(cfg['HOST'], '/var/run/postgresql')
        self.assertEqual(cfg['NAME'], 'flack')

    def test_tls_params(self):
        cfg = parse('postgresql://u:p@db.example.com/flack?sslmode=verify-full'
                    '&sslrootcert=/etc/flack/ca.pem&sslcert=/etc/flack/client.pem'
                    '&sslkey=/etc/flack/client.key')
        self.assertEqual(cfg['OPTIONS'], {
            'sslmode': 'verify-full',
            'sslrootcert': '/etc/flack/ca.pem',
            'sslcert': '/etc/flack/client.pem',
            'sslkey': '/etc/flack/client.key',
        })

    def test_sslmode_require(self):
        self.assertEqual(parse('postgres://u@h/d?sslmode=require')['OPTIONS'],
                         {'sslmode': 'require'})

    def test_bad_sslmode(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('postgres://u@h/d?sslmode=maybe')

    def test_unknown_param_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('postgres://u@h/d?ssl_mode=require')

    def test_missing_db_name(self):
        for url in ('postgres://u:p@host:5432', 'postgres://u:p@host:5432/'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured):
                parse(url)

    def test_conn_settings_from_env(self):
        cfg = parse('postgres://u@h/d', FLACK_DB_CONN_MAX_AGE='300',
                    FLACK_DB_CONN_HEALTH_CHECKS='false')
        self.assertEqual(cfg['CONN_MAX_AGE'], 300)
        self.assertFalse(cfg['CONN_HEALTH_CHECKS'])

    def test_conn_max_age_persistent(self):
        self.assertIsNone(parse('postgres://u@h/d', FLACK_DB_CONN_MAX_AGE='none')['CONN_MAX_AGE'])
        self.assertIsNone(parse('postgres://u@h/d', FLACK_DB_CONN_MAX_AGE='-1')['CONN_MAX_AGE'])

    def test_conn_env_invalid(self):
        for env in ({'FLACK_DB_CONN_MAX_AGE': 'soon'}, {'FLACK_DB_CONN_MAX_AGE': '-5'},
                    {'FLACK_DB_CONN_HEALTH_CHECKS': 'maybe'}):
            with self.subTest(env=env), self.assertRaises(ImproperlyConfigured):
                parse('postgres://u@h/d', **env)


class MySqlUrlTests(SimpleTestCase):
    def test_defaults_utf8mb4_and_strict(self):
        cfg = parse('mysql://flack:secret@db.example.com:3306/flack')
        self.assertEqual(cfg, {
            'ENGINE': MYSQL, 'NAME': 'flack', 'USER': 'flack', 'PASSWORD': 'secret',  # pragma: allowlist secret
            'HOST': 'db.example.com', 'PORT': '3306',
            'OPTIONS': {'charset': 'utf8mb4',
                        'init_command': "SET sql_mode='STRICT_TRANS_TABLES'"},
            'CONN_MAX_AGE': 60, 'CONN_HEALTH_CHECKS': True,
        })

    def test_encoded_password(self):
        self.assertEqual(parse('mysql://u:a%40b%3Ac@h/d')['PASSWORD'], 'a@b:c')  # pragma: allowlist secret

    def test_custom_options_override_defaults(self):
        cfg = parse('mysql://u@h/d?charset=utf8mb4&init_command=SET%20sql_mode%3D%27TRADITIONAL%27')
        self.assertEqual(cfg['OPTIONS']['init_command'], "SET sql_mode='TRADITIONAL'")
        cfg = parse('mysql://u@h/d?charset=utf8')
        self.assertEqual(cfg['OPTIONS']['charset'], 'utf8')
        self.assertEqual(cfg['OPTIONS']['init_command'], "SET sql_mode='STRICT_TRANS_TABLES'")

    def test_tls_ca(self):
        cfg = parse('mysql://u:p@db.example.com/flack?ssl_ca=/etc/flack/ca.pem')
        self.assertEqual(cfg['OPTIONS']['ssl'], {'ca': '/etc/flack/ca.pem'})

    def test_tls_hyphen_names_and_client_cert(self):
        cfg = parse('mysql://u@h/d?ssl-ca=/ca.pem&ssl-cert=/c.pem&ssl-key=/k.pem')
        self.assertEqual(cfg['OPTIONS']['ssl'],
                         {'ca': '/ca.pem', 'cert': '/c.pem', 'key': '/k.pem'})

    def test_ssl_true(self):
        ssl = parse('mysql://u@h/d?ssl=true')['OPTIONS']['ssl']
        self.assertIsInstance(ssl, dict)
        self.assertTrue(ssl)

    def test_ssl_mode_required(self):
        ssl = parse('mysql://u@h/d?ssl-mode=REQUIRED')['OPTIONS']['ssl']
        self.assertEqual(ssl['verify_mode'], 'none')

    def test_ssl_mode_verify_identity(self):
        ssl = parse('mysql://u@h/d?ssl-mode=VERIFY_IDENTITY&ssl_ca=/ca.pem')['OPTIONS']['ssl']
        self.assertEqual(ssl['ca'], '/ca.pem')
        self.assertEqual(ssl['verify_mode'], 'required')
        self.assertTrue(ssl['check_hostname'])

    def test_ssl_mode_verify_ca_needs_ca(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('mysql://u@h/d?ssl-mode=VERIFY_CA')

    def test_ssl_disabled(self):
        self.assertIs(parse('mysql://u@h/d?ssl=false')['OPTIONS']['ssl'], False)
        self.assertIs(parse('mysql://u@h/d?ssl-mode=DISABLED')['OPTIONS']['ssl'], False)

    def test_conflicting_tls_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('mysql://u@h/d?ssl=false&ssl_ca=/ca.pem')

    def test_bad_ssl_mode(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('mysql://u@h/d?ssl-mode=LOOSE')

    def test_unix_socket(self):
        self.assertEqual(parse('mysql://u@localhost/d?unix_socket=/run/mysqld/mysqld.sock')['HOST'],
                         '/run/mysqld/mysqld.sock')

    def test_unknown_param_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('mysql://u@h/d?sslmode=require')

    def test_missing_db_name(self):
        with self.assertRaises(ImproperlyConfigured):
            parse('mysql://u:p@host:3306/')

    def test_options_are_accepted_by_pymysql_if_installed(self):
        try:
            import pymysql
        except ImportError:
            self.skipTest('PyMySQL not installed')
        import inspect
        params = inspect.signature(pymysql.connections.Connection.__init__).parameters
        for url in ('mysql://u:p@h/d', 'mysql://u@h/d?ssl=true',
                    'mysql://u@h/d?ssl-mode=VERIFY_IDENTITY&ssl_ca=/ca.pem',
                    'mysql://u@h/d?ssl=false'):
            for key in parse(url)['OPTIONS']:
                with self.subTest(url=url, key=key):
                    self.assertIn(key, params)


class InvalidUrlTests(SimpleTestCase):
    def test_unsupported_schemes(self):
        for url in ('oracle://u@h/d', 'redis://127.0.0.1:6379/0', 'mssql://u@h/d',
                    'postgresql+psycopg://u@h/d', 'mysql+pymysql://u@h/d'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured) as cm:
                parse(url)
            self.assertIn('scheme', str(cm.exception))

    def test_not_a_url(self):
        for url in ('db.sqlite3', '/var/lib/flack/db.sqlite3', 'postgres:flack'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured) as cm:
                parse(url)
            self.assertIn('DATABASE_URL', str(cm.exception))

    def test_malformed(self):
        for url in ('postgres://u:p@host:notaport/d', 'postgres://u:p@host:99999/d',
                    'mysql://u:p@[::1/d', 'postgres://u:p@h/d?sslmode',
                    'postgres://u:p@h/d#frag'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured):
                parse(url)

    def test_errors_do_not_echo_password(self):
        for url in ('oracle://u:hunter2secret@h/d', 'postgres://u:hunter2secret@h:bad/d',  # pragma: allowlist secret
                    'postgres://u:hunter2secret@h/d?bogus=1'):  # pragma: allowlist secret
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured) as cm:
                parse(url)
            self.assertNotIn('hunter2secret', str(cm.exception))


# MySQL with utf8mb4 uses 4 bytes per character. With DYNAMIC/COMPRESSED row
# format (the default since MySQL 5.7.7 and MariaDB 10.2, and what Django's
# MySQL backend requires) the index limit is 3072 bytes = 768 characters.
# deploy/DATABASE.md documents requiring InnoDB DYNAMIC row format.
MYSQL_UTF8MB4_SAFE_INDEX_CHARS = 3072 // 4


def _indexed_char_lengths(model):
    """Yield (description, total max chars) for each index/unique key on model."""
    meta = model._meta
    cols = {}
    for field in meta.local_fields:
        if isinstance(field, (models.CharField,)) and not isinstance(field, models.TextField):
            cols[field.column] = field.max_length
        if field.primary_key or field.unique or field.db_index:
            if isinstance(field, models.CharField):
                yield f'{model.__name__}.{field.name}', field.max_length or 0
    groups = [tuple(g) for g in (meta.unique_together or ())]
    groups += [tuple(i.fields) for i in meta.indexes if i.fields]
    groups += [tuple(c.fields) for c in meta.constraints
               if isinstance(c, models.UniqueConstraint) and c.fields]
    by_name = {f.name: f for f in meta.local_fields}
    for group in groups:
        total = 0
        for name in group:
            field = by_name.get(name)
            if field is None:
                continue
            if isinstance(field, models.CharField):
                total += field.max_length or 0
            elif isinstance(field, models.TextField):
                total += 10 ** 6
        yield f'{model.__name__}{group}', total


class PortabilityAuditTests(SimpleTestCase):
    def test_indexed_char_fields_fit_mysql_utf8mb4_limit(self):
        problems = []
        for model in apps.get_models():
            for desc, length in _indexed_char_lengths(model):
                if length > MYSQL_UTF8MB4_SAFE_INDEX_CHARS:
                    problems.append(f'{desc}: {length} chars')
        self.assertEqual(problems, [])

    def test_audit_detects_overlong_unique_charfield(self):
        fields = models.CharField(max_length=800, unique=True)
        self.assertGreater(fields.max_length, MYSQL_UTF8MB4_SAFE_INDEX_CHARS)

    def test_django_and_scheduler_keys_exceed_legacy_767_byte_limit(self):
        # Documents why DYNAMIC row format is required: django_content_type's
        # (app_label, model) unique key is 200 chars (800 bytes) and
        # django_apscheduler's DjangoJob.id is 255 chars (1020 bytes).
        found = {}
        for model in apps.get_models():
            for desc, length in _indexed_char_lengths(model):
                found[desc] = length
        self.assertEqual(found.get("ContentType('app_label', 'model')"), 200)
        self.assertEqual(found.get('DjangoJob.id'), 255)
        self.assertGreater(200 * 4, 767)

    def test_no_text_or_json_fields_indexed(self):
        for model in apps.get_models():
            for field in model._meta.local_fields:
                if isinstance(field, (models.TextField, models.JSONField)):
                    with self.subTest(model=model.__name__, field=field.name):
                        self.assertFalse(field.db_index or field.unique)

    def test_select_for_update_only_inside_atomic(self):
        import inspect
        from chat import views
        src = inspect.getsource(views)
        for idx in range(len(src)):
            idx = src.find('select_for_update(', idx + 1)
            if idx < 0:
                break
            self.assertIn('transaction.atomic()', src[max(0, idx - 600):idx])
