"""Chronological strength experiments; never activate a model or rewrite saved picks."""
import argparse
from datetime import datetime, timezone
import hashlib
import json

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from NHL import (BASE_STATS, assemble_dataset, build_goalie_features, build_team_features,
                 fit_candidate, load_and_clean, predict_probabilities)
from update_data import atomic_csv, atomic_json, fetch_report, require_columns, current_season
from validate_models import OUTPUT, PROJECT, fold_count, paired_game_interval, scores

LONG_FEATURES = [f'diff_{stat}_{window}' for window in (30, 82) for stat in
                 ('goal_margin', 'shot_margin', 'regulation_points', 'goals', 'goals_against', 'team_save')]
RATING_FEATURES = ['diff_margin_rating_0.05', 'diff_margin_rating_0.1', 'diff_regressed_elo']
REST_FEATURES = ['diff_days_rest', 'home_back_to_back', 'away_back_to_back']
BASE_FEATURES = ['diff_' + stat for stat in BASE_STATS] + [
    'diff_season_win_pct', 'diff_save_pct', 'diff_even_save_pct', 'diff_days_rest', 'diff_elo']
CONFIGURATIONS = {
    'strength': ('logistic', LONG_FEATURES + ['diff_elo'] + REST_FEATURES, None),
    'strength_recent': ('logistic', LONG_FEATURES + ['diff_elo'] + REST_FEATURES, 5),
    'combined': ('logistic', BASE_FEATURES + LONG_FEATURES + REST_FEATURES[1:], None),
    'combined_recent': ('logistic', BASE_FEATURES + LONG_FEATURES + REST_FEATURES[1:], 5),
    'strength_hist': ('hist', LONG_FEATURES + ['diff_elo'] + REST_FEATURES, 5),
    'combined_hist': ('hist', BASE_FEATURES + LONG_FEATURES + REST_FEATURES[1:], 5),
    'rating_only': ('logistic', RATING_FEATURES + REST_FEATURES, None),
    'ratings': ('logistic', BASE_FEATURES + RATING_FEATURES, None),
    'ratings_recent': ('logistic', BASE_FEATURES + RATING_FEATURES, 5),
    'strength_ratings': ('logistic', LONG_FEATURES + RATING_FEATURES + REST_FEATURES, None),
    'all_inputs': ('logistic', BASE_FEATURES + LONG_FEATURES + RATING_FEATURES + REST_FEATURES[1:], None),
}


def official_results(games, teams, fetch=False):
    """Recover missing result types in research only, checking against recorded results."""
    frames = []
    for season in sorted(games.loc[games.season >= 20202021, 'season'].unique()):
        path = OUTPUT / 'summary_cache' / f'{season}.json'
        if not path.is_file():
            if not fetch:
                raise ValueError('Official result cache is missing; run with --fetch-results.')
            atomic_json(fetch_report('team/summary', int(season)), path)
        frame = pd.DataFrame(json.loads(path.read_text()))
        require_columns(frame, ['gameId', 'teamId', 'wins', 'goalsFor', 'winsInRegulation',
                                'winsInShootout'], 'cached summary')
        if frame.duplicated(['gameId', 'teamId']).any():
            raise ValueError('Duplicate cached official result rows.')
        if not frame[['wins', 'winsInRegulation', 'winsInShootout']].isin([0, 1]).all().all():
            raise ValueError('Invalid cached official winner flags.')
        frame['official_settled_in'] = frame.groupby('gameId').winsInRegulation.transform('max').map({1: 'REG', 0: 'OT'})
        frame.loc[frame.groupby('gameId').winsInShootout.transform('max').eq(1), 'official_settled_in'] = 'SO'
        frames.append(frame)
    if not frames:
        return teams.copy()
    official = pd.concat(frames).rename(columns={'gameId': 'game_id', 'teamId': 'team_id'})
    result = teams.merge(official[['game_id', 'team_id', 'wins', 'goalsFor', 'official_settled_in']],
                         on=['game_id', 'team_id'], how='left', validate='one_to_one')
    modern = result[result.game_id.isin(games.loc[games.season >= 20202021, 'game_id'])]
    if (modern.official_settled_in.isna().any() or not modern.won.astype(int).eq(modern.wins).all()
            or not modern.goals.eq(modern.goalsFor).all()):
        raise ValueError('Cached official results do not match the source dataset; refusing to mix versions.')
    result['settled_in'] = result.official_settled_in.fillna(result.settled_in)
    return result[teams.columns]


def strength_inputs(games, teams, goalies, data):
    rows = teams.merge(games[['game_id', 'date_time_GMT', 'season']], on='game_id',
                       validate='many_to_one').sort_values(['team_id', 'date_time_GMT', 'game_id'])
    if (rows.duplicated(['game_id', 'team_id']).any()
            or not rows.groupby('game_id').HoA.agg(lambda roles: sorted(roles) == ['away', 'home']).all()
            or not rows.settled_in.isin(['REG', 'OT', 'SO']).all()):
        raise ValueError('Strength inputs need unique team/game rows and known result types.')
    for stat in ('goals', 'shots'):
        rows[stat + '_against'] = rows.groupby('game_id')[stat].transform('sum') - rows[stat]
    rows['goal_margin'], rows['shot_margin'] = rows.goals - rows.goals_against, rows.shots - rows.shots_against
    rows['regulation_points'] = np.where(rows.settled_in.eq('REG'), rows.won.astype(float), .5)
    goalies = goalies.copy()
    goalies['shots'] = goalies.shots.fillna(goalies[['evenShotsAgainst', 'powerPlayShotsAgainst',
                                                   'shortHandedShotsAgainst']].sum(axis=1, min_count=3))
    pooled = goalies.groupby(['game_id', 'team_id'])[['saves', 'shots']].sum(min_count=1).rename(columns={'shots': 'goalie_shots'})
    rows = rows.join(pooled, on=['game_id', 'team_id'])
    for window in (30, 82):
        for stat in ('goal_margin', 'shot_margin', 'regulation_points', 'goals', 'goals_against'):
            rows[f'{stat}_{window}'] = rows.groupby('team_id')[stat].transform(
                lambda s: s.shift(1).rolling(window, min_periods=3).mean())
        saves = rows.groupby('team_id').saves.transform(lambda s: s.shift(1).rolling(window, min_periods=3).sum())
        shots = rows.groupby('team_id').goalie_shots.transform(lambda s: s.shift(1).rolling(window, min_periods=3).sum())
        rows[f'team_save_{window}'] = saves / shots.where(shots > 0)
    result = data.copy()
    for side in ('home', 'away'):
        prior = rows[rows.HoA.eq(side)].set_index('game_id')
        for name in LONG_FEATURES:
            values = result.game_id.map(prior[name.removeprefix('diff_')])
            result[name] = values if side == 'home' else result[name] - values
        result[side + '_back_to_back'] = result[side + '_days_rest'].le(1.1).astype(int)

    ratings = {rate: {} for rate in (.05, .1)}
    elos, previous, saved = {}, None, []
    for game_id, pair in rows.sort_values(['date_time_GMT', 'game_id']).groupby('game_id', sort=False):
        home, away = pair[pair.HoA.eq('home')].iloc[0], pair[pair.HoA.eq('away')].iloc[0]
        if home.season != previous:
            ratings = {rate: {team: value * .5 for team, value in values.items()} for rate, values in ratings.items()}
            elos = {team: 1500 + (value - 1500) * .75 for team, value in elos.items()}
            previous = home.season
        row = {'game_id': game_id}
        for rate, values in ratings.items():
            h, a = values.get(home.team_id, 0), values.get(away.team_id, 0)
            row[f'diff_margin_rating_{rate}'] = h - a
            change = rate * (np.clip(home.goals - away.goals, -5, 5) - (h - a + .25))
            values[home.team_id], values[away.team_id] = h + change, a - change
        h, a = elos.get(home.team_id, 1500), elos.get(away.team_id, 1500)
        row['diff_regressed_elo'] = h - a
        expected = 1 / (1 + 10 ** (-(h + 35 - a) / 400))
        outcome = float(home.won) if home.settled_in == 'REG' else .5
        change = 20 * (outcome - expected)
        elos[home.team_id], elos[away.team_id] = h + change, a - change
        saved.append(row)
    result = result.merge(pd.DataFrame(saved), on='game_id', validate='one_to_one')
    if not np.isfinite(result[LONG_FEATURES + RATING_FEATURES + REST_FEATURES].to_numpy()).all():
        raise ValueError('Strength inputs are incomplete; never shrink the evaluation sample or fill invalid ratios.')
    return result


def fit(name, train):
    kind, columns, recent = CONFIGURATIONS[name]
    if recent:
        train = train[train.season.isin(sorted(train.season.unique())[-recent:])]
    if kind == 'hist':
        model = HistGradientBoostingClassifier(max_iter=150, max_leaf_nodes=7, min_samples_leaf=80,
            l2_regularization=10, learning_rate=.04, early_stopping=False, random_state=42)
        return model.fit(train[columns], train.home_win), None
    return fit_candidate('logistic_regression', .1, train[columns], train.home_win)


def daily_scores(frame, probability):
    correct = frame.home_win.eq(frame[probability].ge(.5).astype(int))
    days = frame.date_time_GMT.dt.tz_convert('America/New_York').dt.date.astype(str)
    daily = pd.DataFrame({'day': days, 'correct': correct}).groupby('day').correct.agg(['sum', 'count', 'mean'])
    return {'game_days': len(daily), 'days_at_least_70_percent': int(daily['mean'].ge(.7).sum()),
            'fraction_of_days_at_least_70_percent': float(daily['mean'].ge(.7).mean()),
            'worst_daily_accuracy': float(daily['mean'].min()),
            'days': [{'day': day, 'correct': int(row['sum']), 'games': int(row['count']),
                      'accuracy': float(row['mean'])} for day, row in daily.iterrows()]}


def study(folds=6, fetch=False):
    manifest = PROJECT / 'data/active_model.json'
    before = manifest.read_bytes()
    source = (PROJECT / json.loads(before)['data_dir']).resolve()
    if PROJECT not in source.parents:
        raise ValueError('Research data must remain inside the project.')
    source_hashes = {name: hashlib.sha256((source / name).read_bytes()).hexdigest() for name in
                     ('game.csv', 'game_teams_stats.csv', 'game_goalie_stats.csv')}
    games, teams, goalies, _ = load_and_clean(source)
    teams = official_results(games, teams, fetch)
    data = assemble_dataset(games, build_team_features(games, teams), build_goalie_features(games, goalies))
    for stat in BASE_STATS:
        data['diff_' + stat] = data['home_roll_' + stat] - data['away_roll_' + stat]
    for name, column in [('season_win_pct', 'season_win_pct'), ('save_pct', 'roll_save_pct'),
                         ('even_save_pct', 'roll_even_save_pct'), ('days_rest', 'days_rest'), ('elo', 'pregame_elo')]:
        data['diff_' + name] = data['home_' + column] - data['away_' + column]
    data = strength_inputs(games, teams, goalies, data)
    seasons = sorted(data.groupby('season').size().loc[lambda counts: (counts >= 500) & (counts.index < current_season())].index)
    if len(seasons) < folds + 2:
        raise ValueError('Each fold requires earlier training and validation seasons.')
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'configurations': CONFIGURATIONS,
        'source_data_sha256': source_hashes, 'folds': [], 'active_models_unchanged': True,
        'selection': 'Earlier validation log loss only; refit through validation before test. Fixed logistic C=0.1.',
        'note': 'Exploratory revisited historical seasons. No fresh blind test, automatic promotion, or guarantee of 70% daily accuracy.'}
    frames = []
    with threadpool_limits(limits=2):
        for season in seasons[-folds:]:
            validation_season = max(s for s in seasons if s < season)
            train, validation, test = (data[data.season < validation_season],
                data[data.season == validation_season], data[data.season == season])
            if not (train.date_time_GMT.max() < validation.date_time_GMT.min()
                    and validation.date_time_GMT.max() < test.date_time_GMT.min()):
                raise ValueError('Training/validation/test dates overlap.')
            m, s = fit_candidate('logistic_regression', .1, train[BASE_FEATURES], train.home_win)
            losses = {'baseline': scores(validation.home_win, predict_probabilities(m, s, validation[BASE_FEATURES]))['log_loss']}
            refit = data[data.season <= validation_season]
            m, s = fit_candidate('logistic_regression', .1, refit[BASE_FEATURES], refit.home_win)
            probabilities = {'baseline': predict_probabilities(m, s, test[BASE_FEATURES])}
            for name, (_, columns, _) in CONFIGURATIONS.items():
                m, s = fit(name, train)
                losses[name] = scores(validation.home_win, predict_probabilities(m, s, validation[columns]))['log_loss']
                m, s = fit(name, refit)
                probabilities[name] = predict_probabilities(m, s, test[columns])
            selected = min(losses, key=losses.get)
            saved = test[['game_id', 'season', 'date_time_GMT', 'home_win']].copy()
            for name, p in probabilities.items():
                saved[name + '_probability'] = p
            saved['selected_probability'], saved['configuration'] = probabilities[selected], selected
            frames.append(saved)
            report['folds'].append({'test_season': int(season), 'validation_season': int(validation_season),
                'selected_configuration': selected, 'validation_losses': losses,
                'test_candidates': {name: scores(test.home_win, p) for name, p in probabilities.items()}})
            print(f'{season}: earlier validation selected {selected}', flush=True)
    combined = pd.concat(frames, ignore_index=True)
    report['pooled'] = {name: scores(combined.home_win, combined[name + '_probability']) for name in
                         ('baseline', *CONFIGURATIONS, 'selected')}
    report['paired_comparison'] = paired_game_interval(combined, combined.selected_probability, combined.baseline_probability)
    report['daily'] = daily_scores(combined, 'selected_probability')
    report['confidence_subsets'] = []
    for threshold in (.6, .65, .7, .75):
        mask = np.maximum(combined.selected_probability, 1 - combined.selected_probability) >= threshold
        subset = combined[mask]
        if len(subset):
            report['confidence_subsets'].append({'threshold': threshold, 'coverage': float(mask.mean()),
                'metrics': scores(subset.home_win, subset.selected_probability),
                'note': 'Descriptive subset only. Skipped games are not correct picks; no future or daily guarantee.'})
    if manifest.read_bytes() != before:
        raise RuntimeError('Active data changed during research; retry against one source version.')
    atomic_csv(combined, OUTPUT / f'strength_predictions_f{folds}.csv')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folds', type=fold_count, default=6)
    parser.add_argument('--fetch-results', action='store_true', help='Cache official result types missing from older processed data')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    OUTPUT.chmod(0o700)
    report = study(args.folds, args.fetch_results)
    path = OUTPUT / f'strength_report_f{args.folds}.json'
    atomic_json(report, path)
    print(json.dumps({'report': str(path), 'pooled_accuracy': report['pooled']['selected']['accuracy'],
                      'active_models_unchanged': True}), flush=True)
