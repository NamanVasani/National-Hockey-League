"""Prepare the requested unqualified NHL pair for review; never enable serving."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from sklearn.base import clone
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, score_day, score_features
from goal_prediction import GoalPrediction, baseline, estimate
from research_goal_prediction import candidates
from research_nhl_combined import combined_decision
from update_data import PROJECT_DIR, atomic_json, fetch_scores


def main():
    now = datetime.now(timezone.utc)
    local = ZoneInfo('Asia/Kolkata')
    tomorrow = now.astimezone(local).date() + timedelta(days=1)
    first = datetime.combine(tomorrow, datetime.min.time(), local)
    last = first + timedelta(days=1)
    days = sorted({first.astimezone(ZoneInfo('America/New_York')).date(),
                   (last-timedelta(seconds=1)).astimezone(ZoneInfo('America/New_York')).date()})
    fixtures = {}
    for day in days:
        for game in fetch_scores(day, timeout=20):
            start = datetime.fromisoformat(game['startTimeUTC'].replace('Z', '+00:00'))
            if (first <= start < last and start > now and game['gameState'] in ('FUT', 'PRE')
                    and game.get('gameScheduleState', 'OK') == 'OK'):
                fixtures[str(game['id'])] = game
    if not fixtures:
        raise ValueError('No fresh confirmed upcoming NHL fixtures found for tomorrow in IST.')
    source_model, report, history, features = GoalPrediction().load('nhl', 'nhl')
    cutoff = min(score_day({'start_time_utc': g['startTimeUTC']}, 'nhl') for g in fixtures.values())
    assert report['data_cutoff'] < cutoff.isoformat()
    x, actual, games, _ = score_features(history, 'nhl')
    days = np.array([score_day(g, 'nhl').isoformat() for g in games], dtype='datetime64[D]')
    supported = (x[:, 3] >= MIN_SAMPLES) & (x[:, 7] >= MIN_SAMPLES) & (days < np.datetime64(cutoff))
    assert supported.sum() >= 100
    template, columns, window, half_life = candidates(source_model['pregame'])['poisson_two_year_half_life']
    assert window is None and half_life == 730
    model = clone(template)
    weights = .5 ** ((np.datetime64(cutoff)-days[supported]).astype(int)/half_life)
    with threadpool_limits(limits=1):
        model.fit(x[supported][:, columns], actual[supported], **{model.steps[-1][0]+'__sample_weight': weights})
    output = PROJECT_DIR / 'data/evaluations' / ('nhl-selected-pair-preview-'+now.strftime('%Y%m%dT%H%M%S'))
    output.mkdir(mode=0o700)
    joblib.dump({'weighted_poisson': model, 'columns': columns, 'baseline_weight': .5,
                 'poisson_weight': .5, 'history_source_release': report['version']}, output/'model.joblib')
    rows = []
    for game in sorted(fixtures.values(), key=lambda g: g['startTimeUTC']):
        start = datetime.fromisoformat(game['startTimeUTC'].replace('Z', '+00:00'))
        fixture = {'home': game['homeTeam']['abbrev'], 'away': game['awayTeam']['abbrev'],
                   'start_time_utc': game['startTimeUTC'], 'season': game['season'],
                   'neutral': game.get('neutralSite'), 'venue_utc_offset': np.nan}
        values, samples = features(fixture)
        assert min(samples.values()) >= MIN_SAMPLES
        values = np.asarray([values])
        with threadpool_limits(limits=1):
            rates = (.5*baseline(values)+.5*estimate(model, values[:, columns]))[0]
        assert np.isfinite(rates).all() and (rates >= 0).all()
        score = combined_decision(rates)
        assert score[0] != score[1] and min(score) >= 0
        rows.append({'game_id': game['id'], 'home': fixture['home'], 'away': fixture['away'],
                     'start_ist': start.astimezone(local).isoformat(), 'start_time_utc': game['startTimeUTC'],
                     'home_goals': score[0], 'away_goals': score[1], 'rates': rates.tolist(),
                     'five_hour_deadline_ist': (start-timedelta(hours=5)).astimezone(local).isoformat(),
                     'preview_only': True, 'counts_as_five_hour_prediction': False})
    result = {'prepared_at': now.isoformat(), 'target_date_ist': str(tomorrow),
              'model': 'Recent attack/defence + weighted Poisson, equal weights',
              'history_source_release': report['version'], 'data_cutoff': report['data_cutoff'],
              'training_games': int(supported.sum()), 'qualified': False, 'activated': False,
              'failed_guards': ['mae', 'exact_match_accuracy'],
              'model_sha256': hashlib.sha256((output/'model.joblib').read_bytes()).hexdigest(),
              'fixtures': rows, 'note': 'Offline review preview only. No serving pointer, protocol or prediction ledger modified.'}
    atomic_json(result, output/'preview.json')
    print(json.dumps({'output': str(output), **result}, indent=2))


if __name__ == '__main__':
    main()
