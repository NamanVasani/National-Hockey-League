"""Keep the pick ledgers across restarts on a host with a throw-away disk (Hugging Face Spaces free tier).

The free Space disk is wiped on every restart/rebuild. Accounts and NHL pick history already live in Postgres;
the other sports' frozen picks live in two SQLite files. This module copies them to a PRIVATE Hugging Face
dataset (HF_STATE_REPO) every STATE_SYNC_HOURS (default 6) and once more on shutdown, and restores them at boot.

Each upload is checked: a sha256 per file in state/meta.json, and a restored file must pass SQLite's
integrity check, otherwise the bundle copy is kept and the problem is logged. Nothing here runs unless
HF_STATE_REPO and HF_TOKEN are set, so localhost is unaffected.
"""
import gzip
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone

STATE_FILES = ('goals/predictions.sqlite3', 'sports/predictions.sqlite3')
LOG = logging.getLogger('state_sync')


def configured():
    return bool(os.getenv('HF_STATE_REPO') and os.getenv('HF_TOKEN'))


def _api():
    from huggingface_hub import HfApi
    return HfApi(token=os.environ['HF_TOKEN'])


def _healthy(path):
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        return db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'


def snapshot(data_dir, api=None, repo=None):
    """Upload consistent gzip copies of the ledgers in one commit. Returns the uploaded meta."""
    from huggingface_hub import CommitOperationAdd
    api, repo = api or _api(), repo or os.environ['HF_STATE_REPO']
    data_dir = Path(data_dir)
    meta = {'saved_at': datetime.now(timezone.utc).isoformat(), 'files': {}}
    operations = []
    with tempfile.TemporaryDirectory() as temporary:
        for name in STATE_FILES:
            source = data_dir / name
            if not source.is_file():
                continue
            copy = Path(temporary) / (name.replace('/', '__'))
            with sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True) as reader, \
                    sqlite3.connect(copy) as writer:
                reader.backup(writer)
            packed = copy.with_suffix('.sqlite3.gz')
            with open(copy, 'rb') as raw, gzip.open(packed, 'wb', compresslevel=6) as out:
                shutil.copyfileobj(raw, out)
            digest = hashlib.sha256(packed.read_bytes()).hexdigest()
            meta['files'][name] = {'sha256': digest, 'bytes': packed.stat().st_size}
            operations.append(CommitOperationAdd(f'state/{name}.gz', str(packed)))
        if not operations:
            return meta
        meta_path = Path(temporary) / 'meta.json'
        meta_path.write_text(json.dumps(meta, indent=1))
        operations.append(CommitOperationAdd('state/meta.json', str(meta_path)))
        api.create_commit(repo_id=repo, repo_type='dataset', operations=operations,
                          commit_message=f'state snapshot {meta["saved_at"]}')
    try:  # keep the dataset small: only the latest snapshot matters
        api.super_squash_history(repo_id=repo, repo_type='dataset')
    except Exception as error:  # squashing is housekeeping; never fail a good snapshot over it
        LOG.warning('state history squash skipped: %s', error)
    return meta


def restore(data_dir, api=None, repo=None):
    """Replace bundle copies with the latest verified snapshot. Returns {file: 'restored'|reason}."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import EntryNotFoundError
    repo, token = repo or os.environ['HF_STATE_REPO'], os.getenv('HF_TOKEN')
    data_dir = Path(data_dir)
    result = {}
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_dir) as temporary:  # same disk, so os.replace is atomic
        try:
            meta = json.loads(Path(hf_hub_download(repo, 'state/meta.json', repo_type='dataset', token=token,
                                                   local_dir=temporary)).read_text())
        except EntryNotFoundError:
            return {'state': 'no snapshot yet; using the bundle copies'}
        for name, entry in meta.get('files', {}).items():
            if name not in STATE_FILES:
                continue
            packed = Path(hf_hub_download(repo, f'state/{name}.gz', repo_type='dataset', token=token,
                                          local_dir=temporary))
            if hashlib.sha256(packed.read_bytes()).hexdigest() != entry['sha256']:
                result[name] = 'checksum mismatch; kept bundle copy'
                continue
            unpacked = Path(temporary) / (name.replace('/', '__'))
            with gzip.open(packed, 'rb') as raw, open(unpacked, 'wb') as out:
                shutil.copyfileobj(raw, out)
            if not _healthy(unpacked):
                result[name] = 'integrity check failed; kept bundle copy'
                continue
            target = data_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            for suffix in ('-wal', '-shm'):
                Path(str(target) + suffix).unlink(missing_ok=True)
            os.replace(unpacked, target)
            result[name] = 'restored'
    return result
