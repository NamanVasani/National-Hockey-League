"""Copy accounts, sessions and NHL prediction history from the local SQLite file into Postgres (Supabase).

Usage (on the Mac, once, before switching the hosted site on):
    DATABASE_URL='postgresql://...' .venv/bin/python deploy/migrate_accounts.py            # copy
    DATABASE_URL='postgresql://...' .venv/bin/python deploy/migrate_accounts.py --dry-run  # only count

Safe to re-run: rows already in Postgres are kept (ON CONFLICT DO NOTHING), nothing is deleted on either side,
and the SQLite file is opened read-only. Prints per-table counts and fails if Postgres ends up with fewer rows.
"""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db_backend  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]


def sqlite_rows(path, table):
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as source:
        source.row_factory = sqlite3.Row
        if not source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            return [], []
        order = ' ORDER BY rowid' if table == 'pregame_inputs' else ''
        rows = source.execute(f'SELECT * FROM {table}{order}').fetchall()
        names = [row[1] for row in source.execute(f'PRAGMA table_info({table})')]
    return names, rows


def migrate(path, dry_run=False):
    if not db_backend.using_postgres():
        raise SystemExit('Set DATABASE_URL to the Postgres connection string first (see docs/DEPLOY.md).')
    if not Path(path).is_file():
        raise SystemExit(f'No SQLite account database at {path}.')
    report = {}
    with db_backend.postgres_connection() as target:
        for table in db_backend.TABLES:
            names, rows = sqlite_rows(path, table)
            before = target.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            inserted = 0
            if rows and not dry_run:
                sql = (f'INSERT OR IGNORE INTO {table} ({",".join(names)}) '
                       f'VALUES ({",".join("?" * len(names))})')
                inserted = target.executemany(sql, rows).rowcount
            after = target.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            report[table] = {'sqlite': len(rows), 'postgres_before': before, 'inserted': inserted,
                             'postgres_after': after}
            if not dry_run and after < len(rows):
                raise SystemExit(f'{table}: Postgres has {after} rows but SQLite has {len(rows)}; rolled back.')
        if dry_run:
            target.rollback()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sqlite', type=Path, default=PROJECT / 'data' / 'iceedge.sqlite3')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    print(json.dumps(migrate(args.sqlite, args.dry_run), indent=2))


if __name__ == '__main__':
    main()
