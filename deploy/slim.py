"""Slim data bundle for free hosting: build it on the Mac, fetch + verify it when the container starts.

The full data/ folder is ~22-35 GB (backups, research, old releases, a 4.5 GB telemetry log). The live site only
needs the files listed in deploy/slim_rules.json (measured by tracing every file the running app opens).

    # On the Mac: pack the slim set into parts (<= 1.9 GB each) + manifest.json with SHA-256 checksums
    .venv/bin/python deploy/slim.py build --out ~/iceedge-bundle
    # Upload everything in that folder to a PRIVATE Hugging Face dataset (see docs/DEPLOY.md).

    # In the container (deploy/start.sh does this): download, check every checksum, unpack into data/
    python deploy/slim.py fetch "$DATA_BUNDLE_URL" data "$DATA_BUNDLE_SHA256"

Account data (data/iceedge.sqlite3: users, password hashes, sessions) is never packed: hosted accounts live in
Postgres (deploy/migrate_accounts.py). The bundle is trusted only if manifest.json hashes to DATA_BUNDLE_SHA256,
and every part and every unpacked file must match the manifest, so a swapped or corrupted upload cannot load.
"""
import argparse
from datetime import datetime, timedelta, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from urllib.request import Request, urlopen

PROJECT = Path(__file__).resolve().parents[1]
RULES = Path(__file__).with_name('slim_rules.json')
PART_BYTES = 1_900_000_000  # GitHub release assets cap at 2 GB; HF has no such cap but parts resume better
MARKER = '.slim-manifest.sha256'
NEVER = ('iceedge.sqlite3', 'iceedge.sqlite3-*', '*.sqlite3-wal', '*.sqlite3-shm', '*.partial', '.env', '.env.*',
         '**/.DS_Store', '.DS_Store', 'operations/accounts-export.sqlite3')


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def matches(relative, patterns):
    return any(fnmatch.fnmatchcase(relative, pattern) for pattern in patterns)


def _json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def release_folders(data_dir):
    """Only the active (and previous, for fallback) release of each model, read from its pointer file."""
    data_dir = Path(data_dir)
    folders = set()
    active = _json(data_dir / 'active_model.json')
    for key in ('data_dir', 'previous_data_dir'):
        if isinstance(active.get(key), str) and active[key].startswith('data/'):
            folders.add(active[key][len('data/'):])
    rollback = _json(data_dir / 'winner_rollback.json')  # winner model saved before the adaptive_v1 switch
    if isinstance(rollback.get('data_dir'), str) and rollback['data_dir'].startswith('data/'):
        folders.add(rollback['data_dir'][len('data/'):])
    live = _json(data_dir / 'live' / 'active.json')
    for key in ('model', 'previous_model'):
        if isinstance(live.get(key), str):
            folders.add('live/' + Path(live[key]).parent.as_posix())
    fixed = _json(data_dir / 'goals' / 'fixed-pair.json')
    if isinstance(fixed.get('model'), str) and fixed['model'].startswith('data/'):
        folders.add(Path(fixed['model'][len('data/'):]).parent.as_posix())
    for pointer in data_dir.glob('goals/*/*/active.json'):
        content = _json(pointer)
        for key in ('release', 'previous_release'):
            if isinstance(content.get(key), str) and content[key].isalnum():
                folders.add((pointer.parent / 'releases' / content[key]).relative_to(data_dir).as_posix())
    return {folder for folder in folders if '..' not in Path(folder).parts and (data_dir / folder).is_dir()}


def selected(data_dir, rules):
    data_dir = Path(data_dir)
    folders = release_folders(data_dir)
    for path in sorted(data_dir.rglob('*')):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(data_dir).as_posix()
        pinned = any(relative.startswith(folder + '/') for folder in folders)
        wanted = pinned or (matches(relative, rules['include']) and not matches(relative, rules.get('exclude', [])))
        if wanted and not matches(relative, NEVER) and not matches(relative, rules.get('exclude_always', [])):
            yield path, relative


def _sqlite_copy(source, target, telemetry_days=None):
    """Consistent copy while the Mac service runs; prune old telemetry observations to keep the bundle small."""
    with sqlite3.connect(Path(source).resolve().as_uri() + '?mode=ro', uri=True) as reader, \
            sqlite3.connect(target) as writer:
        reader.backup(writer)
    if telemetry_days is not None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=telemetry_days)).isoformat()
        with sqlite3.connect(target) as writer:
            if writer.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone():
                writer.execute('DELETE FROM observations WHERE observed_at < ?', (cutoff,))
        with sqlite3.connect(target) as writer:
            writer.execute('VACUUM')


def build(data_dir, out_dir, rules=None, telemetry_days=7, part_bytes=PART_BYTES):
    rules = rules or json.loads(RULES.read_text())
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob('iceedge-data.tar.gz.part*'):
        old.unlink()
    files = []
    archive_path = out_dir / 'iceedge-data.tar.gz'
    with tempfile.TemporaryDirectory() as temporary, tarfile.open(archive_path, 'w:gz', compresslevel=6) as archive:
        for path, relative in selected(data_dir, rules):
            source = path
            if path.suffix == '.sqlite3':
                source = Path(temporary) / 'copy.sqlite3'
                source.unlink(missing_ok=True)
                _sqlite_copy(path, source, telemetry_days if path.name == 'telemetry.sqlite3' else None)
            files.append({'path': relative, 'size': source.stat().st_size, 'sha256': sha256_file(source)})
            info = archive.gettarinfo(source, arcname=relative)
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.mode = 0o644
            with open(source, 'rb') as handle:
                archive.addfile(info, handle)
    parts = []
    with open(archive_path, 'rb') as handle:
        for index in range(10_000):
            chunk = handle.read(part_bytes)
            if not chunk:
                break
            name = f'iceedge-data.tar.gz.part{index:03d}'
            (out_dir / name).write_bytes(chunk)
            parts.append({'name': name, 'size': len(chunk), 'sha256': hashlib.sha256(chunk).hexdigest()})
    archive_path.unlink()
    manifest = {'format': 1, 'created_at': datetime.now(timezone.utc).isoformat(), 'telemetry_days': telemetry_days,
                'total_file_bytes': sum(entry['size'] for entry in files), 'files': files, 'parts': parts}
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def _open(url, token=None):
    request = Request(url, headers={'User-Agent': 'iceedge-deploy'})
    if token and url.startswith('https://'):
        request.add_header('Authorization', f'Bearer {token}')
    return urlopen(request, timeout=120)


def _download(url, target, expected_sha256, expected_size, token=None):
    digest, size = hashlib.sha256(), 0
    with _open(url, token) as response, open(target, 'wb') as handle:
        for block in iter(lambda: response.read(1 << 20), b''):
            size += len(block)
            if size > expected_size:
                raise ValueError(f'{url}: larger than the manifest says; checksum cannot match.')
            digest.update(block)
            handle.write(block)
    if size != expected_size or digest.hexdigest() != expected_sha256:
        raise ValueError(f'{url}: checksum mismatch; refusing to unpack.')


def safe_member(member):
    name = member.name
    return ((member.isfile() or member.isdir()) and not name.startswith('/') and '..' not in Path(name).parts
            and '\\' not in name)


class _Joined:
    """Read several part files as one stream (for tarfile's streaming gzip mode)."""

    def __init__(self, paths):
        self.paths, self.handle = list(paths), None

    def read(self, size=-1):
        while self.paths or self.handle:
            if self.handle is None:
                self.handle = open(self.paths.pop(0), 'rb')
            block = self.handle.read(size)
            if block:
                return block
            self.handle.close()
            self.handle = None
        return b''

    def close(self):
        if self.handle:
            self.handle.close()
            self.handle = None
        self.paths = []


def fetch(base_url, target, manifest_sha256, token=None):
    """Download, verify and unpack the bundle into target. Returns 'cached' or 'fetched'."""
    target = Path(target)
    if len(manifest_sha256 or '') != 64:
        raise ValueError('DATA_BUNDLE_SHA256 must be the 64-character SHA-256 of manifest.json.')
    marker = target / MARKER
    if marker.is_file() and marker.read_text().strip() == manifest_sha256:
        return 'cached'
    base_url = base_url.rstrip('/')
    with tempfile.TemporaryDirectory(dir=target.parent if target.parent.exists() else None) as temporary:
        temporary = Path(temporary)
        with _open(f'{base_url}/manifest.json', token) as response:
            raw = response.read(50_000_001)
        if len(raw) > 50_000_000 or hashlib.sha256(raw).hexdigest() != manifest_sha256:
            raise ValueError('manifest.json checksum does not match DATA_BUNDLE_SHA256; refusing to load.')
        manifest = json.loads(raw)
        paths = []
        for part in manifest['parts']:
            if '/' in part['name'] or not part['name'].startswith('iceedge-data.tar.gz.part'):
                raise ValueError('Unexpected part name in manifest.')
            path = temporary / part['name']
            _download(f'{base_url}/{part["name"]}', path, part['sha256'], part['size'], token)
            paths.append(path)
            print(f'verified {part["name"]} ({part["size"] / 1e6:.0f} MB)', flush=True)
        staging = temporary / 'data'
        staging.mkdir()
        expected = {entry['path']: entry for entry in manifest['files']}
        stream = _Joined(paths)
        try:
            with tarfile.open(fileobj=stream, mode='r|gz') as archive:
                for member in archive:
                    if not safe_member(member) or (member.isfile() and member.name not in expected):
                        raise ValueError(f'Unsafe or unexpected archive member: {member.name!r}')
                    archive.extract(member, staging, set_attrs=False, filter='data')
        finally:
            stream.close()
        for path in paths:
            path.unlink()
        for relative, entry in expected.items():
            file = staging / relative
            if not file.is_file() or file.stat().st_size != entry['size'] or sha256_file(file) != entry['sha256']:
                raise ValueError(f'{relative}: checksum mismatch after unpacking.')
        target.mkdir(parents=True, exist_ok=True)
        for relative in expected:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / relative, destination)
    marker.write_text(manifest_sha256 + '\n')
    return 'fetched'


def verify_fixed_pair(project=PROJECT):
    """The permanent NHL fixed pair withholds forecasts unless its pinned code and model hashes still match."""
    sys.path.insert(0, str(project))
    from nhl_fixed_pair import fingerprints
    config_path = project / 'data' / 'goals' / 'fixed-pair.json'
    if not config_path.is_file():
        return {'status': 'missing', 'note': 'No fixed-pair configuration in the bundle.'}
    raw = config_path.read_bytes()
    config = json.loads(raw)
    checks = {
        'config_sha256': (config_path.with_suffix('.json.sha256').read_text().strip()
                          == hashlib.sha256(raw).hexdigest()),
        'code_sha256': config['code_sha256'] == fingerprints(),
        'model_sha256': sha256_file(project / config['model']) == config['model_sha256'],
    }
    return {'status': 'ok' if all(checks.values()) else 'failed', 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('build', help='pack the slim data set (run on the Mac)')
    make.add_argument('--data', type=Path, default=PROJECT / 'data')
    make.add_argument('--out', type=Path, required=True)
    make.add_argument('--telemetry-days', type=int, default=7)
    get = commands.add_parser('fetch', help='download + verify + unpack (run in the container)')
    get.add_argument('url')
    get.add_argument('target', type=Path)
    get.add_argument('sha256')
    commands.add_parser('list', help='show which files would be packed and their total size')
    commands.add_parser('verify-fixed-pair', help='check the pinned NHL fixed pair after unpacking')
    args = parser.parse_args()
    if args.command == 'build':
        manifest = build(args.data, args.out, telemetry_days=args.telemetry_days)
        packed = sum(part['size'] for part in manifest['parts'])
        print(f"{len(manifest['files'])} files, {manifest['total_file_bytes'] / 1e9:.2f} GB unpacked, "
              f"{packed / 1e9:.2f} GB in {len(manifest['parts'])} part(s)")
        print('DATA_BUNDLE_SHA256=' + sha256_file(args.out / 'manifest.json'))
    elif args.command == 'fetch':
        print(fetch(args.url, args.target, args.sha256, os.getenv('HF_TOKEN') or None))
    elif args.command == 'list':
        rules = json.loads(RULES.read_text())
        total = 0
        for path, relative in selected(PROJECT / 'data', rules):
            total += path.stat().st_size
        print(f'{total / 1e9:.2f} GB before telemetry pruning and compression')
    else:
        result = verify_fixed_pair()
        print(json.dumps(result))
        if result['status'] == 'failed':
            raise SystemExit(1)


if __name__ == '__main__':
    main()
