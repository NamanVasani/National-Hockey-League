"""Opt-in, immutable five-hour reference forecasts for a fixed 72-hour trial."""
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, final_scores, score_day, score_features
from goal_performance import nhl_match_success
from update_data import atomic_json

TRIAL_FILE = 'five-hour-trial.json'
SOURCE_FILES = ('nhl_five_hour.py', 'goal_prediction.py', 'goal_features.py', 'goal_performance.py')
WINDOW_SECONDS = 120


def moment(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Trial timestamps require a timezone.')
    return result.astimezone(timezone.utc)


def fingerprints():
    return {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in SOURCE_FILES}


def load_protocol(root):
    path = Path(root) / TRIAL_FILE
    if not path.exists():
        return None
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if path.with_suffix('.json.sha256').read_text().strip() != digest:
        raise ValueError('Five-hour protocol checksum mismatch.')
    protocol = json.loads(raw)
    if (not re.fullmatch(r'[a-f0-9]{32}', protocol['release'])
            or not re.fullmatch(r'five_hour_[a-f0-9]{32}', protocol['cohort'])
            or moment(protocol['ends_at']) - moment(protocol['starts_at']) != timedelta(days=3)):
        raise ValueError('Invalid five-hour trial protocol.')
    return {**protocol, 'sha256': digest}


def declare(service, release):
    if (service.root / TRIAL_FILE).exists():
        raise ValueError('A five-hour trial is already declared; it cannot be replaced.')
    if not re.fullmatch(r'[a-f0-9]{32}', release):
        raise ValueError('Invalid pinned release.')
    directory = service.directory('nhl', 'nhl') / 'releases' / release
    report = json.loads((directory / 'report.json').read_bytes())
    now = datetime.now(timezone.utc)
    protocol = {'release': release, 'cohort': 'five_hour_' + release,
                'starts_at': now.isoformat(), 'ends_at': (now + timedelta(days=3)).isoformat(),
                'data_cutoff': report['data_cutoff'], 'model_name': report['name'],
                'files': {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
                          for name in ('report.json', 'model.joblib', 'history.json.gz')},
                'code_sha256': fingerprints(), 'window_seconds': WINDOW_SECONDS,
                'rule': 'Both scores exact, or one exact and the other within one goal.',
                'eligibility': 'Regular-season fixtures whose five-hour deadline falls within the UTC trial interval.',
                'input_policy': 'Frozen API history and model weights. No confirmed-starter claim; no retraining or late backfill.',
                'experimental': True, 'target': .65}
    # Verify artifacts before enabling the protocol.
    pinned_model(service, protocol)
    path = service.root / TRIAL_FILE
    atomic_json(protocol, path)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest() + '\n')
    path.with_suffix('.json.sha256').chmod(0o600)
    return load_protocol(service.root)


def pinned_model(service, protocol):
    if protocol['code_sha256'] != fingerprints():
        raise ValueError('Trial inference source changed; capture suspended.')
    directory = service.directory('nhl', 'nhl') / 'releases' / protocol['release']
    for name, digest in protocol['files'].items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError('Pinned trial artifact checksum mismatch.')
    report = json.loads((directory / 'report.json').read_bytes())
    from goal_prediction import model_policy
    if (report['version'] != protocol['release'] or report['policy'] != model_policy('nhl')
            or report['sport'] != 'nhl' or report['competition'] != 'nhl'
            or report.get('training_source') != 'official_nhl_api_json'
            or report['data_cutoff'] != protocol['data_cutoff']
            or report['artifact_sha256'] != protocol['files']['model.joblib']
            or report['history_sha256'] != protocol['files']['history.json.gz']):
        raise ValueError('Pinned trial report does not match its model and history.')
    with service._locks[('nhl', 'five-hour')]:
        cached = getattr(service, '_five_hour_model', None)
        if cached is None or cached[0] != protocol['files']:
            history = json.loads(gzip.decompress((directory / 'history.json.gz').read_bytes()))
            if not history or max(score_day(g, 'nhl').isoformat() for g in history) != report['data_cutoff']:
                raise ValueError('Pinned training history cutoff mismatch.')
            cached = (protocol['files'], joblib.load(directory / 'model.joblib'), history,
                      score_features(history, 'nhl')[3])
            service._five_hour_model = cached
        return cached[1:]


def forecast(service, protocol, game):
    from goal_prediction import estimate
    model, history, features = pinned_model(service, protocol)
    feature_day = score_day(game, 'nhl').isoformat()
    if protocol['data_cutoff'] >= feature_day:
        raise ValueError('Frozen history includes this fixture day or later.')
    values, samples = features(game)
    if min(samples.values()) < MIN_SAMPLES:
        raise ValueError('Missing history: at least 30 prior games per team required.')
    with threadpool_limits(limits=1):
        expected = estimate(model, np.asarray([values]))[0]
    return {key: game[key] for key in ('home', 'away', 'home_name', 'away_name')} | {
        'score': final_scores([expected], 'nhl', history)[0].tolist(), 'expected': expected.tolist(),
        'feature_date': feature_day, 'model_version': protocol['release'], 'samples': samples,
        'data_cutoff': protocol['data_cutoff'], 'unit': 'goals', 'experimental': True}


def coverage_table(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS five_hour_coverage (
        cohort TEXT, game_id TEXT, fixture TEXT NOT NULL, status TEXT NOT NULL,
        reason TEXT, checked_at TEXT NOT NULL, PRIMARY KEY(cohort,game_id))''')


def identity(game):
    return str(game['home']), str(game['away']), moment(game['start_time_utc'])


def observe(service, games, stale=False):
    protocol = load_protocol(service.root)
    if protocol is None:
        return
    if not stale:
        from nhl_probability_trial import resolve
        with service.ledger() as connection:
            resolve(connection, games)
    for game in games:
        now = datetime.now(timezone.utc)
        start = moment(game['start_time_utc'])
        deadline = start - timedelta(hours=5)
        key = (protocol['cohort'], str(game['game_id']))
        with service.ledger() as connection:
            coverage_table(connection)
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute('SELECT * FROM five_hour_coverage WHERE cohort=? AND game_id=?', key).fetchone()
            if existing is None and (game.get('game_type') != 'Regular season' or not
                    moment(protocol['starts_at']) <= deadline < moment(protocol['ends_at'])):
                continue
            connection.execute('INSERT OR IGNORE INTO five_hour_coverage VALUES (?,?,?,?,?,?)',
                (*key, json.dumps(game), 'scheduled', None, now.isoformat()))
            old = connection.execute('SELECT * FROM five_hour_coverage WHERE cohort=? AND game_id=?', key).fetchone()
            original = json.loads(old['fixture'])
            invalid = (identity(original) != identity(game) or not game.get('model_eligible', True)
                       or game.get('time_confirmed') is not True or game['home'] == game['away']
                       or game['state'] in ('CANCELLED', 'DELAYED'))
            if old['status'] in ('captured', 'excluded'):
                continue
            if old['status'] == 'missed_deadline' and (not invalid or stale):
                continue
            status, reason = ('excluded', 'Fixture or verified timing changed.') if invalid and not stale else ('scheduled', old['reason'])
            if stale:
                status, reason = 'stale_feed', 'Waiting for a fresh official fixture feed.'
            if now > deadline and status != 'excluded':
                status, reason = 'missed_deadline', reason or 'No capture before the five-hour deadline.'
            connection.execute('UPDATE five_hour_coverage SET status=?,reason=?,checked_at=? WHERE cohort=? AND game_id=?',
                               (status, reason, now.isoformat(), *key))
        if status in ('excluded', 'missed_deadline', 'stale_feed') or not deadline - timedelta(seconds=WINDOW_SECONDS) <= now <= deadline:
            continue
        try:
            if game['state'] not in ('FUT', 'PRE'):
                raise ValueError('Fixture is no longer pregame.')
            payload = forecast(service, protocol, game)
            # Re-read the provider after inference; its freshness check rejects stale cached responses.
            fresh, delayed = service.nhl_predictor().fixtures_with_freshness(game['game_date'])
            verified = next((g for g in fresh if str(g['game_id']) == key[1]), None)
            if delayed or verified is None:
                raise ValueError('Fresh fixture verification unavailable after inference.')
            if (identity(verified) != identity(game) or not verified.get('model_eligible', True)
                    or verified.get('time_confirmed') is not True or verified['state'] not in ('FUT', 'PRE')):
                raise ValueError('Fixture changed during inference.')
            pinned_model(service, protocol)
            with service.ledger() as connection:
                connection.execute('BEGIN IMMEDIATE')
                committed = datetime.now(timezone.utc)
                latest, delayed = service.nhl_predictor().fixtures_with_freshness(game['game_date'])
                verified = next((g for g in latest if str(g['game_id']) == key[1]), None)
                if (delayed or verified is None or identity(verified) != identity(game)
                        or verified.get('time_confirmed') is not True or not verified.get('model_eligible', True)
                        or verified['state'] not in ('FUT', 'PRE')):
                    raise ValueError('Fixture changed while waiting for the write lock.')
                committed = datetime.now(timezone.utc)
                if not max(moment(protocol['starts_at']), deadline - timedelta(seconds=WINDOW_SECONDS)) <= committed <= deadline:
                    raise ValueError('Inference or write-lock wait crossed the five-hour capture window.')
                connection.execute('INSERT OR IGNORE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,NULL)',
                    ('nhl', 'nhl', key[1], key[0], committed.isoformat(), start.isoformat(), protocol['sha256'],
                     json.dumps(payload, allow_nan=False)))
                if datetime.now(timezone.utc) > deadline:
                    raise ValueError('Forecast write crossed the five-hour deadline.')
                connection.execute('UPDATE five_hour_coverage SET status=?,reason=NULL,checked_at=? WHERE cohort=? AND game_id=?',
                                   ('captured', committed.isoformat(), *key))
        except (OSError, RuntimeError, ValueError) as exc:
            with service.ledger() as connection:
                now = datetime.now(timezone.utc)
                status = 'missed_deadline' if now > deadline else 'missing_history' if 'history' in str(exc).lower() else 'inference_failure'
                connection.execute("UPDATE five_hour_coverage SET status=?,reason=?,checked_at=? WHERE cohort=? AND game_id=? AND status NOT IN ('captured','excluded')",
                                   (status, str(exc)[:240], now.isoformat(), *key))


def progress(service):
    protocol = load_protocol(service.root)
    if protocol is None:
        return {'state': 'not_enabled'}
    with service.ledger() as connection:
        coverage_table(connection)
        coverage = connection.execute('SELECT * FROM five_hour_coverage WHERE cohort=? ORDER BY game_id', (protocol['cohort'],)).fetchall()
        picks = {row['game_id']: row for row in connection.execute('SELECT * FROM score_horizons WHERE sport=? AND competition=? AND horizon=?',
                 ('nhl', 'nhl', protocol['cohort']))}
    records = []
    for row in coverage:
        game = json.loads(row['fixture'])
        pick = picks.get(row['game_id'])
        payload = json.loads(pick['payload']) if pick else {}
        actual = json.loads(pick['actual']) if pick and pick['actual'] else None
        result = 'excluded' if isinstance(actual, dict) else 'pending' if pick else row['status']
        if isinstance(actual, list):
            metric = nhl_match_success([actual], [payload['score']])
            result = 'exact' if metric['exact_correct'] else 'near_correct' if metric['near_correct'] else 'missed'
        records.append({**game, **payload, 'coverage_status': row['status'], 'reason': actual.get('excluded') if isinstance(actual, dict) else row['reason'],
                        'actual': actual, 'result': result, 'captured_at': pick['captured_at'] if pick else None})
    counts = {key: sum(r['result'] == key for r in records) for key in
              ('exact', 'near_correct', 'missed', 'pending', 'excluded', 'missed_deadline', 'scheduled', 'stale_feed', 'missing_history', 'inference_failure')}
    settled = counts['exact'] + counts['near_correct'] + counts['missed']
    return {'state': 'collecting' if datetime.now(timezone.utc) < moment(protocol['ends_at']) else 'awaiting_results' if counts['pending'] else 'complete',
            'protocol': protocol, 'summary': {**counts, 'eligible': len(records), 'captured': len(picks), 'settled': settled,
                'exact_accuracy': counts['exact'] / settled if settled else None,
                'combined_accuracy': (counts['exact'] + counts['near_correct']) / settled if settled else None},
            'records': records, 'poll_errors': getattr(service, '_five_hour_errors', {})}


def poll(service):
    current = progress(service)
    if current['state'] == 'not_enabled':
        return
    today = datetime.now(ZoneInfo('America/New_York')).date()
    days = {today.isoformat(), (today + timedelta(days=1)).isoformat()} if current['state'] == 'collecting' else set()
    days.update(r['game_date'] for r in current['records'] if r['result'] in ('pending', 'scheduled', 'stale_feed', 'missing_history', 'inference_failure'))
    errors = {}
    for day in sorted(days):
        try:
            games, stale = service.nhl_predictor().fixtures_with_freshness(day)
            observe(service, games, stale)
            missing = [r for r in current['records'] if r['game_date'] == day
                       and str(r['game_id']) not in {str(g['game_id']) for g in games}]
            observe(service, missing, stale=True)
            if stale:
                errors[day] = 'Official fixture feed is stale.'
        except (OSError, RuntimeError, ValueError) as exc:
            errors[day] = str(exc)[:240]
            known = [r for r in current['records'] if r['game_date'] == day]
            observe(service, known, stale=True)
    service._five_hour_errors = errors


if __name__ == '__main__':
    import argparse
    from goal_prediction import GoalPrediction
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--declare', metavar='RELEASE')
    args = parser.parse_args()
    service = GoalPrediction()
    if args.declare:
        declare(service, args.declare)
    print(json.dumps(progress(service), indent=2))
