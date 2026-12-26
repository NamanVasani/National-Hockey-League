"""Precomputed web responses in Postgres (Supabase) for the slim hosted web server.

GitHub Actions runs the full app (models, pandas, NHL feeds), asks it for every page and JSON answer the site
shows, and stores the exact response bytes here. The hosted web server (deploy/render_web.py) only reads them,
so it never loads models and the pages show exactly what the full app produced.

Keys look like 'GET /api/schedule?date=2026-12-16', 'GOALS 2026-12-16' or 'PREDICT 2026-12-16 TOR MTL'.
Only the standard library and db_backend are imported here.
"""
from datetime import datetime, timezone
import hashlib

import db_backend

SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS web_snapshots (
        key TEXT PRIMARY KEY, status INTEGER NOT NULL, content_type TEXT NOT NULL, body BYTEA NOT NULL,
        sha256 TEXT NOT NULL, captured_at TEXT NOT NULL)''',
    'CREATE TABLE IF NOT EXISTS web_snapshot_runs (id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, '
    'mode TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL, written INTEGER NOT NULL, '
    'unchanged INTEGER NOT NULL, deleted INTEGER NOT NULL, seconds DOUBLE PRECISION NOT NULL, ok INTEGER NOT NULL, '
    'note TEXT)',
    # Keep these out of Supabase's public Data API (the app connects as owner, unaffected).
    'ALTER TABLE web_snapshots ENABLE ROW LEVEL SECURITY',
    'ALTER TABLE web_snapshot_runs ENABLE ROW LEVEL SECURITY',
)


def key_for(path, query=''):
    return f'GET {path}' + (f'?{query}' if query else '')


def _ensure(raw):
    for statement in SCHEMA:
        raw.execute(statement)


def store(rows, prune_prefixes=(), keep=None):
    """Upsert (key, status, content_type, body) rows; only changed bodies are written.

    prune_prefixes: key prefixes owned by this run; keys under them that are not in `keep` are deleted
    (old days that left the window). Returns counts.
    """
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    written = unchanged = deleted = 0
    with db_backend.postgres_connection() as connection:
        raw = connection.raw
        _ensure(raw)
        existing = dict(raw.execute('SELECT key, sha256 FROM web_snapshots').fetchall())
        for key, status, content_type, body in rows:
            digest = hashlib.sha256(bytes([status % 256]) + content_type.encode() + b'\0' + body).hexdigest()
            if existing.get(key) == digest:
                unchanged += 1
                continue
            raw.execute(
                'INSERT INTO web_snapshots (key, status, content_type, body, sha256, captured_at) '
                'VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (key) DO UPDATE SET status = EXCLUDED.status, '
                'content_type = EXCLUDED.content_type, body = EXCLUDED.body, sha256 = EXCLUDED.sha256, '
                'captured_at = EXCLUDED.captured_at', (key, status, content_type, body, digest, now))
            written += 1
        if keep is not None:
            for key in existing:
                if key not in keep and any(key.startswith(prefix) for prefix in prune_prefixes):
                    raw.execute('DELETE FROM web_snapshots WHERE key = %s', (key,))
                    deleted += 1
        # Every run refreshes this marker so the web server can show how old the data is.
        raw.execute(
            'INSERT INTO web_snapshots (key, status, content_type, body, sha256, captured_at) '
            "VALUES ('META published_at', 200, 'text/plain', %s, '', %s) ON CONFLICT (key) DO UPDATE SET "
            'body = EXCLUDED.body, captured_at = EXCLUDED.captured_at', (now.encode(), now))
    return {'written': written, 'unchanged': unchanged, 'deleted': deleted, 'published_at': now}


def record_run(mode, started_at, counts, seconds, ok, note=''):
    with db_backend.postgres_connection() as connection:
        _ensure(connection.raw)
        connection.raw.execute(
            'INSERT INTO web_snapshot_runs (mode, started_at, finished_at, written, unchanged, deleted, seconds, ok, '
            'note) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)',
            (mode, started_at, datetime.now(timezone.utc).isoformat(timespec='seconds'), counts.get('written', 0),
             counts.get('unchanged', 0), counts.get('deleted', 0), seconds, int(ok), note[:500]))
        connection.raw.execute('DELETE FROM web_snapshot_runs WHERE id NOT IN '
                               '(SELECT id FROM web_snapshot_runs ORDER BY id DESC LIMIT 500)')


def last_full_run():
    """Finish time (ISO, UTC) of the newest run that refreshed every page and saved its state, or None."""
    with db_backend.postgres_connection() as connection:
        _ensure(connection.raw)
        row = connection.raw.execute(
            "SELECT finished_at FROM web_snapshot_runs WHERE mode = 'daily' AND COALESCE(note, '') NOT LIKE '%publish%' "
            "AND COALESCE(note, '') NOT LIKE '%state_push%' ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else None


def fetch(key):
    """Return (status, content_type, body bytes, captured_at) or None."""
    with db_backend.postgres_connection() as connection:
        _ensure(connection.raw)
        row = connection.raw.execute('SELECT status, content_type, body, captured_at FROM web_snapshots WHERE key = %s',
                                     (key,)).fetchone()
    return None if row is None else (row[0], row[1], bytes(row[2]), row[3])


def size_report():
    """Bytes used by every IceEdge table (for the 500 MB Supabase free limit)."""
    with db_backend.postgres_connection() as connection:
        _ensure(connection.raw)
        rows = connection.raw.execute(
            "SELECT relname, pg_total_relation_size(c.oid) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 2 DESC").fetchall()
        total = connection.raw.execute('SELECT pg_database_size(current_database())').fetchone()[0]
    return {'tables': {name: size for name, size in rows}, 'database_bytes': total}
