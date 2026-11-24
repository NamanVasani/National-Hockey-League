"""Package code + the data the live service needs into one archive for the Oracle Cloud server.

Usage:  .venv/bin/python deploy/make_bundle.py            -> data/bundles/iceedge-bundle-<stamp>.tar.gz
Copies the SQLite databases with SQLite's backup API (consistent while the Mac service runs).
Leaves out local-only bulk: backups, archived backups, research, evaluations, operations logs, the virtualenv,
git metadata and caches. The private .env is included (the archive is private: keep it off public storage).
"""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tarfile
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {'.git', '.venv', '__pycache__', 'node_modules', '.pytest_cache', '.claude'}
SKIP_DATA = {'backups', 'archive_backups', 'research', 'evaluations', 'operations', 'bundles'}


def wanted(path):
    relative = path.relative_to(PROJECT)
    if any(part in SKIP_DIRS for part in relative.parts):
        return False
    if relative.parts[0] == 'data' and len(relative.parts) > 1 and relative.parts[1] in SKIP_DATA:
        return False
    return not path.name.endswith(('-wal', '-shm', '.partial'))


def main():
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out = PROJECT / 'data' / 'bundles' / f'iceedge-bundle-{stamp}.tar.gz'
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory() as temporary, tarfile.open(out, 'w:gz') as archive:
        for path in sorted(PROJECT.rglob('*')):
            if not path.is_file() or not wanted(path):
                continue
            name = str(path.relative_to(PROJECT))
            if path.suffix == '.sqlite3':
                copy = Path(temporary) / path.name
                with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as source, sqlite3.connect(copy) as target:
                    source.backup(target)
                archive.add(copy, arcname=name)
                copy.unlink()
            else:
                archive.add(path, arcname=name)
    out.chmod(0o600)
    print(f'{out} ({out.stat().st_size / 1e9:.2f} GB)')


if __name__ == '__main__':
    main()
