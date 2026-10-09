"""Private backups, non-destructive recovery verification and health probes."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, build_opener

PROJECT = Path(__file__).resolve().parent


def safe_path(root, relative):
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Backup paths must be project-relative.')
    result = (root / path).resolve()
    if root.resolve() not in result.parents:
        raise ValueError('Backup path escapes its directory.')
    return result


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def backup(project=PROJECT, db_path=None):
    project = project.resolve()
    db_path = Path(db_path or project / 'data' / 'iceedge.sqlite3').resolve()
    if project not in db_path.parents or not db_path.is_file():
        raise ValueError('Account database must exist inside the project.')
    files = set()
    manifests = {}
    active = project / 'data' / 'active_model.json'
    if active.is_file():
        manifests['data/active_model.json'] = active.read_bytes()
        reference = json.loads(manifests['data/active_model.json'])
        for key in ('data_dir', 'previous_data_dir'):
            directory = safe_path(project, reference[key])
            files.update(path.relative_to(project).as_posix() for path in directory.glob('*.csv'))
            if (directory / 'metadata.json').is_file():
                files.add((directory / 'metadata.json').relative_to(project).as_posix())
        for key in ('model', 'previous_model'):
            files.add(reference[key])
            files.add(reference[key] + '.sha256')
    else:
        files.update(path.relative_to(project).as_posix() for path in (project / 'data' / 'processed').glob('*.csv'))
        files.update(['nhl_model_final.joblib', 'nhl_model_final.joblib.sha256'])
    live = project / 'data' / 'live' / 'active.json'
    if live.is_file():
        manifests['data/live/active.json'] = live.read_bytes()
        reference = json.loads(manifests['data/live/active.json'])
        files.add('data/live/snapshots.csv')
        for key in ('model', 'previous_model'):
            if reference.get(key):
                relative = (Path('data/live') / reference[key]).as_posix()
                files.update([relative, relative + '.sha256', str(Path(relative).parent / 'evaluation.json')])
    parent = project / 'data' / 'backups'
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent.chmod(0o700)
    with tempfile.TemporaryDirectory(prefix='.pending-', dir=parent) as temporary:
        staging = Path(temporary)
        destination = safe_path(staging, db_path.relative_to(project))
        destination.parent.mkdir(parents=True, mode=0o700)
        source = sqlite3.connect('file:' + str(db_path) + '?mode=ro', uri=True)
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Database backup failed integrity validation.')
        finally:
            source.close()
            target.close()
        destination.chmod(0o600)
        files.add(db_path.relative_to(project).as_posix())
        for relative in sorted(files - {db_path.relative_to(project).as_posix()}):
            source_path = safe_path(project, relative)
            destination = safe_path(staging, relative)
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(source_path, destination)
            destination.chmod(0o600)
        for relative, contents in manifests.items():
            if safe_path(project, relative).read_bytes() != contents:
                raise RuntimeError('Active release changed during backup; retry safely.')
            destination = safe_path(staging, relative)
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination.write_bytes(contents)
            destination.chmod(0o600)
            files.add(relative)
        record = {'created_at': datetime.now(timezone.utc).isoformat(),
                  'database': db_path.relative_to(project).as_posix(),
                  'files': {relative: digest(safe_path(staging, relative)) for relative in sorted(files)}}
        (staging / 'backup.json').write_text(json.dumps(record, indent=2))
        (staging / 'backup.json').chmod(0o600)
        verify_backup(staging)
        final = parent / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
        staging.rename(final)
    return final


def verify_backup(directory):
    directory = directory.resolve()
    record = json.loads((directory / 'backup.json').read_text())
    for relative, expected in record['files'].items():
        if digest(safe_path(directory, relative)) != expected:
            raise RuntimeError('Backup checksum verification failed.')
    def covered(relative):
        if relative not in record['files']:
            raise RuntimeError('Backup release references an unchecked or missing file.')
        return safe_path(directory, relative)

    def model(relative):
        artifact, checksum = covered(relative), covered(relative + '.sha256')
        if checksum.read_text().strip() != digest(artifact):
            raise RuntimeError('Backup model does not match its integrity checksum.')

    def data(relative):
        for filename in ('game.csv', 'game_teams_stats.csv', 'game_goalie_stats.csv', 'team_info.csv'):
            covered((Path(relative) / filename).as_posix())

    if 'data/active_model.json' in record['files']:
        reference = json.loads(covered('data/active_model.json').read_text())
        for key in ('model', 'previous_model'):
            model(reference[key])
        for key in ('data_dir', 'previous_data_dir'):
            data(reference[key])
    else:
        model('nhl_model_final.joblib')
        data('data/processed')
    if 'data/live/active.json' in record['files']:
        reference = json.loads(covered('data/live/active.json').read_text())
        covered('data/live/snapshots.csv')
        for key in ('model', 'previous_model'):
            if reference.get(key):
                relative = (Path('data/live') / reference[key]).as_posix()
                model(relative)
                covered((Path(relative).parent / 'evaluation.json').as_posix())
    database = safe_path(directory, record['database'])
    if record['database'] not in record['files']:
        raise RuntimeError('Backup database is not covered by checksums.')
    connection = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True)
    try:
        if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Backup database integrity check failed.')
    finally:
        connection.close()
    return record


def recover_to_empty(directory, destination):
    record = verify_backup(directory)
    if destination.exists():
        raise ValueError('Recovery destination must not exist; production data is never overwritten.')
    destination.mkdir(parents=True, mode=0o700)
    for relative in record['files']:
        target = safe_path(destination, relative)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(safe_path(directory, relative), target)
        target.chmod(0o600)
    shutil.copyfile(directory / 'backup.json', destination / 'backup.json')
    (destination / 'backup.json').chmod(0o600)
    verify_backup(destination)


def recovery_check(directory):
    with tempfile.TemporaryDirectory(prefix='iceedge-recovery-') as temporary:
        recover_to_empty(directory, Path(temporary) / 'recovered')
    return {'status': 'ok', 'recovery_verified': True}


class ProbeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('Health checks must not redirect to another address.')


def probe(origin='http://127.0.0.1:8000'):
    origin = origin.rstrip('/')
    parsed = urlparse(origin)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query
            or parsed.fragment or not (parsed.scheme == 'https' or origin == 'http://127.0.0.1:8000')):
        raise ValueError('Use an HTTPS origin or the default localhost origin.')
    public = parsed.scheme == 'https'
    opener = build_opener(ProbeRedirect())
    for route in ('health', 'ready'):
        with opener.open(origin + '/' + route, timeout=10) as response:
            raw = response.read(65_537)
            if len(raw) > 65_536 or response.status != 200 or json.loads(raw).get('status') != 'ok':
                raise RuntimeError('Service health check failed.')
    if public:
        for route in ('login', 'verify-email'):
            with opener.open(origin + '/' + route, timeout=10) as response:
                if (response.status != 200 or not response.headers.get('Content-Security-Policy')
                        or response.headers.get('X-Content-Type-Options') != 'nosniff'
                        or response.headers.get('Cache-Control') != 'no-store'
                        or 'max-age=' not in response.headers.get('Strict-Transport-Security', '')):
                    raise RuntimeError('Public website security headers are missing.')
        try:
            with opener.open(origin + '/api/account', timeout=10):
                raise RuntimeError('Account endpoint was accessible without a session.')
        except HTTPError as error:
            if error.code != 401:
                raise RuntimeError('Unexpected anonymous account response.') from error
            if error.fp is not None:
                error.close()
    return {'status': 'ok', 'scope': 'public_https' if public else 'local_health',
            'checked_at': datetime.now(timezone.utc).isoformat()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['backup', 'verify', 'probe'])
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument('--origin', default='http://127.0.0.1:8000', help='HTTPS origin for a public probe; defaults to localhost')
    args = parser.parse_args()
    if args.action == 'backup':
        from app import configure_environment
        import auth
        configure_environment()
        directory = backup(db_path=auth.DB_PATH)
        print(json.dumps({'backup': str(directory), **recovery_check(directory)}))
    elif args.action == 'verify':
        if not args.backup_dir:
            parser.error('--backup-dir is required')
        print(json.dumps(recovery_check(args.backup_dir)))
    else:
        print(json.dumps(probe(args.origin)))
