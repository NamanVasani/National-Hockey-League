"""Starter-aware Ridge ablation and frozen shadow forecasts, never automatic promotion."""
import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlencode

import joblib
import numpy as np
from sklearn.base import clone
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, score_day, score_features, final_scores
from goal_performance import score_quality
from research_goal_prediction import candidates, fit_predict, scorecard, choose
from update_data import (PROJECT_DIR, API_BASE, _is_rejected_filter, atomic_json, current_season, fetch_json,
                         validate_season)

ROOT = PROJECT_DIR / 'data/goals/starters'
SIDE_FEATURES = ['save_above_league_35', 'save_above_league_10', 'log_shots_35',
                 'rest_days', 'minutes_last_7_days', 'appearances_35', 'unverified_appearances_35']
FEATURES = [side+'_'+name for side in ('home', 'away') for name in SIDE_FEATURES]


def validate_stats(payload, season):
    validate_season(season)
    rows, total = payload.get('data'), payload.get('total')
    if not isinstance(rows, list) or type(total) is not int or total != len(rows):
        raise ValueError('Official goalie statistics are incomplete.')
    seen, verified, withheld = set(), [], {}
    for row in rows:
        game_id, player = row.get('gameId'), row.get('playerId')
        if (type(game_id) is not int or not re.fullmatch(str(season)[:4]+r'02\d{4}', str(game_id))
                or type(player) is not int or player <= 0 or (game_id, player) in seen
                or type(row.get('gamesStarted')) is not int or row['gamesStarted'] not in (0, 1)
                or row.get('homeRoad') not in ('H', 'R') or not row.get('goalieFullName')
                or not row.get('teamAbbrev') or not row.get('opponentTeamAbbrev')):
            raise ValueError('Invalid, duplicated or ambiguous official goalie appearance.')
        datetime.strptime(row['gameDate'], '%Y-%m-%d')
        for field in ('saves', 'shotsAgainst', 'goalsAgainst', 'timeOnIce'):
            if type(row.get(field)) is not int or row[field] < 0:
                raise ValueError('Invalid goalie counts or ice time.')
        consistent = row['saves']+row['goalsAgainst'] == row['shotsAgainst'] and row['timeOnIce'] <= 3900
        if not consistent:
            withheld[str(game_id)] = 'Goalie save/shot totals or ice time are inconsistent; performance counts withheld.'
        verified.append({**row, 'stats_verified': consistent})
        seen.add((game_id, player))
    return verified, withheld


def collect(seasons, root=ROOT, refresh=False):
    directory = Path(root)/'seasons'; directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = {'checked_at': datetime.now(timezone.utc).isoformat(), 'seasons': {}, 'failed': []}
    for season in seasons:
        path = directory/f'{season}.json'
        try:
            cached = None
            if path.is_file():
                try:
                    cached = json.loads(path.read_text()); validate_stats(cached['payload'], season)
                except (OSError, ValueError, KeyError):
                    cached = None
            if cached is None or refresh:
                url = API_BASE+'/goalie/summary?'+urlencode({'isAggregate': 'false', 'isGame': 'true',
                    'start': 0, 'limit': -1, 'cayenneExp': f'seasonId={season} and gameTypeId=2'})
                try:
                    payload = fetch_json(url, timeout=20)
                except RuntimeError as error:
                    # Statistics API rejects per-game queries (HTTP 400) since Dec 2026: rebuild the same
                    # rows from the official per-game feeds on api-web.nhle.com.
                    if not _is_rejected_filter(error):
                        raise
                    import nhl_web_stats
                    rows = nhl_web_stats.report('goalie/summary', season, timeout=20)
                    payload, url = {'data': rows, 'total': len(rows)}, nhl_web_stats.SOURCE
                validate_stats(payload, season)
                cached = {'fetched_at': datetime.now(timezone.utc).isoformat(), 'source': url, 'payload': payload}
                atomic_json(cached, path)
            _, withheld = validate_stats(cached['payload'], season)
            result['seasons'][str(season)] = {'appearances': cached['payload']['total'], 'fetched_at': cached['fetched_at'],
                                             'withheld_performance_games': withheld}
        except (OSError, ValueError, RuntimeError) as error:
            result['failed'].append({'season': season, 'error': str(error)[:200]})
        print('Goalie season', season, result['seasons'].get(str(season), 'will retry'), flush=True)
    atomic_json(result, Path(root)/'collection.json')
    return result


def read_stats(root=ROOT):
    rows, provenance = [], {}
    for path in sorted((Path(root)/'seasons').glob('*.json')):
        raw = path.read_bytes(); cached = json.loads(raw)
        appearances, withheld = validate_stats(cached['payload'], int(path.stem)); rows.extend(appearances)
        provenance[path.stem] = {'sha256': hashlib.sha256(raw).hexdigest(), 'fetched_at': cached['fetched_at'],
                                 'withheld_performance_games': withheld}
    if not rows:
        raise ValueError('No verified official goalie statistics are available.')
    return rows, provenance


def aligned_stats(games, rows):
    """Historical actual starters are conditional research inputs, not pregame archives."""
    lookup = {str(game['game_id']): game for game in games}
    grouped, failures = defaultdict(list), {}
    for row in rows:
        game = lookup.get(str(row['gameId']))
        if game is None:
            continue
        side = 'home' if row['homeRoad'] == 'H' else 'away'; other = 'away' if side == 'home' else 'home'
        if (row['gameDate'] != score_day(game, 'nhl').isoformat() or row['teamAbbrev'] != game[side]
                or row['opponentTeamAbbrev'] != game[other] or row['goalsAgainst'] > game[other+'_score']):
            failures[str(row['gameId'])] = 'Goalie appearance identity or totals disagree with the verified game.'
        grouped[str(row['gameId'])].append(row)
    starters, appearances = {}, []
    for game_id, group in grouped.items():
        if game_id in failures:
            continue
        pair = []
        for side in ('H', 'R'):
            chosen = [row['playerId'] for row in group if row['homeRoad'] == side and row['gamesStarted'] == 1]
            if len(chosen) != 1:
                failures[game_id] = 'Exactly one explicitly recorded starting goalie is required per team.'
                break
            pair.extend(chosen)
        if game_id not in failures:
            starters[game_id] = pair
            appearances.extend(group)
    return starters, appearances, failures


def normalize_name(value):
    value = re.sub(r'\s*\([AC]\)\s*$', '', value, flags=re.I)
    return ''.join(c for c in unicodedata.normalize('NFKD', value).casefold() if c.isascii() and c.isalnum())


class GoalieHistory:
    def __init__(self, rows):
        self.rows = sorted(rows, key=lambda row: (row['gameDate'], row['gameId'], row['playerId']))
        self.days = [row['gameDate'] for row in self.rows]
        self.by_player = defaultdict(list)
        self.names = defaultdict(set)
        for row in self.rows:
            self.by_player[row['playerId']].append(row)
            self.names[normalize_name(row['goalieFullName'])].add(row['playerId'])
        self.player_days = {key: [row['gameDate'] for row in values] for key, values in self.by_player.items()}

    def identity(self, name, day):
        matches = [player for player in self.names[normalize_name(name)]
                   if bisect_left(self.player_days[player], day) > 0]
        if len(matches) != 1:
            raise ValueError('Confirmed goalie name does not resolve to one previously observed NHL player ID.')
        return matches[0]

    def features(self, day, players):
        date = datetime.strptime(day, '%Y-%m-%d').date()
        league = self.rows[max(0, bisect_left(self.days, day)-1000):bisect_left(self.days, day)]
        league = [row for row in league if row.get('stats_verified', True)]
        shots = sum(row['shotsAgainst'] for row in league)
        prior = sum(row['saves'] for row in league)/shots if shots else .91
        features = []
        for player in players:
            if player is None:
                features.extend([np.nan]*len(SIDE_FEATURES)); continue
            rows = self.by_player.get(player, [])
            end = bisect_left(self.player_days.get(player, []), day); past = rows[max(0, end-35):end]
            def relative_save(values, strength):
                values = [row for row in values if row.get('stats_verified', True)]
                shots = sum(row['shotsAgainst'] for row in values)
                return (sum(row['saves'] for row in values)+strength*prior)/(shots+strength)-prior
            rest = min(60, (date-datetime.strptime(past[-1]['gameDate'], '%Y-%m-%d').date()).days) if past else 7
            minutes = sum(row['timeOnIce']/60 for row in past if row.get('stats_verified', True)
                          if (date-datetime.strptime(row['gameDate'], '%Y-%m-%d').date()).days <= 7)
            features.extend([relative_save(past, 300), relative_save(past[-10:], 100),
                             np.log1p(sum(row['shotsAgainst'] for row in past if row.get('stats_verified', True))),
                             rest, minutes, len(past), sum(not row.get('stats_verified', True) for row in past)])
        return np.asarray(features)


def evaluate(games, incumbent, rows):
    from goal_prediction import eligible
    values, actual, games, _ = score_features(eligible(games), 'nhl')
    starters, appearances, failures = aligned_stats(games, rows)
    context = GoalieHistory(appearances)
    extra = np.asarray([context.features(score_day(game, 'nhl').isoformat(), starters.get(str(game['game_id']), [None, None])) for game in games])
    augmented = np.column_stack((values, extra))
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    known = np.isfinite(extra).all(axis=1)
    seasons = np.array([game['season'] for game in games]); days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    complete = sorted(season for season in set(seasons[supported]) if season < current_season())
    if len(complete) < 4:
        raise ValueError('Need four completed seasons for earlier validation and a later historical test.')
    validation_seasons, test_season = complete[-4:-1], complete[-1]
    spec = candidates(incumbent)['incumbent']; extended = (incumbent, np.arange(augmented.shape[1]), None, None)
    predicted = {'incumbent': [], 'starter_aware': []}; targets, dates, folds = [], [], []
    with threadpool_limits(limits=1):
        for season in validation_seasons:
            training, testing = supported & (seasons < season), supported & known & (seasons == season)
            coverage = float(testing.sum()/sum(supported & (seasons == season)))
            if coverage < .95:
                raise ValueError(f'Historical starter coverage below 95% in {season}: {coverage:.1%}')
            predicted['incumbent'].append(fit_predict(spec, values, actual, days, training, testing))
            predicted['starter_aware'].append(fit_predict(extended, augmented, actual, days, training, testing))
            targets.append(actual[testing]); dates.append(days[testing]); folds.append({'season': int(season), 'coverage': coverage, 'games': int(testing.sum())})
        targets = np.concatenate(targets); predicted = {key: np.concatenate(parts) for key, parts in predicted.items()}
        selected, validation, uncertainty = choose(targets, predicted, np.concatenate(dates))
        checks = score_quality(validation['starter_aware'], validation['incumbent'])['checks']
        checks['joint_log_loss'] = validation['starter_aware']['joint_log_loss'] <= validation['incumbent']['joint_log_loss']
        qualified = all(checks.values()) and uncertainty['validation_supports_replacement'] and selected == 'starter_aware'
        training, testing = supported & (seasons < test_season), supported & known & (seasons == test_season)
        if testing.sum()/sum(supported & (seasons == test_season)) < .95:
            raise ValueError('Later historical test starter coverage is below 95%.')
        test = {'incumbent': scorecard(actual[testing], fit_predict(spec, values, actual, days, training, testing)),
                'starter_aware': scorecard(actual[testing], fit_predict(extended, augmented, actual, days, training, testing))}
        fitted = {key: clone(incumbent).fit(features[supported], actual[supported])
                  for key, features in (('reference', values), ('candidate', augmented))}
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'features': FEATURES, 'folds': folds,
              'validation': validation, 'checks': checks, 'uncertainty': uncertainty,
              'historical_quality_qualified': bool(qualified), 'test_season': int(test_season), 'test': test,
              'test_used_for_selection': False, 'activated': False, 'data_cutoff': str(days[supported].max()),
              'excluded_games': failures, 'fitted_games': int(supported.sum()),
              'note': 'Retrospectively recorded actual starters condition this historical diagnostic. Their pregame publication times '
                      'are unknown. Historical periods have been revisited. No prospective accuracy or pregame availability claim; '
                      'both models fit the same earlier rows, and only earlier league days enter goalie form.'}
    return fitted, report


def train(service, root=ROOT):
    root = Path(root)
    if (root/'model.json').exists():
        raise ValueError('The frozen starter model already exists; do not overwrite a declared candidate.')
    model, source, history, _ = service.load('nhl', 'nhl')
    today = datetime.now(timezone.utc).date().isoformat()
    history = [game for game in history if score_day(game, 'nhl').isoformat() < today]
    rows, provenance = read_stats(root)
    fitted, report = evaluate(history, model['pregame'], rows)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root/'model.joblib'; joblib.dump(fitted, path); path.chmod(0o600)
    report.update({'artifact_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'source_release': source['version'],
                   'model_policy': source['policy'], 'source_seasons': provenance,
                   'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   'prospective_trial': {'matches': 500, 'horizon': 'starter_15_minutes',
                       'rule': 'First 500 matching, supported, confirmed-starter captures actually committed 5–15 minutes '
                               'before start, sorted by scheduled start then game ID. Both pipelines are frozen. '
                               'No early or automatic promotion; same score-quality guard and positive paired '
                               'calendar-week interval required, at least eight calendar-week groups.'}})
    atomic_json({'rows': rows}, root/'training-stats.json')
    report['training_stats_sha256'] = hashlib.sha256((root/'training-stats.json').read_bytes()).hexdigest()
    atomic_json(report, root/'model.json')
    (root/'model.json.sha256').write_text(hashlib.sha256((root/'model.json').read_bytes()).hexdigest()+'\n')
    (root/'model.json.sha256').chmod(0o600)
    return report


def refresh_current(root=ROOT):
    root = Path(root)
    if not (root/'model.json').is_file():
        return {'state': 'not_trained'}
    season = current_season(); path = root/'seasons'/f'{season}.json'
    if path.is_file():
        try:
            cached = json.loads(path.read_text()); validate_stats(cached['payload'], season)
            age = (datetime.now(timezone.utc)-datetime.fromisoformat(cached['fetched_at'])).total_seconds()
            if 0 <= age < 3600:
                return {'state': 'fresh', 'fetched_at': cached['fetched_at']}
        except (OSError, ValueError, KeyError):
            pass
    result = collect([season], root, refresh=True)
    if result['failed']:
        raise RuntimeError('Official starter/goalie statistics refresh failed; retaining the last verified cache.')
    return {'state': 'fresh', **result['seasons'][str(season)]}


def runtime(service):
    root = service.root/'starters'; report_path = root/'model.json'
    if not report_path.is_file():
        return None
    source = service.load('nhl', 'nhl')
    if source is None:
        return None
    signature = (report_path.stat().st_mtime_ns, (root/'model.joblib').stat().st_mtime_ns, source[1]['version'],
                 tuple((path.name, path.stat().st_mtime_ns) for path in sorted((root/'seasons').glob('*.json'))))
    cached = getattr(service, '_starter_runtime', None)
    if cached and cached[0] == signature:
        return cached[1]
    raw = report_path.read_bytes(); digest = hashlib.sha256(raw).hexdigest()
    if digest != (root/'model.json.sha256').read_text().strip():
        raise ValueError('Frozen starter model report failed its checksum.')
    report = json.loads(raw)
    if report['code_sha256'] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest():
        raise ValueError('Starter implementation changed after declaration; do not reuse its frozen trial.')
    if report['artifact_sha256'] != hashlib.sha256((root/'model.joblib').read_bytes()).hexdigest():
        raise ValueError('Frozen starter model failed its checksum.')
    rows, provenance = read_stats(root)
    _, appearances, _ = aligned_stats(source[2], rows)
    result = (joblib.load(root/'model.joblib'), report, digest, GoalieHistory(appearances), provenance)
    service._starter_runtime = signature, result
    return result


def capture_shadow(service, game):
    """Preserve the first genuinely observed confirmed-starter forecast in its own cohort."""
    now = datetime.now(timezone.utc)
    if game['state'] not in ('FUT', 'PRE') or not game.get('model_eligible', True) or game.get('time_confirmed') is False:
        return
    start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
    if not 5 < (start-now).total_seconds()/60 <= 15:
        return
    loaded = runtime(service)
    if loaded is None:
        return
    fitted, report, digest, context, provenance = loaded
    horizon = report['prospective_trial']['horizon']; day = score_day(game, 'nhl').isoformat()
    if report['data_cutoff'] >= day or now < datetime.fromisoformat(report['created_at']):
        return
    season = provenance.get(str(game['season']))
    if not season or not 0 <= (now-datetime.fromisoformat(season['fetched_at'])).total_seconds() < 36*3600:
        return
    with service.ledger() as connection:
        if connection.execute('SELECT 1 FROM score_horizons WHERE game_id=? AND horizon=?', (str(game['game_id']), horizon)).fetchone():
            return
    import auth
    evidence = auth.pregame_evidence(game, now)
    if evidence['status'] != 'confirmed':
        return
    players = [context.identity(evidence[side]['starting_goalie']['name'], day) for side in ('home', 'away')]
    values, samples = service.load('nhl', 'nhl')[3](game)
    if min(samples.values()) < MIN_SAMPLES:
        return
    extra = context.features(day, players)
    from goal_prediction import estimate
    with threadpool_limits(limits=1):
        reference = estimate(fitted['reference'], np.asarray([values]))[0]
        candidate = estimate(fitted['candidate'], np.asarray([np.r_[values, extra]]))[0]
    payload = {'home': str(game['home']), 'away': str(game['away']), 'feature_date': day,
               'score': final_scores([candidate], 'nhl')[0].tolist(), 'expected': candidate.tolist(),
               'reference_expected': reference.tolist(), 'reference_score': final_scores([reference], 'nhl')[0].tolist(),
               'model_version': report['source_release'], 'starter_artifact_sha256': report['artifact_sha256'],
               'starter_report_sha256': digest, 'input_evidence': evidence, 'confirmed_goalie_ids': players,
               'goalie_context': extra.tolist(), 'source_fetched_at': season['fetched_at'], 'samples': samples,
               'source_stats_sha256': season['sha256'], 'horizon': horizon}
    source_path = service.root/'starters/seasons'/f'{game["season"]}.json'
    source_raw = source_path.read_bytes()
    if hashlib.sha256(source_raw).hexdigest() != season['sha256']:
        return  # The source refreshed during inference; retry against one consistent snapshot.
    archive = service.root/'starters/observed-sources'/f'{season["sha256"]}.json'
    if not archive.is_file():
        atomic_json(json.loads(source_raw), archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != season['sha256']:
        raise ValueError('Archived goalie source failed its checksum.')
    with service.ledger() as connection:
        connection.execute('BEGIN IMMEDIATE'); observed = datetime.now(timezone.utc)
        if (not 5 < (start-observed).total_seconds()/60 <= 15
                or (observed-datetime.fromisoformat(evidence['captured_at'])).total_seconds() > 300):
            return
        connection.execute('INSERT OR IGNORE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,NULL)',
            ('nhl', 'nhl', str(game['game_id']), horizon, observed.isoformat(), start.isoformat(), digest, json.dumps(payload, allow_nan=False)))
        if datetime.now(timezone.utc) >= start:
            connection.rollback()


def progress(service):
    loaded = runtime(service)
    if loaded is None:
        return {'state': 'not_trained'}
    _, report, digest, _, _ = loaded
    trial = report['prospective_trial']
    with service.ledger() as connection:
        records = [dict(row) for row in connection.execute('SELECT * FROM score_horizons '
            'WHERE horizon=? AND protocol_sha256=? ORDER BY start_time,game_id', (trial['horizon'], digest))]
    excluded = [row for row in records if row['actual'] and isinstance(json.loads(row['actual']), dict)]
    cohort = [row for row in records if row not in excluded][:trial['matches']]
    settled = [row for row in cohort if row['actual']]
    result = {'state': 'trained_shadow', 'updated_at': datetime.now(timezone.utc).isoformat(),
              'captured': len(cohort), 'settled': len(settled), 'excluded': len(excluded), 'target_games': trial['matches'],
              'data_cutoff': report['data_cutoff'], 'starter_report_sha256': digest, 'auto_promotion': False,
              'historical_quality_qualified': report['historical_quality_qualified'],
              'note': 'Two frozen models on the same confirmed-starter cohort. The headline forecast is unchanged. '
                      'Historical starter availability was not established; only these newly captured reports are prospective.'}
    if settled:
        actual = np.asarray([json.loads(row['actual']) for row in settled])
        forecasts = {key: np.asarray([json.loads(row['payload'])[field] for row in settled])
                     for key, field in (('incumbent', 'reference_expected'), ('starter_aware', 'expected'))}
        result['interim_metrics'] = {key: scorecard(actual, rates) for key, rates in forecasts.items()}
        if len(settled) == trial['matches']:
            days = np.array([json.loads(row['payload'])['feature_date'] for row in settled], dtype='datetime64[D]')
            selected, scores, uncertainty = choose(actual, forecasts, days)
            checks = score_quality(scores['starter_aware'], scores['incumbent'])['checks']
            checks['joint_log_loss'] = scores['starter_aware']['joint_log_loss'] <= scores['incumbent']['joint_log_loss']
            result['state'] = 'fixed_review_ready'
            result['fixed_review'] = {'checks': checks, 'uncertainty': uncertainty,
                'supports_replacement': bool(selected == 'starter_aware' and all(checks.values())
                    and uncertainty['validation_supports_replacement'] and uncertainty['clusters'] >= 8), 'auto_promotion': False}
    atomic_json(result, service.root/'starter-progress.json')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['collect', 'train']); parser.add_argument('--years', type=int, nargs='+', default=list(range(2018, 2027)))
    args = parser.parse_args()
    if args.action == 'collect':
        result = collect([year*10001+1 for year in args.years])
    else:
        from goal_prediction import GoalPrediction
        result = train(GoalPrediction())
    print(json.dumps(result, indent=2))
    if result.get('failed'):
        raise SystemExit(1)
