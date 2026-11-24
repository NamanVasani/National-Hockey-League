"""Repeatable read-only goal target, horizon, subgroup and frozen-forecast checks."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import json
import sqlite3

import numpy as np

from goal_features import FEATURE_NAMES, MIN_SAMPLES, final_scores, score_day, score_features
from goal_performance import metrics, nhl_rate_metrics, nhl_joint_metrics
from update_data import PROJECT_DIR, atomic_json, fetch_season_games

CACHE = PROJECT_DIR / 'data/goals/providers/nhl'
OUTPUT = PROJECT_DIR / 'data/evaluations/goal_prediction_checks.json'


def official_results(rows, season):
    games = {}
    for row in rows:
        if row['season'] != season:
            raise ValueError('Official result belongs to another season.')
        if row['gameType'] != 2 or row['gameStateId'] not in (6, 7):
            continue
        scores = [row['homeScore'], row['visitingScore']]
        if any(type(value) is not int or not 0 <= value <= 50 for value in scores):
            raise ValueError('Official final score is invalid.')
        period = row.get('period')
        if type(period) is not int or period not in (3, 4, 5):
            raise ValueError('Unverified NHL final-period format.')
        if season >= 20052006 and (scores[0] == scores[1] or (period > 3 and abs(scores[0] - scores[1]) != 1)):
            raise ValueError('Modern NHL final scores contradict the final period.')
        key = str(row['id'])
        game = {'score': scores, 'settled_in': {3: 'REG', 4: 'OT', 5: 'SO'}[period],
                'home_id': row['homeTeamId'], 'away_id': row['visitingTeamId'],
                'day': str(row['gameDate'])[:10], 'season': season}
        if key in games and games[key] != game:
            raise ValueError('Conflicting official results for one game.')
        games[key] = game
    return games


def summarize(rows):
    actual = np.asarray([row['actual'] for row in rows])
    predicted = np.asarray([row['score'] for row in rows])
    result = metrics(actual, predicted, 1)
    result['matches'] = len(rows)
    rate_rows = [row for row in rows if 'expected' in row]
    if rate_rows:
        rates = [row['expected'] for row in rate_rows]
        outcomes = [row['actual'] for row in rate_rows]
        result['rate_diagnostic_matches'] = len(rate_rows)
        result['rates'] = nhl_rate_metrics(outcomes, rates)
        result['joint'] = nhl_joint_metrics(outcomes, rates, [row['score'] for row in rate_rows])
    baseline = [row for row in rows if row.get('baseline_policy') == 'prior_attack_defence_legal_v1']
    if baseline:
        result['prospective_baseline_matches'] = len(baseline)
        result['prospective_baseline'] = metrics([row['actual'] for row in baseline],
                                                [row['baseline_score'] for row in baseline], 1)
    captured_rates = [row for row in rows if 'prior_rate' in row]
    if captured_rates:
        result['posthoc_baseline'] = {'matches': len(captured_rates),
            'metrics': metrics([row['actual'] for row in captured_rates],
                               final_scores([row['prior_rate'] for row in captured_rates], 'nhl'), 1),
            'note': 'Retrospectively decoded from genuinely captured prior rates; not a preregistered baseline.'}
    return result


def frozen_records(records, protocol=None):
    usable, excluded, trial = [], Counter(), []
    for record in records:
        prediction = json.loads(record['payload'])
        actual = json.loads(record['actual']) if record['actual'] else None
        start = datetime.fromisoformat(record['start_time'].replace('Z', '+00:00'))
        captured = datetime.fromisoformat(record['captured_at'].replace('Z', '+00:00'))
        if start.tzinfo is None or captured.tzinfo is None:
            raise ValueError('Frozen forecast timestamps must include timezones.')
        if (protocol and captured < start and not isinstance(actual, dict)
                and prediction.get('model_policy') == protocol['model_policy']
                and prediction.get('model_name') == protocol['model_name']
                and prediction.get('baseline_policy') == protocol['baseline_policy']
                and min(prediction.get('samples', {}).values(), default=0) >= 30
                and captured >= datetime.fromisoformat(protocol['declared_at'])):
            trial.append((captured, record['game_id']))
        if captured >= start:
            excluded['late_capture'] += 1
        elif isinstance(actual, dict):
            excluded['ledger_exclusion'] += 1
        elif actual is None:
            excluded['pending'] += 1
        elif not prediction.get('score') or min(prediction.get('samples', {}).values(), default=0) < 30:
            excluded['legacy_or_missing_score'] += 1
        else:
            usable.append({**prediction, 'actual': actual,
                'game_id': record['game_id'], 'game_day': score_day({'start_time_utc': start.isoformat()}, 'nhl').isoformat(),
                'horizon_hours': (start - captured).total_seconds() / 3600})
    result = {'recorded': len(records), 'excluded': dict(excluded), 'settled_supported': len(usable)}
    if usable:
        result['actual_deployed_forecasts'] = summarize(usable)
        cohorts = defaultdict(list)
        for row in usable:
            label = 'under_6_hours' if row['horizon_hours'] < 6 else '6_to_24_hours' if row['horizon_hours'] < 24 else '24_hours_or_more'
            cohorts[label].append(row)
        result['horizon_cohorts'] = {key: summarize(rows) for key, rows in cohorts.items()}
    if protocol:
        ids = {game_id for _, game_id in sorted(trial)[:protocol['matches']]}
        settled = [row for row in usable if row['game_id'] in ids]
        result['declared_trial'] = {'model_policy': protocol['model_policy'], 'model_name': protocol['model_name'],
            'target_matches': protocol['matches'],
            'captured_matches': len(ids), 'settled_matches': len(settled),
            'ready_for_fixed_review': len(settled) == protocol['matches'],
            'note': 'First eligible captures after declaration; no early promotion from interim results.'}
        if settled:
            result['declared_trial']['interim_metrics'] = summarize(settled)
            result['declared_trial']['releases'] = dict(Counter(row['model_version'] for row in settled))
        if len(settled) == protocol['matches']:
            differences = np.array([int(row['score'] == row['actual']) - int(row['baseline_score'] == row['actual']) for row in settled])
            days = np.array([row['game_day'] for row in settled], dtype='datetime64[D]').astype(int) // 7
            groups, inverse = np.unique(days, return_inverse=True)
            totals, counts = np.bincount(inverse, weights=differences), np.bincount(inverse)
            rng = np.random.default_rng(42)
            samples = rng.integers(len(groups), size=(2000, len(groups)))
            gain = totals[samples].sum(axis=1) / counts[samples].sum(axis=1)
            result['declared_trial']['fixed_review'] = {'paired_exact_accuracy_gain': float(differences.mean()),
                'calendar_week_bootstrap_95_percent_interval': np.quantile(gain, [.025, .975]).tolist(),
                'weeks': len(groups), 'auto_promotion': False}
    result['limitation'] = ('Saved forecasts are genuinely prospective. Historical input revision timestamps are unknown; '
                           'later data corrections cannot be proven absent. Small cohorts do not establish future accuracy.')
    return result


def subgroups(rows):
    filters = {'shutout': lambda row: min(row['actual']) == 0,
               'five_plus_goals': lambda row: max(row['actual']) >= 5,
               'large_predicted_mismatch': lambda row: abs(row['expected'][0] - row['expected'][1]) >= 2,
               'back_to_back': lambda row: row.get('minimum_rest_days') == 1,
               'long_rest': lambda row: row.get('minimum_rest_days', 0) >= 4,
               'overtime_or_shootout': lambda row: row.get('settled_in') in ('OT', 'SO')}
    return {name: summarize(selected) for name, predicate in filters.items()
            if (selected := [row for row in rows if predicate(row)])}


def check(fetch=False):
    directory = PROJECT_DIR / 'data/goals/nhl/nhl'
    pointer_bytes = (directory / 'active.json').read_bytes()
    pointer = json.loads(pointer_bytes)
    release = directory / 'releases' / pointer['release']
    raw = (release / 'report.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pointer['report_sha256']:
        raise ValueError('The active goal report failed its checksum.')
    report = json.loads(raw)
    history_bytes = (release / 'history.json.gz').read_bytes()
    if hashlib.sha256(history_bytes).hexdigest() != report['history_sha256']:
        raise ValueError('The goal history failed its checksum.')
    history = json.loads(gzip.decompress(history_bytes))
    history_ids = {game['game_id'] for game in history}
    outcomes, sources, classifications = {}, [], {}
    for season in sorted({game['season'] for game in history}):
        path = CACHE / f'{season}.json'
        if fetch:
            rows = fetch_season_games(season)
            official_results(rows, season)
            atomic_json({'fetched_at': datetime.now(timezone.utc).isoformat(), 'rows': rows}, path)
        if path.is_file():
            cached = json.loads(path.read_text())
            classifications.update({str(row['id']): row['gameType'] for row in cached['rows']})
            outcomes.update(official_results(cached['rows'], season))
            sources.append({'season': season, 'fetched_at': cached['fetched_at']})
        print('Official target audit', season, 'cached' if path.is_file() else 'not fetched', flush=True)
    wrong = [{'game_id': game['game_id'], 'stored': [game['home_score'], game['away_score']],
              'official': outcomes[game['game_id']]['score']}
             for game in history if game['game_id'] in outcomes and
             [game['home_score'], game['away_score']] != outcomes[game['game_id']]['score']]
    with sqlite3.connect('file:' + str(PROJECT_DIR / 'data/goals/predictions.sqlite3') + '?mode=ro', uri=True) as connection:
        connection.row_factory = sqlite3.Row
        records = [dict(row) for row in connection.execute('SELECT * FROM score_picks WHERE sport=? AND competition=?', ('nhl', 'nhl'))]
    test = json.loads(gzip.decompress((release / 'test-predictions.json.gz').read_bytes()))
    context, previous = {}, {}
    for game in sorted(history, key=lambda row: (score_day(row, 'nhl'), row['game_id'])):
        day = score_day(game, 'nhl')
        rest = [(day - previous[game[side]]).days for side in ('home', 'away') if game[side] in previous]
        context[game['game_id']] = {'minimum_rest_days': min(rest)} if len(rest) == 2 else {}
        for side in ('home', 'away'):
            previous[game[side]] = day
    test = [{**row, **context.get(row['game_id'], {}),
             'settled_in': outcomes.get(row['game_id'], {}).get('settled_in'),
             'actual': [row['home_score'], row['away_score']]} for row in test]
    values, _, _, _ = score_features(history, 'nhl')
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    missing = (~np.isfinite(values[supported])).mean(axis=0)
    identities = defaultdict(set)
    for game in history:
        official = outcomes.get(game['game_id'])
        if official:
            for side in ('home', 'away'):
                identities[game[side]].add(official[side + '_id'])
    protocol_path = PROJECT_DIR / 'data/evaluations/goal_prospective_protocol.json'
    protocol = json.loads(protocol_path.read_text()) if protocol_path.is_file() else None
    result = {'checked_at': datetime.now(timezone.utc).isoformat(), 'source_release': report['version'],
        'history_matches': len(history), 'official_matches_checked': sum(game['game_id'] in outcomes for game in history),
        'official_completed_matches_through_cutoff': sum(row['day'] <= report['data_cutoff'] for row in outcomes.values()),
        'missing_history_game_ids': sorted(key for key, row in outcomes.items()
            if row['day'] <= report['data_cutoff'] and key not in history_ids),
        'official_sources': sources, 'score_mismatches': wrong,
        'missing_official_game_ids': [game['game_id'] for game in history if game['game_id'] not in outcomes],
        'wrong_competition_game_ids': [game['game_id'] for game in history
                                      if classifications.get(game['game_id'], 2) != 2],
        'historical_input_availability': 'Pregame ordering is enforced; historical provider revision timestamps are unavailable.',
        'features_with_missing_values': {name: float(fraction) for name, fraction in zip(FEATURE_NAMES, missing) if fraction},
        'multiple_team_ids_for_abbreviation': {name: sorted(ids) for name, ids in identities.items() if len(ids) > 1},
        'identity_policy': 'Score form uses the stored abbreviation. Different historical abbreviations remain separate; '
                           'multiple official IDs with the same abbreviation share form. No unverified franchise transfer is inferred.',
        'settlement_counts': dict(Counter(outcomes[game['game_id']]['settled_in'] for game in history if game['game_id'] in outcomes)),
        'frozen': frozen_records(records, protocol), 'historical_test': summarize(test), 'historical_subgroups': subgroups(test),
        'note': 'Read-only diagnostics. Official final-period metadata is a target label, never a pregame feature. '
                'Historical test periods have been examined previously.'}
    if (directory / 'active.json').read_bytes() != pointer_bytes:
        raise RuntimeError('The active release changed during the audit; retry on one snapshot.')
    atomic_json(result, OUTPUT)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch-results', action='store_true')
    args = parser.parse_args()
    result = check(args.fetch_results)
    print(json.dumps({'report': str(OUTPUT), 'official_matches_checked': result['official_matches_checked'],
                      'score_mismatches': len(result['score_mismatches']), 'frozen': result['frozen']}, indent=2))
    raise SystemExit(bool(result['score_mismatches'] or result['missing_official_game_ids'] or result['missing_history_game_ids']))
