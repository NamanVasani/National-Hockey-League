"""Account database backend: SQLite on localhost, Postgres (e.g. Supabase) when DATABASE_URL is set.

auth.py, admin.py and set_password.py keep writing their small SQLite-style SQL. When DATABASE_URL points at
Postgres, `connect()` hands back a wrapper that behaves like a `sqlite3.Connection` for the features those
modules use: `?` placeholders, `INSERT OR IGNORE`, `BEGIN IMMEDIATE`, `group_concat`, rows readable by index
or column name, `with connection:` commit/rollback, and `sqlite3.IntegrityError` on constraint violations.
Only the account database moves; the large sports/goal stores stay as SQLite files on the server disk.
"""
from contextlib import contextmanager
import os
import queue
import re
import sqlite3
import threading

SCHEMA_VERSION = 3
_LOCK_KEY = 4206_2026  # one advisory lock serializes "BEGIN IMMEDIATE" sections, like SQLite's write lock

# Postgres copy of auth.py's SQLite schema. TEXT timestamps stay ISO-8601 text so comparisons behave the same.
POSTGRES_SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
        password_hash TEXT NOT NULL, created_at TEXT NOT NULL, email_verified_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS email_verifications (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, token_hash TEXT NOT NULL UNIQUE,
        expires_at TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS social_identities (
        provider TEXT NOT NULL, subject TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id),
        PRIMARY KEY (provider, subject))''',
    '''CREATE TABLE IF NOT EXISTS oauth_flows (
        state_hash TEXT PRIMARY KEY, provider TEXT NOT NULL, nonce TEXT NOT NULL, expires_at TEXT NOT NULL,
        linking_session TEXT REFERENCES sessions(token_hash) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS prediction_snapshots (
        game_id BIGINT PRIMARY KEY, game_date TEXT NOT NULL, away TEXT NOT NULL, home TEXT NOT NULL,
        away_name TEXT NOT NULL, home_name TEXT NOT NULL, predicted_winner TEXT NOT NULL,
        predicted_winner_name TEXT NOT NULL, home_probability DOUBLE PRECISION NOT NULL, captured_at TEXT NOT NULL,
        captured_state TEXT NOT NULL, actual_winner TEXT, correct INTEGER, model_sha256 TEXT,
        excluded_from_performance INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE IF NOT EXISTS live_estimates (
        game_id BIGINT NOT NULL, bucket INTEGER NOT NULL, game_date TEXT NOT NULL, period INTEGER NOT NULL,
        seconds_remaining INTEGER NOT NULL, home_score INTEGER NOT NULL, away_score INTEGER NOT NULL,
        home_probability DOUBLE PRECISION NOT NULL CHECK(home_probability BETWEEN 0 AND 1),
        model_sha256 TEXT NOT NULL, captured_at TEXT NOT NULL, home_win INTEGER, PRIMARY KEY(game_id, bucket))''',
    '''CREATE TABLE IF NOT EXISTS reference_predictions (
        game_id BIGINT PRIMARY KEY, protocol TEXT NOT NULL,
        home_probability DOUBLE PRECISION NOT NULL CHECK(home_probability BETWEEN 0 AND 1),
        captured_at TEXT NOT NULL, start_time_utc TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS reference_protocols (
        protocol TEXT PRIMARY KEY, home_probability DOUBLE PRECISION NOT NULL, declared_at TEXT NOT NULL)''',
    # rowid is last so auth.py's positional "VALUES (?,?,?,?,?,?)" insert still fills the first six columns.
    '''CREATE TABLE IF NOT EXISTS pregame_inputs (
        game_id BIGINT NOT NULL, source TEXT NOT NULL, payload_sha256 TEXT NOT NULL, captured_at TEXT NOT NULL,
        start_time_utc TEXT NOT NULL, payload TEXT NOT NULL, rowid BIGINT GENERATED ALWAYS AS IDENTITY,
        PRIMARY KEY(game_id, source, payload_sha256))''',
    '''CREATE TABLE IF NOT EXISTS password_resets (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, token_hash TEXT NOT NULL UNIQUE,
        expires_at TEXT NOT NULL, created_at TEXT NOT NULL)''',
    'CREATE TABLE IF NOT EXISTS iceedge_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
) + tuple(  # Supabase also publishes the public schema through its web Data API: row level security with no
    # policies closes that door. The app connects as the table owner, which RLS does not restrict.
    f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY' for table in (
        'users', 'email_verifications', 'sessions', 'social_identities', 'oauth_flows', 'prediction_snapshots',
        'live_estimates', 'reference_predictions', 'reference_protocols', 'pregame_inputs', 'password_resets',
        'iceedge_meta'))
# Migration/export order respects foreign keys.
TABLES = ('users', 'email_verifications', 'sessions', 'social_identities', 'oauth_flows', 'password_resets',
          'prediction_snapshots', 'live_estimates', 'reference_predictions', 'reference_protocols', 'pregame_inputs')


def database_url():
    value = os.getenv('DATABASE_URL', '').strip()
    return value if value.startswith(('postgres://', 'postgresql://')) else ''


def using_postgres():
    return bool(database_url())


def translate(sql):
    """Rewrite the SQLite dialect used by auth/admin into Postgres."""
    stripped = sql.strip()
    if re.fullmatch(r'BEGIN\s+IMMEDIATE', stripped, re.I):
        return f'SELECT pg_advisory_xact_lock({_LOCK_KEY})'
    ignore = re.match(r'\s*INSERT\s+OR\s+IGNORE\s+INTO', sql, re.I)
    if ignore:
        sql = 'INSERT INTO' + sql[ignore.end():]
    sql = re.sub(r'group_concat\((\w+)\)', r"string_agg(\1, ',')", sql, flags=re.I)
    out, quoted = [], False
    for char in sql:
        if char == "'":
            quoted = not quoted
        if char == '%':
            out.append('%%')
        elif char == '?' and not quoted:
            out.append('%s')
        else:
            out.append(char)
    sql = ''.join(out)
    if ignore:
        sql = sql.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
    return sql


class Row:
    """sqlite3.Row look-alike: row[0], row['email'], dict(row), iteration."""
    __slots__ = ('_names', '_values')

    def __init__(self, names, values):
        self._names, self._values = names, tuple(values)

    def keys(self):
        return list(self._names)

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        try:
            return self._values[self._names.index(key)]
        except ValueError:
            raise IndexError('No item with that key') from None

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __eq__(self, other):
        return tuple(self) == tuple(other)

    def __hash__(self):
        return hash(self._values)


class _Cursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self.rowcount = cursor.rowcount
        self._names = [column.name for column in cursor.description] if cursor.description else []

    def fetchone(self):
        row = self._cursor.fetchone() if self._names else None
        return None if row is None else Row(self._names, row)

    def fetchall(self):
        return [Row(self._names, row) for row in self._cursor.fetchall()] if self._names else []

    def __iter__(self):
        return iter(self.fetchall())


class PostgresConnection:
    """The slice of sqlite3.Connection that auth.py, admin.py and set_password.py rely on."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, parameters=()):
        import psycopg
        try:
            cursor = self.raw.cursor()
            cursor.execute(translate(sql), tuple(parameters))
        except psycopg.IntegrityError as error:
            raise sqlite3.IntegrityError(str(error).splitlines()[0]) from error
        return _Cursor(cursor)

    def executemany(self, sql, rows):
        import psycopg
        try:
            cursor = self.raw.cursor()
            cursor.executemany(translate(sql), [tuple(row) for row in rows])
        except psycopg.IntegrityError as error:
            raise sqlite3.IntegrityError(str(error).splitlines()[0]) from error
        return _Cursor(cursor)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def __enter__(self):
        return self

    def __exit__(self, kind, _value, _traceback):
        if kind is None:
            self.raw.commit()
        else:
            self.raw.rollback()
        return False


class _Pool:
    """A few reusable connections: a fresh TLS connection to Supabase costs ~100 ms per request otherwise."""

    def __init__(self, url, size=4):
        self.url, self.size, self.idle, self.lock, self.ready = url, size, queue.LifoQueue(), threading.Lock(), False

    def _open(self):
        import psycopg
        # prepare_threshold=None keeps this compatible with Supabase's transaction pooler (port 6543).
        return psycopg.connect(self.url, connect_timeout=10, prepare_threshold=None,
                               application_name='iceedge')

    def get(self):
        while True:
            try:
                raw = self.idle.get_nowait()
            except queue.Empty:
                raw = self._open()
            if not raw.closed and not raw.broken:
                if raw.info.transaction_status != 0:  # not idle: discard any half-finished work
                    raw.rollback()
                return raw

    def put(self, raw):
        if raw.closed or raw.broken or self.idle.qsize() >= self.size:
            raw.close()
        else:
            self.idle.put(raw)


_pools = {}
_pools_lock = threading.Lock()


def _pool():
    url = database_url()
    with _pools_lock:
        if url not in _pools:
            _pools[url] = _Pool(url)
        return _pools[url]


def ensure_postgres_schema(connection):
    with connection:
        connection.execute('BEGIN IMMEDIATE')
        for statement in POSTGRES_SCHEMA:
            connection.raw.execute(statement)
        connection.raw.execute("INSERT INTO iceedge_meta VALUES ('schema_version', %s) ON CONFLICT (key) DO NOTHING",
                               (str(SCHEMA_VERSION),))


@contextmanager
def postgres_connection():
    pool = _pool()
    raw = pool.get()
    connection = PostgresConnection(raw)
    try:
        if not pool.ready:
            ensure_postgres_schema(connection)
            pool.ready = True
        with connection:
            yield connection
    except BaseException:
        if not raw.closed:
            try:
                raw.rollback()
            except Exception:
                raw.close()
        raise
    finally:
        pool.put(raw)


def export_to_sqlite(target):
    """Copy the Postgres account tables into a SQLite file (for read-only reports that expect SQLite)."""
    import auth
    previous = auth.DB_PATH
    with postgres_connection() as source:
        tables = {table: source.execute(f'SELECT * FROM {table}') for table in TABLES}
        rows = {table: (cursor._names, cursor.fetchall()) for table, cursor in tables.items()}
    try:
        auth.DB_PATH = target
        with auth._sqlite_db() as copy:
            for table, (names, values) in rows.items():
                names = [name for name in names if name != 'rowid']
                if values:
                    copy.executemany(f'INSERT OR REPLACE INTO {table} ({",".join(names)}) VALUES ({",".join("?" * len(names))})',
                                     [tuple(row[name] for name in names) for row in values])
    finally:
        auth.DB_PATH = previous
    return target
