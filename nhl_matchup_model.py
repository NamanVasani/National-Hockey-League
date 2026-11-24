"""Isolated dynamic attack/defence count-model experiments; no production activation."""
from datetime import datetime, timezone
import argparse
import hashlib
from io import BytesIO
from collections import defaultdict, deque
from itertools import groupby
import json

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from threadpoolctl import threadpool_limits

from check_goal_predictions import CACHE, official_results
from goal_features import FEATURE_NAMES, MIN_SAMPLES, score_day, score_features
from goal_prediction import GoalPrediction, eligible
from research_goal_prediction import candidates, fit_predict
from research_nhl_joint import joint_scorecard, reference_scorecard, regulation_targets
from research_nhl_joint import point_scores, probabilities as regulation_probabilities
from goal_features import final_scores
from goal_performance import nhl_joint_probabilities
from update_data import PROJECT_DIR, atomic_json, current_season

OUTPUT = PROJECT_DIR / 'data/evaluations/nhl_matchup_research.json'
NUMERIC = ['is_home', 'goals_for', 'goals_against', 'opponent_goals_for', 'opponent_goals_against',
           'weighted_for', 'weighted_against', 'opponent_weighted_for', 'opponent_weighted_against',
           'shots_for', 'shots_against', 'opponent_shots_for', 'opponent_shots_against',
           'save_rate', 'opponent_save_rate', 'power_play', 'opponent_penalty_concession_rate',
           'rest', 'opponent_rest', 'workload', 'opponent_workload', 'elo_difference', 'league_goals', 'year']
XG_NAMES = ['xg_for', 'xg_against', 'finishing_above_xg', 'goals_saved_above_xg']


def prior_xg(games, frame):
    required = ['game_id', 'side', 'xg_for', 'xg_against', 'regulation_goals_for', 'regulation_goals_against']
    if not set(required).issubset(frame) or frame.duplicated(['game_id', 'side']).any():
        raise ValueError('Shot quality needs unique game/side rows with verified regulation totals.')
    if not np.isfinite(frame[required[2:]].to_numpy(dtype=float)).all() or (frame[required[2:]] < 0).any().any():
        raise ValueError('Shot-quality totals must be finite and non-negative.')
    if not frame.side.isin(['home', 'away']).all() or not frame.groupby('game_id').side.nunique().eq(2).all():
        raise ValueError('Shot quality needs both verified sides of every included game.')
    lookup = {(str(row.game_id), row.side): row for row in frame.itertuples()}
    forms = defaultdict(lambda: deque(maxlen=35))
    result = np.full((len(games), 2, len(XG_NAMES)), np.nan)
    ordered = sorted(enumerate(games), key=lambda item: score_day(item[1], 'nhl'))
    for _, batch in groupby(ordered, key=lambda item: score_day(item[1], 'nhl')):
        batch = list(batch)
        for index, game in batch:
            for position, side in enumerate(('home', 'away')):
                form = [row for row in forms[str(game[side])] if row is not None]
                if len(form) >= MIN_SAMPLES:
                    result[index, position] = np.mean(form, axis=0)
        for _, game in batch:
            for side in ('home', 'away'):
                row = lookup.get((str(game['game_id']), side))
                value = None if row is None else [row.xg_for, row.xg_against,
                    row.regulation_goals_for - row.xg_for, row.xg_against - row.regulation_goals_against]
                forms[str(game[side])].append(value)
    return result


def matchup_rows(games, values, xg=None):
    if len(games) != len(values) or values.shape[1] != len(FEATURE_NAMES):
        raise ValueError('Matchup features must align with the historical matches.')
    index = {name: i for i, name in enumerate(FEATURE_NAMES)}
    rows = []
    for game, vector in zip(games, values):
        for own, other in (('home', 'away'), ('away', 'home')):
            def feature(name, side=own):
                return vector[index[side + '_' + name]]
            numeric = [int(own == 'home'), feature('goals_for'), feature('goals_against'),
                feature('goals_for', other), feature('goals_against', other),
                feature('weighted_goals_for'), feature('weighted_goals_against'),
                feature('weighted_goals_for', other), feature('weighted_goals_against', other),
                feature('shots_for'), feature('shots_against'), feature('shots_for', other), feature('shots_against', other),
                feature('save_rate'), feature('save_rate', other), feature('power_play_rate'),
                feature('opponent_power_play_rate', other), feature('rest_days'), feature('rest_days', other),
                feature('games_last_7_days'), feature('games_last_7_days', other),
                vector[index['elo_difference']] * (1 if own == 'home' else -1),
                vector[index['league_goals']], vector[index['season_year']]]
            rows.append([str(game[own]), str(game[other]), *numeric])
    result = pd.DataFrame(rows, columns=['attack_team', 'defence_team', *NUMERIC])
    if xg is not None:
        for column, name in enumerate(XG_NAMES):
            result[name] = xg[:, :, column].ravel()
            result['opponent_' + name] = xg[:, ::-1, column].ravel()
    return result


def fit_matchup(rows, targets, days, training, testing, alpha):
    if not training.any() or not testing.any() or days[training].max() >= days[testing].min():
        raise ValueError('All fitted matches must precede the forecast period.')
    cutoff = days[testing].min()
    training = training & ((cutoff - days).astype(int) <= 1096)
    if training.sum() < 100:
        raise ValueError('Need 100 prior supported matches in the three-year training window.')
    transform = ColumnTransformer([
        ('teams', OneHotEncoder(handle_unknown='ignore'), ['attack_team', 'defence_team']),
        ('context', make_pipeline(SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True),
                                  StandardScaler()), [name for name in rows.columns if name not in ('attack_team', 'defence_team')])])
    model = make_pipeline(transform, PoissonRegressor(alpha=alpha, max_iter=1000, tol=1e-6))
    weights = np.repeat(.5 ** ((cutoff - days[training]).astype(int) / 180), 2)
    model.fit(rows.loc[np.repeat(training, 2)], targets[training].ravel(), poissonregressor__sample_weight=weights)
    predicted = model.predict(rows.loc[np.repeat(testing, 2)]).reshape(-1, 2)
    if not np.isfinite(predicted).all() or (predicted < 0).any():
        raise ValueError('The matchup model produced invalid rates.')
    return predicted


def official_targets(games, actual):
    outcomes = {}
    for season in sorted({game['season'] for game in games}):
        cached = json.loads((CACHE / f'{season}.json').read_text())
        outcomes.update(official_results(cached['rows'], season))
    return regulation_targets(games, actual, outcomes)


def evaluate(games, incumbent, xg_frame=None):
    values, actual, games, _ = score_features(eligible(games), 'nhl')
    rows = matchup_rows(games, values)
    regulation = official_targets(games, actual)
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    seasons = np.array([game['season'] for game in games])
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    complete = sorted(season for season in set(seasons[supported]) if season < current_season())
    if len(complete) < 4:
        raise ValueError('Need four completed supported seasons.')
    validation_seasons, test_season = complete[-4:-1], complete[-1]
    specs = {'final_alpha_001': ('final', .01), 'final_alpha_0001': ('final', .001),
             'regulation_alpha_001': ('regulation', .01), 'regulation_alpha_0001': ('regulation', .001)}
    xg = prior_xg(games, xg_frame) if xg_frame is not None else None
    xg_coverage = {}
    if xg is not None:
        for season in [*validation_seasons, test_season]:
            mask = supported & (seasons == season)
            fraction = float(np.isfinite(xg[mask]).all(axis=(1, 2)).mean())
            xg_coverage[str(season)] = fraction
            if fraction < .95:
                raise ValueError('Need at least 95% supported prior-xG coverage in each evaluated season.')
    enriched = matchup_rows(games, values, xg) if xg is not None else None
    if xg is not None:
        specs.update(final_xg=('final', .01), regulation_xg=('regulation', .01),
                     ridge_xg=('final', None), poisson_xg=('final', None))
    predictions = {name: [] for name in ('incumbent', *specs)}
    observed, folds, validation_days = [], [], []
    reference_spec = candidates(incumbent)['incumbent']
    def forecast(name, training, testing):
        kind, alpha = specs[name]
        if name in ('ridge_xg', 'poisson_xg'):
            template = reference_spec[0] if name == 'ridge_xg' else candidates(incumbent)['poisson'][0]
            augmented = np.column_stack((values, xg.reshape(len(games), -1)))
            return fit_predict((template, np.arange(augmented.shape[1]), None, None), augmented,
                               actual, days, training, testing)
        return fit_matchup(enriched if name.endswith('_xg') else rows,
                           regulation if kind == 'regulation' else actual, days, training, testing, alpha)
    with threadpool_limits(limits=1):
        for season in validation_seasons:
            training, testing = supported & (seasons < season), supported & (seasons == season)
            observed.append(actual[testing])
            validation_days.append(days[testing])
            predictions['incumbent'].append(fit_predict(reference_spec, values, actual, days, training, testing))
            for name, (kind, alpha) in specs.items():
                predictions[name].append(forecast(name, training, testing))
            folds.append({'season': int(season), 'validation_games': int(testing.sum())})
        targets = np.concatenate(observed)
        predictions = {name: np.concatenate(parts) for name, parts in predictions.items()}
        reports = {'incumbent': reference_scorecard(targets, predictions['incumbent'])}
        for name, (kind, _) in specs.items():
            reports[name] = (joint_scorecard if kind == 'regulation' else reference_scorecard)(targets, predictions[name])
        reference = reports['incumbent']
        guards = {name: {key: report[key] <= reference[key] for key in
                        ('mae', 'poisson_deviance', 'five_plus_brier', 'joint_log_loss')}
                  | {'exact_match_accuracy': report['exact_match_accuracy'] >= reference['exact_match_accuracy']}
                  for name, report in reports.items() if name != 'incumbent'}
        # Paired calendar weeks keep contemporaneous fixtures together; adjust for this candidate family.
        group_days = np.concatenate(validation_days).astype(int) // 7
        groups, inverse = np.unique(group_days, return_inverse=True)
        counts = np.bincount(inverse)
        rng = np.random.default_rng(42)
        samples = rng.integers(len(groups), size=(2000, len(groups)))
        reference_correct = (final_scores(predictions['incumbent'], 'nhl') == targets).all(axis=1).astype(int)
        reference_loss = -np.log(np.maximum(nhl_joint_probabilities(predictions['incumbent'], targets), np.finfo(float).tiny))
        uncertainty = {}
        alpha = .05 / len(specs)
        for name, (kind, _) in specs.items():
            rates = predictions[name]
            points = point_scores(rates) if kind == 'regulation' else final_scores(rates, 'nhl')
            probability = (regulation_probabilities if kind == 'regulation' else nhl_joint_probabilities)(rates, targets)
            differences = {'exact_accuracy_gain': (points == targets).all(axis=1).astype(int) - reference_correct,
                           'joint_log_loss_improvement': reference_loss + np.log(np.maximum(probability, np.finfo(float).tiny))}
            intervals = {}
            for metric, difference in differences.items():
                total = np.bincount(inverse, weights=difference)
                bootstrap = total[samples].sum(axis=1) / counts[samples].sum(axis=1)
                intervals[metric] = {'mean': float(difference.mean()),
                    'family_adjusted_interval': np.quantile(bootstrap, [alpha / 2, 1 - alpha / 2]).tolist()}
            uncertainty[name] = intervals
        qualified = ['incumbent', *(name for name, checks in guards.items() if all(checks.values())
                     and all(item['family_adjusted_interval'][0] > 0 for item in uncertainty[name].values()))]
        selected = min(qualified, key=lambda name: (reports[name]['joint_log_loss'], -reports[name]['exact_match_accuracy'], name))
        # Selection is frozen before the later test is scored.
        training, testing = supported & (seasons < test_season), supported & (seasons == test_season)
        test = {'incumbent': reference_scorecard(actual[testing], fit_predict(reference_spec, values, actual, days, training, testing))}
        if selected != 'incumbent':
            kind, alpha = specs[selected]
            rates = forecast(selected, training, testing)
            test[selected] = (joint_scorecard if kind == 'regulation' else reference_scorecard)(actual[testing], rates)
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'declared_candidates': specs,
            'training_window_days': 1096, 'weight_half_life_days': 180, 'features': ['attack_team', 'defence_team', *NUMERIC],
            'prior_xg_coverage': xg_coverage, 'xg_feature_names': XG_NAMES if xg is not None else [],
            'folds': folds, 'validation': reports, 'validation_checks': guards, 'selected': selected,
            'paired_uncertainty': uncertainty, 'uncertainty_weeks': len(groups), 'bootstrap_repetitions': 2000,
            'test_season': int(test_season), 'test': test, 'test_used_for_selection': False, 'activated': False,
            'note': 'Revisited historical research. Candidate-team effects are regularized, with recent training weights. '
                    'Shot-quality inputs, when supplied, use only prior league days. No confirmed starters are invented. '
                    'Calendar-week candidate-family intervals are exploratory; historical periods have been revisited. '
                    'A selected candidate still needs a separate prospective protocol before promotion.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-xg', action='store_true', help='Evaluate the verified forward-trained shot-quality features.')
    parser.add_argument('--forward-xg', action='store_true', help='Use annually updated shot models fitted on earlier seasons.')
    args = parser.parse_args()
    service = GoalPrediction()
    manifest = service.directory('nhl', 'nhl') / 'active.json'
    before = manifest.read_bytes()
    model, metadata, history, _ = service.load('nhl', 'nhl')
    xg_frame, provenance = None, None
    if args.with_xg or args.forward_xg:
        from nhl_shot_quality import ROOT
        suffix = '-forward' if args.forward_xg else ''
        source = ROOT / f'team-xg{suffix}.csv'
        source_report = json.loads((ROOT / 'shot-model-report.json').read_text())
        raw_features = source.read_bytes()
        xg_frame = pd.read_csv(BytesIO(raw_features), dtype={'game_id': str})
        aggregation = json.loads((ROOT / f'aggregation{suffix}.json').read_text())
        versions = aggregation.get('model_versions') or {str(season): source_report for season in xg_frame.season.unique()}
        for season, frame in xg_frame.groupby('season'):
            version = versions[str(season)]
            if set(frame.shot_model_sha256) != {version['artifact_sha256']} or season <= version['trained_through_season']:
                raise ValueError('Shot-quality models must match their features and precede their feature seasons.')
        provenance = {'feature_sha256': hashlib.sha256(raw_features).hexdigest(),
                      'initial_shot_model_sha256': source_report['artifact_sha256'],
                      'model_versions_by_feature_season': versions,
                      'aggregation': aggregation}
    result = evaluate(history, model['pregame'] if isinstance(model, dict) else model, xg_frame)
    result['xg_provenance'] = provenance
    result.update(source_release=metadata['version'], history_sha256=metadata['history_sha256'])
    if manifest.read_bytes() != before:
        raise RuntimeError('Active release changed during matchup research.')
    atomic_json(result, OUTPUT)
    print(json.dumps({'report': str(OUTPUT), 'selected': result['selected'], 'validation': result['validation'],
                      'checks': result['validation_checks'], 'test': result['test']}, indent=2))


if __name__ == '__main__':
    main()
