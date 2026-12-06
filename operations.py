"""Private backups, non-destructive recovery verification and health probes."""

import argparse
from datetime import datetime, timezone
import errno
import hashlib
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from urllib.error import HTTPError, URLError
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


def backup_bytes(*parents):
    """Count shared immutable backup files once, as the filesystem does."""
    seen, total = set(), 0
    for path in (path for parent in parents for path in parent.rglob('*')):
        if path.is_file():
            stat = path.stat()
            key = stat.st_dev, stat.st_ino
            if key not in seen:
                seen.add(key)
                total += stat.st_size
    return total


def score_references(database):
    """Read release references from the same ledger snapshot that will be restored."""
    references = set()
    with sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('score_picks', 'score_live', 'score_pick_revisions', 'score_horizons'):
            if table not in tables:
                continue
            for sport, competition, payload in connection.execute(f'SELECT sport,competition,payload FROM {table}'):
                if any(not isinstance(value, str) or not re.fullmatch(r'[a-z0-9_-]+(?:\.[a-z0-9_-]+)*', value)
                       for value in (sport, competition)):
                    raise ValueError('Invalid score competition in backup ledger.')
                prediction = json.loads(payload)
                for field in ('model_version', 'pregame_model_version', 'live_model_version'):
                    version = prediction.get(field)
                    if version is None:
                        continue
                    if not isinstance(version, str) or not re.fullmatch(r'[a-f0-9]{32}', version):
                        raise ValueError('Invalid score release in backup ledger.')
                    references.add(f'data/goals/{sport}/{competition}/releases/{version}')
    return references


def backup(project=PROJECT, db_path=None, storage_budget=None):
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
    sports = project / 'data' / 'sports'
    for manifest in sports.glob('*/*/active.json'):
        relative = manifest.relative_to(project).as_posix()
        manifests[relative] = manifest.read_bytes()
        release = json.loads(manifests[relative])['release']
        if not isinstance(release, str) or len(release) != 32 or any(c not in '0123456789abcdef' for c in release):
            raise ValueError('Invalid sports release in backup.')
        directory = manifest.parent / 'releases' / release
        files.update((directory / name).relative_to(project).as_posix() for name in ('model.json', 'model.joblib'))
    files.update(path.relative_to(project).as_posix() for path in sports.glob('*/*/*.json') if path.name != 'active.json')
    databases = [db_path]
    if (sports / 'predictions.sqlite3').is_file():
        databases.append(sports / 'predictions.sqlite3')
    goals = project / 'data' / 'goals'
    if (goals/'telemetry.sqlite3').is_file():
        databases.append(goals/'telemetry.sqlite3')
    files.update(path.relative_to(project).as_posix() for path in (goals/'exact').rglob('*.json') if path.is_file())
    files.update(path.relative_to(project).as_posix() for pattern in
                 ('shot-model.joblib','shot-model-report.json','forward/*/shot-model.joblib','forward/*/report.json')
                 for path in (goals/'shot_quality').glob(pattern))
    exact_manifest=goals/'exact/active.json'
    if exact_manifest.is_file():
        exact=json.loads(exact_manifest.read_text())
        folder=f'data/goals/nhl/nhl/releases/{exact["release"]}'
        files.update(f'{folder}/{name}' for name in ('report.json','model.joblib','history.json.gz','test-predictions.json.gz'))
    files.update(path.relative_to(project).as_posix() for pattern in
                 ('probability-trial.json', 'probability-trial.json.sha256',
                  'five-hour-trial.json', 'five-hour-trial.json.sha256',
                  'fixed-pair.json', 'fixed-pair.json.sha256') for path in goals.glob(pattern))
    files.update(path.relative_to(project).as_posix() for path in (goals/'fixed-pair').rglob('*') if path.is_file())
    files.update(path.relative_to(project).as_posix() for path in (goals/'starters').rglob('*')
                 if path.is_file() and path.suffix in ('.json', '.sha256', '.joblib'))
    for manifest in goals.glob('*/*/active.json'):
        relative = manifest.relative_to(project).as_posix()
        manifests[relative] = manifest.read_bytes()
        release = json.loads(manifests[relative])['release']
        if not isinstance(release, str) or len(release) != 32 or any(c not in '0123456789abcdef' for c in release):
            raise ValueError('Invalid score release in backup.')
        directory = manifest.parent / 'releases' / release
        files.update((directory / name).relative_to(project).as_posix() for name in
                     ('report.json', 'model.joblib', 'history.json.gz', 'test-predictions.json.gz'))
    if (goals / 'predictions.sqlite3').is_file():
        databases.append(goals / 'predictions.sqlite3')
    parent = project / 'data' / 'backups'
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent.chmod(0o700)
    used = backup_bytes(parent)
    reusable = {}
    for manifest in sorted(parent.glob('*/backup.json'), reverse=True):
        if not re.fullmatch(r'\d{8}T\d{12}', manifest.parent.name):
            continue
        for relative, checksum in json.loads(manifest.read_text())['files'].items():
            reusable.setdefault(checksum, safe_path(manifest.parent, relative))
    if storage_budget is not None and used >= storage_budget:
        raise RuntimeError('Backup storage budget reached; preserve existing copies and move verified copies off-device.')
    with tempfile.TemporaryDirectory(prefix='iceedge-backup-') as temporary:
        staging = Path(temporary)
        for database in databases:
            destination = safe_path(staging, database.relative_to(project))
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            source = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True)
            target = sqlite3.connect(destination)
            try:
                source.backup(target)
                target.execute('PRAGMA journal_mode = DELETE')
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('Database backup failed integrity validation.')
            finally:
                source.close()
                target.close()
            destination.chmod(0o600)
            files.add(database.relative_to(project).as_posix())
        goal_ledger = staging / 'data/goals/predictions.sqlite3'
        if goal_ledger.is_file():
            for folder in score_references(goal_ledger):
                files.update(f'{folder}/{name}' for name in
                             ('report.json', 'model.joblib', 'history.json.gz', 'test-predictions.json.gz'))
        for relative in list(files):
            if relative.startswith('data/goals/') and relative.endswith('/report.json'):
                report = json.loads(safe_path(project, relative).read_text())
                if report.get('live_snapshot_sha256'):
                    files.add(str(Path(relative).parent / 'live-snapshots.csv.gz'))
                if report.get('walk_forward_inputs_sha256'):
                    files.add(str(Path(relative).parent / 'walk-forward-inputs.npz'))
        for relative in sorted(files - {database.relative_to(project).as_posix() for database in databases}):
            source_path = safe_path(project, relative)
            destination = safe_path(staging, relative)
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            checksum = digest(source_path)
            previous = reusable.get(checksum)
            # Published backup files are immutable; unchanged files can share storage.
            if previous is not None and previous.is_file() and digest(previous) == checksum:
                try:
                    os.link(previous, destination)
                except OSError as error:
                    if error.errno != errno.EXDEV:
                        raise
                    shutil.copyfile(source_path, destination)
            else:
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
        compressed = []
        telemetry = 'data/goals/telemetry.sqlite3'
        if telemetry in files:
            source = safe_path(staging, telemetry)
            with source.open('rb') as incoming, gzip.open(str(source)+'.gz', 'wb', compresslevel=6) as output:
                shutil.copyfileobj(incoming, output)
            Path(str(source)+'.gz').chmod(0o600)
            source.unlink()
            files.remove(telemetry)
            files.add(telemetry+'.gz')
            compressed.append(telemetry)
        record = {'created_at': datetime.now(timezone.utc).isoformat(),
                  'database': db_path.relative_to(project).as_posix(),
                  'databases': [database.relative_to(project).as_posix() for database in databases],
                  'compressed_databases': compressed,
                  'files': {relative: digest(safe_path(staging, relative)) for relative in sorted(files)}}
        (staging / 'backup.json').write_text(json.dumps(record, indent=2))
        (staging / 'backup.json').chmod(0o600)
        verify_backup(staging)
        if storage_budget is not None and backup_bytes(parent, staging) > storage_budget:
            raise RuntimeError(f'Backup needs {backup_bytes(parent, staging)} bytes, above storage budget; existing copies were preserved.')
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

    def score_release(folder):
        metadata = json.loads(covered(f'{folder}/report.json').read_text())
        for name, field in (('model.joblib', 'artifact_sha256'), ('history.json.gz', 'history_sha256')):
            if digest(covered(f'{folder}/{name}')) != metadata[field]:
                raise RuntimeError('Score backup artifact checksum mismatch.')
        covered(f'{folder}/test-predictions.json.gz')
        if metadata.get('walk_forward_inputs_sha256'):
            if digest(covered(f'{folder}/walk-forward-inputs.npz'))!=metadata['walk_forward_inputs_sha256']:
                raise RuntimeError('Exact-score training input checksum mismatch.')
        if metadata.get('live_snapshot_sha256'):
            raw = gzip.decompress(covered(f'{folder}/live-snapshots.csv.gz').read_bytes())
            if hashlib.sha256(raw).hexdigest() != metadata['live_snapshot_sha256']:
                raise RuntimeError('Score backup live-state checksum mismatch.')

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
    for relative in record['files']:
        if relative.startswith('data/goals/') and relative.endswith('/active.json'):
            reference = json.loads(covered(relative).read_text())
            release = reference['release']
            if not isinstance(release, str) or len(release) != 32 or any(c not in '0123456789abcdef' for c in release):
                raise RuntimeError('Invalid score backup release.')
            folder = Path(relative).parent / 'releases' / release
            report = covered((folder / 'report.json').as_posix())
            if digest(report) != reference['report_sha256']:
                raise RuntimeError('Score backup report checksum mismatch.')
            score_release(folder.as_posix())
        if relative.startswith('data/sports/') and relative.endswith('/active.json'):
            reference = json.loads(covered(relative).read_text())
            release = reference['release']
            if not isinstance(release, str) or len(release) != 32 or any(c not in '0123456789abcdef' for c in release):
                raise RuntimeError('Invalid sports backup release.')
            folder = Path(relative).parent / 'releases' / release
            metadata = json.loads(covered((folder / 'model.json').as_posix()).read_text())
            version = metadata.pop('version')
            if version != hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest():
                raise RuntimeError('Sports backup metadata checksum mismatch.')
            if metadata['artifact_sha256'] != digest(covered((folder / 'model.joblib').as_posix())):
                raise RuntimeError('Sports backup model checksum mismatch.')
    if 'data/goals/predictions.sqlite3' in record['files']:
        for folder in score_references(covered('data/goals/predictions.sqlite3')):
            score_release(folder)
    for relative in record.get('databases', [record['database']]):
        with tempfile.TemporaryDirectory(prefix='iceedge-db-verify-') as temporary:
            if relative in record.get('compressed_databases', []):
                database = Path(temporary)/'snapshot.sqlite3'
                with gzip.open(covered(relative+'.gz'), 'rb') as incoming, database.open('wb') as output:
                    shutil.copyfileobj(incoming, output)
            else:
                database = covered(relative)
            with sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True) as connection:
                if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('Backup database integrity check failed.')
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
    for relative in record.pop('compressed_databases', []):
        compressed = safe_path(destination, relative+'.gz')
        target = safe_path(destination, relative)
        with gzip.open(compressed, 'rb') as incoming, target.open('wb') as output:
            shutil.copyfileobj(incoming, output)
        target.chmod(0o600)
        record['files'][relative] = digest(target)
        del record['files'][relative+'.gz']
        compressed.unlink()
    (destination/'backup.json').write_text(json.dumps(record, indent=2))
    (destination / 'backup.json').chmod(0o600)
    verify_backup(destination)


def recovery_check(directory):
    with tempfile.TemporaryDirectory(prefix='iceedge-recovery-') as temporary:
        recover_to_empty(directory, Path(temporary) / 'recovered')
    return {'status': 'ok', 'recovery_verified': True}


class ProbeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('Health checks must not redirect to another address.')


def backup_status(project=PROJECT, now=None):
    manifests = sorted((path for path in (project / 'data/backups').glob('*/backup.json')
                        if re.fullmatch(r'\d{8}T\d{12}', path.parent.name)), reverse=True)
    if not manifests:
        return {'status': 'missing'}
    try:
        created = datetime.fromisoformat(json.loads(manifests[0].read_text())['created_at'])
        if created.tzinfo is None:
            raise ValueError('Missing backup timezone')
        age = ((now or datetime.now(timezone.utc)) - created).total_seconds() / 3600
        if age < 0:
            raise ValueError('Backup is in the future')
        return {'status': 'ok' if age <= 48 else 'overdue', 'age_hours': round(age, 2)}
    except (OSError, ValueError, KeyError, TypeError):
        return {'status': 'invalid'}


def readiness_failure(route, error):
    issues = []
    try:
        body = json.loads(error.read(65_537) or b'{}') if error.fp is not None else {}
        issues = [str(item)[:60] for item in body.get('issues') or []][:8] if isinstance(body, dict) else []
    except (OSError, ValueError):
        pass
    finally:
        if error.fp is not None:
            error.close()
    detail = ', '.join(issues) if issues else 'no details'
    return f'Our service /{route} returned HTTP {error.code} (not ready): {detail}'


def probe(origin='http://127.0.0.1:8000'):
    origin = origin.rstrip('/')
    parsed = urlparse(origin)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query
            or parsed.fragment or not (parsed.scheme == 'https' or origin == 'http://127.0.0.1:8000')):
        raise ValueError('Use an HTTPS origin or the default localhost origin.')
    public = parsed.scheme == 'https'
    opener = build_opener(ProbeRedirect())
    for route in ('health', 'ready'):
        try:
            with opener.open(origin + '/' + route, timeout=10) as response:
                raw = response.read(65_537)
                if len(raw) > 65_536 or response.status != 200 or json.loads(raw).get('status') != 'ok':
                    raise RuntimeError('Service health check failed.')
        except HTTPError as error:
            # Our own /ready answers 503 with the list of failing checks; report them instead of a bare
            # "HTTP Error 503" so the log says which internal job is behind (not an upstream outage).
            raise RuntimeError(readiness_failure(route, error)) from error
    if public:
        for route in ('login', 'verify-email', 'reset-password'):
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
    parser.add_argument('action', choices=['backup', 'scheduled-backup', 'verify', 'probe'])
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument('--origin', default='http://127.0.0.1:8000', help='HTTPS origin for a public probe; defaults to localhost')
    args = parser.parse_args()
    if args.action in ('backup', 'scheduled-backup'):
        from app import configure_environment
        import auth
        configure_environment()
        from update_data import atomic_json
        try:
            directory = backup(db_path=auth.DB_PATH, storage_budget=10_000_000_000)
            result = {'status': 'ok', 'backup': str(directory), **recovery_check(directory)}
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            result = {'status': 'failed', 'error': str(error)[:220]}
        result['checked_at'] = datetime.now(timezone.utc).isoformat()
        atomic_json(result, PROJECT / 'data/operations/backup-status.json')
        print(json.dumps(result))
        if result['status'] != 'ok':
            raise SystemExit(1)
    elif args.action == 'verify':
        if not args.backup_dir:
            parser.error('--backup-dir is required')
        print(json.dumps(recovery_check(args.backup_dir)))
    else:
        from update_data import atomic_json
        try:
            result = probe(args.origin)
            if result['scope'] == 'local_health':
                result['backup'] = backup_status()
                status_file = PROJECT / 'data/operations/backup-status.json'
                if status_file.is_file() and json.loads(status_file.read_text()).get('status') != 'ok':
                    raise RuntimeError('Latest backup job failed; inspect private backup-status.json.')
                if result['backup']['status'] != 'ok':
                    raise RuntimeError('Local backup is missing, invalid or older than 48 hours.')
        except (HTTPError, URLError, RuntimeError, ValueError, OSError) as error:
            result = {'status': 'failed', 'error': str(error)[:220],
                      'checked_at': datetime.now(timezone.utc).isoformat()}
        directory = PROJECT / 'data' / 'operations'
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_json(result, directory / 'probe.json')
        print(json.dumps(result))
        if result['status'] != 'ok':
            raise SystemExit(1)
