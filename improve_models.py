"""Private pregame diagnostics and validation-only selection; never activate a model.

All configurations are declared below. Revisited historical seasons are exploratory,
not a new blind test. Only genuinely saved future picks provide prospective evidence.
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from NHL import (BASE_STATS, ELO_HOME_ADVANTAGE, assemble_dataset, build_goalie_features,
                 build_team_features, fit_candidate, load_and_clean, predict_probabilities)
from update_data import atomic_csv, atomic_json, current_season
from validate_models import PROJECT, OUTPUT, fold_count, paired_game_interval, scores, prospective_study


CONFIGURATIONS = {
    'all_history': (None, ()),
    'recent_five_seasons': (5, ()),
    'recent_no_turnovers': (5, ('diff_giveaways', 'diff_takeaways')),
    'recent_no_goalie_proxy': (5, ('diff_save_pct', 'diff_even_save_pct')),
    'all_history_extended': (None, ()),
    'recent_five_extended': (5, ()),
}
ADVANCED_FEATURES = ['diff_recent_goals', 'diff_recent_shots', 'diff_recent_wins',
                     'diff_goals_against', 'diff_shots_against']


def advanced_inputs(games, teams, data):
    """Defence and five-game form from prior games only, never the target result."""
    if teams.duplicated(['game_id', 'team_id']).any():
        raise ValueError('Extended inputs require unique team/game rows.')
    rows = teams.merge(games[['game_id', 'date_time_GMT']],
        on='game_id', validate='many_to_one').sort_values(['team_id', 'date_time_GMT', 'game_id'])
    # Use team goals for both sides; final game scores may include a shootout bonus.
    rows['goals_against'] = rows.groupby('game_id')['goals'].transform(lambda x: x.sum(min_count=2)) - rows['goals']
    totals = rows.groupby('game_id')['shots'].transform(lambda x: x.sum(min_count=2))
    rows['shots_against'] = totals - rows['shots']
    rows['prior_win'] = rows['won'].map({True: 1, False: 0, 1: 1, 0: 0, 'TRUE': 1,
                                      'FALSE': 0, 'True': 1, 'False': 0})
    for name, source, window in [('recent_goals', 'goals', 5), ('recent_shots', 'shots', 5),
                                  ('recent_wins', 'prior_win', 5), ('goals_against', 'goals_against', 10),
                                  ('shots_against', 'shots_against', 10)]:
        rows['prior_' + name] = rows.groupby('team_id')[source].transform(
            lambda x: x.shift(1).rolling(window, min_periods=3).mean())
    result = data.copy()
    for side in ('home', 'away'):
        prior = rows[rows['HoA'] == side].set_index('game_id')
        for name in ADVANCED_FEATURES:
            column = name.removeprefix('diff_')
            values = result['game_id'].map(prior['prior_' + column])
            result[name] = values if side == 'home' else result[name] - values
    if result[ADVANCED_FEATURES].isna().any().any():
        raise ValueError('Extended history is incomplete; do not change the evaluation sample.')
    return result


def select_configuration(validation_losses):
    if not validation_losses or not all(np.isfinite(value) for value in validation_losses.values()):
        raise ValueError('Configuration selection requires finite earlier-validation losses.')
    return min(validation_losses, key=validation_losses.get)


def selected_training(train, features, name):
    seasons, excluded = CONFIGURATIONS[name]
    if not name.endswith('_extended'):
        excluded = (*excluded, *ADVANCED_FEATURES)
    eligible = sorted(train['season'].unique())
    chosen = train if seasons is None else train[train['season'].isin(eligible[-seasons:])]
    if len(chosen) < 500:
        raise ValueError('Not enough earlier completed games for a declared candidate.')
    return chosen, [column for column in features if column not in excluded]


def diagnostic_groups(frame):
    """Small private error slices; descriptive, not extra model-selection targets."""
    report = {'confidence': {}, 'team': {}, 'rest': {}}
    confidence = np.maximum(frame['selected_probability'], 1 - frame['selected_probability'])
    for low, high in ((.5, .6), (.6, .7), (.7, 1.01)):
        subset = frame[(confidence >= low) & (confidence < high)]
        if len(subset):
            report['confidence'][f'{low:.1f}-{min(high, 1):.1f}'] = scores(subset['home_win'], subset['selected_probability'])
    for team in sorted(set(frame['home_team_id']) | set(frame['away_team_id'])):
        subset = frame[frame['home_team_id'].eq(team) | frame['away_team_id'].eq(team)]
        if len(subset) >= 30:
            report['team'][str(int(team))] = scores(subset['home_win'], subset['selected_probability'])
    for name, mask in {'either_back_to_back': frame[['home_days_rest', 'away_days_rest']].min(axis=1) <= 1.1,
                       'both_rested': frame[['home_days_rest', 'away_days_rest']].min(axis=1) > 1.1}.items():
        subset = frame[mask]
        if len(subset):
            report['rest'][name] = scores(subset['home_win'], subset['selected_probability'])
    return report


def study(folds=6, advanced=False):
    reference = json.loads((PROJECT / 'data/active_model.json').read_text())
    directory = (PROJECT / reference['data_dir']).resolve()
    if PROJECT not in directory.parents:
        raise ValueError('Evaluation data must remain inside the project.')
    games, teams, goalies, _ = load_and_clean(directory)
    data = assemble_dataset(games, build_team_features(games, teams), build_goalie_features(games, goalies))
    if advanced:
        data = advanced_inputs(games, teams, data)
    configurations = {name: value for name, value in CONFIGURATIONS.items()
                      if advanced or not name.endswith('_extended')}
    for stat in BASE_STATS:
        data['diff_' + stat] = data['home_roll_' + stat] - data['away_roll_' + stat]
    for name, column in [('season_win_pct', 'season_win_pct'), ('save_pct', 'roll_save_pct'),
                         ('even_save_pct', 'roll_even_save_pct'), ('days_rest', 'days_rest'), ('elo', 'pregame_elo')]:
        data['diff_' + name] = data['home_' + column] - data['away_' + column]
    features = [column for column in data if column.startswith('diff_')]
    seasons = sorted(data.groupby('season').size().loc[lambda counts: (counts >= 500) & (counts.index < current_season())].index)
    if len(seasons) < folds + 2:
        raise ValueError('Each test needs earlier training and validation seasons.')
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'configurations': configurations,
              'selection': 'Lowest probability log loss on the preceding validation season only; fixed logistic C=0.1.',
              'folds': [], 'active_models_unchanged': True,
              'note': 'Exploratory revisited historical folds, not a fresh blind test or deployment approval. No claims of guaranteed accuracy.'}
    predictions = []
    for season in seasons[-folds:]:
        validation_season = max(value for value in seasons if value < season)
        train = data[data['season'] < validation_season]
        validation = data[data['season'] == validation_season]
        test = data[data['season'] == season]
        if not (train['date_time_GMT'].max() < validation['date_time_GMT'].min() < test['date_time_GMT'].min()
                and validation['date_time_GMT'].max() < test['date_time_GMT'].min()):
            raise ValueError('Training, validation and test dates must be strictly separated.')
        probabilities, losses, counts = {}, {}, {}
        for name in configurations:
            selected, columns = selected_training(train, features, name)
            model, scaler = fit_candidate('logistic_regression', .1, selected[columns], selected['home_win'])
            earlier_p = predict_probabilities(model, scaler, validation[columns])
            losses[name] = scores(validation['home_win'], earlier_p)['log_loss']
            counts[name] = len(selected)
            probabilities[name] = predict_probabilities(model, scaler, test[columns])
        # Test losses/outcomes are deliberately not accepted by the selector.
        winner = select_configuration(losses)
        elo = 1 / (1 + 10 ** (-(test['diff_elo'] + ELO_HOME_ADVANTAGE) / 400))
        prior = np.full(len(test), train['home_win'].mean())
        saved = test[['game_id', 'season', 'date_time_GMT', 'home_team_id', 'away_team_id', 'home_win',
                      'home_days_rest', 'away_days_rest']].copy()
        for name, values in probabilities.items():
            saved[name + '_probability'] = values
        saved['selected_probability'] = probabilities[winner]
        saved['selected_configuration'] = winner
        predictions.append(saved)
        report['folds'].append({'test_season': int(season), 'validation_season': int(validation_season),
            'test_games': len(test), 'training_games': counts, 'validation_losses': losses,
            'selected_configuration': winner,
            'test_candidates': {name: scores(test['home_win'], p) for name, p in probabilities.items()},
            'selected': scores(test['home_win'], probabilities[winner]),
            'home_prior_baseline': scores(test['home_win'], prior), 'elo_baseline': scores(test['home_win'], elo),
            'paired_all_history_comparison': paired_game_interval(test, probabilities[winner], probabilities['all_history']),
            'paired_elo_comparison': paired_game_interval(test, probabilities[winner], elo)})
        print(f'Pregame comparison {season}: selected {winner} using earlier validation only', flush=True)
    combined = pd.concat(predictions, ignore_index=True)
    report['pooled_selected'] = scores(combined['home_win'], combined['selected_probability'])
    report['pooled_all_history'] = scores(combined['home_win'], combined['all_history_probability'])
    report['pooled_paired_comparison'] = paired_game_interval(combined, combined['selected_probability'], combined['all_history_probability'])
    latest = combined[combined['season'] == combined['season'].max()]
    report['latest_season_diagnostics'] = diagnostic_groups(latest)
    report['team_stat_season_means'] = (teams.merge(games[['game_id', 'season']], on='game_id')
        .groupby('season')[['giveaways', 'takeaways', 'shots', 'hits']].mean().tail(7).to_dict(orient='index'))
    report['prospective'] = prospective_study()
    suffix = '_advanced' if advanced else ''
    atomic_csv(combined, OUTPUT / f'pregame_comparison_predictions_f{folds}{suffix}.csv')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folds', type=fold_count, default=6)
    parser.add_argument('--advanced', action='store_true', help='Test prior-game defensive and five-game form inputs; preserve original reports')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    OUTPUT.chmod(0o700)
    paths = [PROJECT / 'data/active_model.json', PROJECT / 'data/live/active.json']
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    report = study(args.folds, args.advanced)
    if before != {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}:
        raise RuntimeError('Active releases changed during evaluation; do not mix versions.')
    report['source_active_manifests'] = before
    suffix = '_advanced' if args.advanced else ''
    path = OUTPUT / f'pregame_comparison_report_f{args.folds}{suffix}.json'
    atomic_json(report, path)
    print(json.dumps({'report': str(path), 'active_models_unchanged': True}), flush=True)


if __name__ == '__main__':
    main()
