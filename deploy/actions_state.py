"""Carry the NHL pipeline's files (models, ledgers, feature caches) between GitHub Actions runs.

Where: one PRIVATE Hugging Face dataset (HF_STATE_REPO, e.g. "<you>/iceedge-state"), file state/data.tar plus
state/manifest.json. Why there and not GitHub Releases: this repository is public, so release assets would be
public; the dataset is private, free, has no 2 GB file cap, and its Xet storage uploads only the parts of the tar
that changed. Old versions are squashed away after each save so the dataset stays ~0.5 GB.

The file list is deploy/slim.py's (what the running app needs; telemetry pruned to 7 days) plus the small
operations logs the Model page shows. Accounts and pick history are NOT here: they live in Postgres.

    python deploy/actions_state.py pack --out /tmp/state        # build state/ from data/ (also: first upload)
    python deploy/actions_state.py push --dir /tmp/state        # upload (needs HF_TOKEN, HF_STATE_REPO)
    python deploy/actions_state.py pull                         # download + verify + unpack into data/
"""
import argparse
import json
import os
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'deploy'))
import slim  # noqa: E402

EXTRA = ('operations/learning_history.jsonl', 'operations/catchup_history.jsonl', 'operations/catchup_state.json',
         'operations/missed_pregame.jsonl', 'operations/nhl-remaining-20261118/capture-and-results-audit.json',
         'winner_feed/game_winner_feed.csv', 'winner_feed/starting_goalies.jsonl', 'winner_feed/status.json')


def files(data_dir):
    data_dir = Path(data_dir)
    rules = json.loads(slim.RULES.read_text())
    seen = set()
    for path, relative in slim.selected(data_dir, rules):
        seen.add(relative)
        yield path, relative
    for relative in EXTRA:
        path = data_dir / relative
        if relative not in seen and path.is_file():
            yield path, relative


def pack(data_dir, out_dir, telemetry_days=7):
    """Write out_dir/data.tar (uncompressed, so Xet can de-duplicate unchanged chunks) + manifest.json."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    with tempfile.TemporaryDirectory(dir=out_dir) as temporary, tarfile.open(out_dir / 'data.tar', 'w') as archive:
        for path, relative in sorted(files(data_dir), key=lambda item: item[1]):
            source = path
            if path.suffix == '.sqlite3':
                source = Path(temporary) / 'copy.sqlite3'
                source.unlink(missing_ok=True)
                slim._sqlite_copy(path, source, telemetry_days if path.name == 'telemetry.sqlite3' else None)
            info = archive.gettarinfo(source, arcname=relative)
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.mode, info.mtime = 0o644, 0
            with open(source, 'rb') as handle:
                archive.addfile(info, handle)
            entries.append({'path': relative, 'size': info.size, 'sha256': slim.sha256_file(source)})
    manifest = {'format': 1, 'saved_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'tar_sha256': slim.sha256_file(out_dir / 'data.tar'), 'tar_bytes': (out_dir / 'data.tar').stat().st_size,
                'files': entries}
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=1))
    return manifest


def unpack(state_dir, data_dir):
    state_dir, data_dir = Path(state_dir), Path(data_dir)
    manifest = json.loads((state_dir / 'manifest.json').read_text())
    if slim.sha256_file(state_dir / 'data.tar') != manifest['tar_sha256']:
        raise ValueError('state/data.tar checksum mismatch; refusing to unpack.')
    expected = {entry['path']: entry for entry in manifest['files']}
    data_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(state_dir / 'data.tar') as archive:
        for member in archive:
            if not slim.safe_member(member) or (member.isfile() and member.name not in expected):
                raise ValueError(f'Unsafe or unexpected state member: {member.name!r}')
            archive.extract(member, data_dir, set_attrs=False, filter='data')
    for relative, entry in expected.items():
        if slim.sha256_file(data_dir / relative) != entry['sha256']:
            raise ValueError(f'{relative}: checksum mismatch after unpacking.')
    return manifest


def _api():
    from huggingface_hub import HfApi
    return HfApi(token=os.environ['HF_TOKEN'])


def push(state_dir, repo=None):
    from huggingface_hub import CommitOperationAdd
    api, repo, state_dir = _api(), repo or os.environ['HF_STATE_REPO'], Path(state_dir)
    api.create_repo(repo, repo_type='dataset', private=True, exist_ok=True)
    manifest = json.loads((state_dir / 'manifest.json').read_text())
    api.create_commit(repo_id=repo, repo_type='dataset', commit_message=f'state {manifest["saved_at"]}', operations=[
        CommitOperationAdd('state/data.tar', str(state_dir / 'data.tar')),
        CommitOperationAdd('state/manifest.json', str(state_dir / 'manifest.json'))])
    try:  # only the latest state matters; keep the private dataset small
        api.super_squash_history(repo_id=repo, repo_type='dataset')
    except Exception as error:
        print(f'history squash skipped: {error}', file=sys.stderr)
    return manifest


def pull(data_dir, repo=None):
    from huggingface_hub import hf_hub_download
    repo, token = repo or os.environ['HF_STATE_REPO'], os.environ['HF_TOKEN']
    with tempfile.TemporaryDirectory() as temporary:
        for name in ('manifest.json', 'data.tar'):
            path = hf_hub_download(repo, f'state/{name}', repo_type='dataset', token=token, local_dir=temporary)
            os.replace(path, Path(temporary) / name)
        return unpack(temporary, data_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('pack')
    make.add_argument('--data', type=Path, default=PROJECT / 'data')
    make.add_argument('--out', type=Path, required=True)
    send = commands.add_parser('push')
    send.add_argument('--dir', type=Path, required=True)
    get = commands.add_parser('pull')
    get.add_argument('--data', type=Path, default=PROJECT / 'data')
    local = commands.add_parser('unpack')
    local.add_argument('--dir', type=Path, required=True)
    local.add_argument('--data', type=Path, default=PROJECT / 'data')
    args = parser.parse_args()
    if args.command == 'pack':
        manifest = pack(args.data, args.out)
        print(f"{len(manifest['files'])} files, {manifest['tar_bytes'] / 1e6:.0f} MB")
    elif args.command == 'push':
        print('saved', push(args.dir)['saved_at'])
    elif args.command == 'pull':
        print('restored', pull(args.data)['saved_at'])
    else:
        print('restored', unpack(args.dir, args.data)['saved_at'])


if __name__ == '__main__':
    main()
