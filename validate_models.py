"""Private chronological research backtests; never replace an active model or frozen pick."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score

from NHL import (BASE_STATS, ELO_HOME_ADVANTAGE, assemble_dataset, build_goalie_features,
                 build_team_features, fit_candidate, load_and_clean, predict_probabilities)
import live_model
from update_data import atomic_csv, atomic_json, fetch_json, fetch_season_games, WEB_API_BASE, current_season

PROJECT = Path(__file__).resolve().parent
OUTPUT = PROJECT / 'data' / 'evaluations'


def paired_game_interval(frame, candidate, baseline, draws=1000):
    """Resample whole matches, not correlated snapshots, for a paired loss comparison."""
    labels = frame['home_win'].to_numpy()
    losses = []
    for values in (candidate, baseline):
        p = np.clip(np.asarray(values), 1e-15, 1 - 1e-15)
        if len(p) != len(labels) or not np.isfinite(p).all():
            raise ValueError('Invalid paired evaluation probabilities.')
        losses.append(-(labels * np.log(p) + (1 - labels) * np.log1p(-p)))
    differences = pd.Series(losses[1] - losses[0]).groupby(frame['game_id'].to_numpy()).mean().to_numpy()
    if not len(differences):
        raise ValueError('No games for the paired comparison.')
    random = np.random.default_rng(42)
    estimates = differences[random.integers(0, len(differences), size=(draws, len(differences)))].mean(axis=1)
    return {'games': len(differences), 'baseline_minus_candidate_log_loss': float(differences.mean()),
            'bootstrap_95_percent_interval': list(map(float, np.quantile(estimates, [.025, .975]))),
            'note': 'Positive favors candidate. Whole-game bootstrap, not a guarantee of future performance.'}


def prospective_study(database=None):
    """Read frozen pregame picks only; never create accounts, picks or final labels."""
    database = Path(database or PROJECT / 'data' / 'iceedge.sqlite3')
    if not database.is_file():
        return {'scored_games': 0, 'note': 'No prospective prediction database is available yet.'}
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as connection:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(prediction_snapshots)')}
        version = 'model_sha256' if 'model_sha256' in columns else 'NULL AS model_sha256'
        excluded = 'excluded_from_performance' if 'excluded_from_performance' in columns else '0 AS excluded_from_performance'
        frame = pd.read_sql_query(f'''SELECT game_id, game_date, home, away, home_probability,
            predicted_winner, actual_winner, captured_at, captured_state, {version}, {excluded} FROM prediction_snapshots''', connection)
        has_live = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_estimates'").fetchone()
        live = (pd.read_sql_query('SELECT game_id, home_probability, home_win, model_sha256 FROM live_estimates', connection)
                if has_live else pd.DataFrame(columns=['game_id', 'home_probability', 'home_win', 'model_sha256']))
        has_reference = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_predictions'").fetchone()
        references = (pd.read_sql_query('SELECT * FROM reference_predictions', connection) if has_reference
                      else pd.DataFrame(columns=['game_id', 'protocol', 'home_probability']))
    eligible = frame[(frame['captured_state'] == 'FUT') & frame['excluded_from_performance'].eq(0) &
                     (frame['actual_winner'].eq(frame['home']) | frame['actual_winner'].eq(frame['away']))].copy()
    report = {'saved_games': len(frame), 'scored_games': len(eligible),
              'excluded_not_pregame': int(frame['captured_state'].ne('FUT').sum()),
              'excluded_from_performance': int(frame['excluded_from_performance'].ne(0).sum()),
              'pending_games': int(frame['actual_winner'].isna().sum()),
              'scored_games_without_model_version': int(eligible['model_sha256'].isna().sum()),
              'by_model': [],
              'note': 'Recorded unplayed-game picks only; no historical predictions reconstructed. Small samples are not validated accuracy claims. This is pregame evaluation, not prospective live-state evaluation.'}
    if len(eligible):
        report['metrics'] = scores(eligible['actual_winner'].eq(eligible['home']).astype(int), eligible['home_probability'])
        report['first_game_day'], report['last_game_day'] = str(eligible['game_date'].min()), str(eligible['game_date'].max())
        for checksum, games in eligible.groupby('model_sha256', sort=True):
            entry = {'model_sha256': checksum, 'scored_games': len(games),
                'metrics': scores(games['actual_winner'].eq(games['home']).astype(int), games['home_probability']),
                'reference_comparisons': []}
            paired = games.merge(references.rename(columns={'home_probability': 'reference_probability'}),
                                 on='game_id', how='inner', validate='one_to_one')
            paired['home_win'] = paired['actual_winner'].eq(paired['home']).astype(int)
            for protocol, sample in paired.groupby('protocol'):
                entry['reference_comparisons'].append({'protocol': protocol,
                    **paired_game_interval(sample, sample.home_probability, sample.reference_probability)})
            report['by_model'].append(entry)
    report['reference_predictions_saved'] = len(references)
    completed_live = live.dropna(subset=['home_win']).copy()
    report['live_states'] = {'saved_states': len(live), 'scored_states': len(completed_live),
        'scored_games': int(completed_live['game_id'].nunique()),
        'note': 'First genuine observation per five-minute bucket; predictions remain frozen. Labels arrive only after final results. No historical live forecasts are reconstructed.'}
    if len(completed_live):
        report['live_states']['model_versions'] = sorted(completed_live['model_sha256'].unique())
        report['live_states']['metrics'] = scores(completed_live['home_win'], completed_live['home_probability'], live_model.weights(completed_live))
    return report


def write_prospective_report(database=None, output=None):
    """Refresh private monitoring after final results; never modify saved picks."""
    path = Path(output or OUTPUT / 'prospective_report.json')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    report = {'created_at': datetime.now(timezone.utc).isoformat(),
              'prospective': prospective_study(database)}
    atomic_json(report, path)
    path.chmod(0o600)
    return report


def sample_count(value):
    count = int(value)
    if not 20 <= count <= 1500:
        raise argparse.ArgumentTypeError('Choose between 20 and 1500 completed games.')
    return count


def fold_count(value):
    count = int(value)
    if not 1 <= count <= 10:
        raise argparse.ArgumentTypeError('Choose between 1 and 10 held-out seasons.')
    return count


def scores(labels, probabilities, sample_weight=None):
    labels, probabilities = np.asarray(labels), np.asarray(probabilities)
    if not len(labels) or not np.isfinite(probabilities).all() or ((probabilities < 0) | (probabilities > 1)).any():
        raise ValueError('Invalid evaluation labels or probabilities.')
    w = np.ones(len(labels)) if sample_weight is None else np.asarray(sample_weight)
    result = {'examples': len(labels), 'accuracy': float(accuracy_score(labels, probabilities >= .5, sample_weight=w)),
              'log_loss': float(log_loss(labels, probabilities, sample_weight=w, labels=[0, 1])),
              'brier': float(brier_score_loss(labels, probabilities, sample_weight=w))}
    if len(set(labels)) == 2:
        result['roc_auc'] = float(roc_auc_score(labels, probabilities, sample_weight=w))
    bins = np.minimum((probabilities * 10).astype(int), 9)
    result['reliability'] = []
    result['calibration_error'] = 0.0
    for index in range(10):
        mask = bins == index
        if not mask.any():
            continue
        expected, observed = float(np.average(probabilities[mask], weights=w[mask])), float(np.average(labels[mask], weights=w[mask]))
        result['reliability'].append({'bin': index, 'examples': int(mask.sum()), 'predicted': expected, 'observed': observed})
        result['calibration_error'] += float(w[mask].sum() / w.sum()) * abs(expected - observed)
    return result


def logits(probabilities):
    p = np.clip(np.asarray(probabilities), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p)).reshape(-1, 1)


def calibrate(validation_y, validation_p, test_p, sample_weight=None):
    if set(validation_y) != {0, 1}:
        raise ValueError('Calibration requires both outcomes in the earlier validation period.')
    sigmoid = LogisticRegression(C=1, solver='liblinear', max_iter=2000, random_state=42)
    sigmoid.fit(logits(validation_p), validation_y, sample_weight=sample_weight)
    return sigmoid.predict_proba(logits(test_p))[:, 1]


def pregame_study(fold_games=3):
    reference = json.loads((PROJECT / 'data' / 'active_model.json').read_text())
    directory = (PROJECT / reference['data_dir']).resolve()
    if PROJECT not in directory.parents:
        raise ValueError('Evaluation data must remain inside the project.')
    games, team_stats, goalie_stats, _ = load_and_clean(directory)
    starters = build_goalie_features(games, goalie_stats)
    data = assemble_dataset(games, build_team_features(games, team_stats), starters)
    for stat in BASE_STATS:
        data['diff_' + stat] = data['home_roll_' + stat] - data['away_roll_' + stat]
    for name, column in [('season_win_pct', 'season_win_pct'), ('save_pct', 'roll_save_pct'),
                         ('even_save_pct', 'roll_even_save_pct'), ('days_rest', 'days_rest'), ('elo', 'pregame_elo')]:
        data['diff_' + name] = data['home_' + column] - data['away_' + column]
    features = [column for column in data if column.startswith('diff_')]
    eligible = sorted(data.groupby('season').size().loc[lambda counts: (counts >= 500) & (counts.index < current_season())].index)
    folds = []
    predictions = []
    if len(eligible) < fold_games + 2:
        raise ValueError('Each held-out season needs an earlier training and validation season.')
    for season in eligible[-fold_games:]:
        prior_seasons = [value for value in eligible if value < season]
        validation_season = prior_seasons[-1]
        train, validation, test = (data[data['season'] < validation_season], data[data['season'] == validation_season], data[data['season'] == season])
        assert train['date_time_GMT'].max() < validation['date_time_GMT'].min()
        assert validation['date_time_GMT'].max() < test['date_time_GMT'].min()
        # Predeclared candidate; no test-set hyperparameter selection or model activation.
        model, scaler = fit_candidate('logistic_regression', .1, train[features], train['home_win'])
        raw = predict_probabilities(model, scaler, test[features])
        adjusted = calibrate(validation['home_win'], predict_probabilities(model, scaler, validation[features]), raw)
        prior = np.full(len(test), train['home_win'].mean())
        elo = 1 / (1 + 10 ** (-(test['diff_elo'] + ELO_HOME_ADVANTAGE) / 400))
        fold = {'train_games': len(train), 'validation_season': int(validation_season), 'test_season': int(season),
                'test_games': len(test), 'candidate_raw': scores(test['home_win'], raw),
                'candidate_calibrated': scores(test['home_win'], adjusted),
                'home_prior_baseline': scores(test['home_win'], prior), 'elo_baseline': scores(test['home_win'], elo)}
        fold['paired_elo_comparison'] = paired_game_interval(test, raw, elo)
        folds.append(fold)
        saved = test[['game_id', 'season', 'date_time_GMT', 'home_win']].copy()
        saved['raw_probability'], saved['calibrated_probability'] = raw, adjusted
        predictions.append(saved)
        print(f"Pregame fold {season}: {len(test)} held-out games", flush=True)
    suffix = '' if fold_games == 3 else f'_f{fold_games}'
    atomic_csv(pd.concat(predictions), OUTPUT / f'pregame_predictions{suffix}.csv')
    return {'candidate': 'logistic_regression C=0.1; latest-known-goalie proxies; not the deployed artifact',
            'folds': folds, 'note': 'Retrospective rolling-origin research. Calibration fitted on earlier validation only. Later results never train earlier forecasts; no active release/pick changes.'}


def recent_states(season, count, fetch=False):
    directory = OUTPUT / 'live_cache' / str(season)
    registry = directory / f'selected_games_{count}.json'
    legacy_registry = directory / 'selected_games.json'
    if not registry.is_file() and legacy_registry.is_file() and len(json.loads(legacy_registry.read_text())['selected_game_ids']) == count:
        registry = legacy_registry
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if fetch and not registry.is_file():
        games = sorted([game for game in fetch_season_games(season) if game['gameType'] == 2 and game['gameStateId'] in (6, 7)], key=lambda game: (game['gameDate'], game['id']))
        if len(games) < count:
            raise RuntimeError('Not enough completed games for the declared validation sample.')
        selected = [int(games[index]['id']) for index in np.linspace(0, len(games) - 1, count, dtype=int)]
        atomic_json({'season': season, 'completed_population': len(games), 'selected_game_ids': selected,
            'sampling': 'Evenly spaced chronological game IDs, fixed before outcomes/play-by-play inspection'}, registry)
    elif registry.is_file():
        selected = json.loads(registry.read_text())['selected_game_ids']
    else:
        raise RuntimeError('Recent live cache is missing. Use --fetch-live to obtain official completed-game states.')
    if len(selected) != count or len(set(selected)) != count:
        raise ValueError('Selected live sample does not match the declared study size.')
    def one(game_id):
        path = directory / f'{game_id}.csv'
        if path.is_file():
            frame = pd.read_csv(path)
        elif fetch:
            frame = live_model.modern_snapshots(fetch_json(f'{WEB_API_BASE}/gamecenter/{game_id}/play-by-play', timeout=20))
            atomic_csv(frame, path)
        else:
            raise RuntimeError('Selected live game cache is incomplete.')
        if set(frame['game_id']) != {game_id} or set(frame['season']) != {season}:
            raise ValueError('Cached play-by-play identity mismatch.')
        return frame
    with ThreadPoolExecutor(max_workers=4) as pool:
        frames = []
        for index, frame in enumerate(pool.map(one, selected), 1):
            frames.append(frame)
            if index % 40 == 0:
                print(f'Live sample {season}: {index}/{len(selected)} completed', flush=True)
    return pd.concat(frames, ignore_index=True)


def live_study(fetch=False, validation_games=120, test_games=240):
    states = pd.read_csv(PROJECT / 'data' / 'live' / 'snapshots.csv')
    training = states[states['season'] <= 20192020]
    validation = recent_states(20242025, validation_games, fetch)
    test = recent_states(20252026, test_games, fetch)
    if not len(training) or training['season'].max() >= validation['season'].min() or validation['season'].max() >= test['season'].min():
        raise ValueError('Live study seasons must be strictly chronological.')
    if set(training['game_id']) & (set(test['game_id']) | set(validation['game_id'])) or set(validation['game_id']) & set(test['game_id']):
        raise ValueError('Live holdout games overlap.')
    model = HistGradientBoostingClassifier(max_iter=120, max_leaf_nodes=7, min_samples_leaf=80,
        l2_regularization=5, early_stopping=False, random_state=42)
    model.fit(training[live_model.FEATURES], training['home_win'], sample_weight=live_model.weights(training))
    raw = model.predict_proba(test[live_model.FEATURES])[:, 1]
    adjusted = calibrate(validation['home_win'], model.predict_proba(validation[live_model.FEATURES])[:, 1], raw,
        sample_weight=live_model.weights(validation))
    prior = training.drop_duplicates('game_id')['home_win'].mean()
    baseline = live_model.baseline(test, prior)
    w = live_model.weights(test)
    report = {'training_games': int(training['game_id'].nunique()), 'validation_games': int(validation['game_id'].nunique()),
        'test_games': int(test['game_id'].nunique()), 'test_season': 20252026,
        'raw': scores(test['home_win'], raw, w), 'calibrated': scores(test['home_win'], adjusted, w),
        'baseline': scores(test['home_win'], baseline, w), 'by_elapsed_minutes': {},
        'paired_baseline_comparison': paired_game_interval(test, raw, baseline),
        'note': 'Game-weighted in-game-state metrics, not pregame accuracy. Final states excluded. Fixed recent-season sample, not a whole-season result. No model promotion; wider coverage remains necessary.'}
    for low, high in ((0, 20), (20, 40), (40, 60)):
        mask = test['seconds_left'].between(3600 - high * 60 + 1, 3600 - low * 60)
        section = test[mask]
        if len(section):
            report['by_elapsed_minutes'][f'{low}-{high}'] = {'games': int(section['game_id'].nunique()),
                'raw': scores(section['home_win'], raw[mask], live_model.weights(section)),
                'calibrated': scores(section['home_win'], adjusted[mask], live_model.weights(section))}
    saved = test[['game_id', 'season', 'bucket', 'home_win', *live_model.FEATURES]].copy()
    saved['raw_probability'], saved['calibrated_probability'] = raw, adjusted
    suffix = '' if (validation_games, test_games) == (120, 240) else f'_v{validation_games}_t{test_games}'
    atomic_csv(saved, OUTPUT / f'live_predictions{suffix}.csv')
    return report


def live_strength_study():
    """Compare state-only and prior Elo strength on whole recent seasons, privately."""
    from backfill_live import merged_states
    from threadpoolctl import threadpool_limits
    states = merged_states()
    reference = json.loads((PROJECT / 'data' / 'active_model.json').read_text())
    directory = (PROJECT / reference['data_dir']).resolve()
    if PROJECT not in directory.parents:
        raise ValueError('Live strength data must remain inside the project.')
    games, teams, _, _ = load_and_clean(directory)
    history = build_team_features(games, teams)
    home = history[history.HoA.eq('home')].set_index('game_id').pregame_elo
    away = history[history.HoA.eq('away')].set_index('game_id').pregame_elo
    strength = (home - away) / 400 * np.log(10)
    states['pregame_strength'] = states.game_id.map(strength)
    if states.pregame_strength.isna().any():
        raise ValueError('Every live game needs a verified pregame strength; do not shrink the sample.')
    # Freeze these held-out seasons; partial current-season states do not choose the model.
    training = states[states.season < 20242025]
    validation, test = states[states.season.eq(20242025)], states[states.season.eq(20252026)]
    for season, sample in ((20242025, validation), (20252026, test)):
        expected = set(games.loc[games.season.eq(season), 'game_id'])
        if set(sample.game_id) != expected:
            raise ValueError(f'Complete recent-season play-by-play required for {season}: {sample.game_id.nunique()}/{len(expected)} games.')
    if training.game_id.isin(validation.game_id).any() or validation.game_id.isin(test.game_id).any():
        raise ValueError('Live research holdout games overlap.')
    configurations = {'state_only': live_model.FEATURES,
                      'pregame_strength': [*live_model.FEATURES, 'pregame_strength']}
    losses, leaves_by_model, probabilities = {}, {}, {}
    with threadpool_limits(limits=1):
        for name, columns in configurations.items():
            candidates = []
            for leaves in (7, 15):
                model = HistGradientBoostingClassifier(max_iter=120, max_leaf_nodes=leaves,
                    min_samples_leaf=80, l2_regularization=5, early_stopping=False, random_state=42)
                model.fit(training[columns], training.home_win, sample_weight=live_model.weights(training))
                loss = live_model.metrics(validation, model.predict_proba(validation[columns])[:, 1])['log_loss']
                candidates.append((loss, leaves))
            losses[name], leaves_by_model[name] = min(candidates)
        selected = min(losses, key=losses.get)
        fitted = states[states.season < 20252026]
        for name, columns in configurations.items():
            model = HistGradientBoostingClassifier(max_iter=120, max_leaf_nodes=leaves_by_model[name],
                min_samples_leaf=80, l2_regularization=5, early_stopping=False, random_state=42)
            model.fit(fitted[columns], fitted.home_win, sample_weight=live_model.weights(fitted))
            probabilities[name] = model.predict_proba(test[columns])[:, 1]
    result = {'selection': 'Earlier 2024–25 validation log loss only; no activation.',
        'selected': selected, 'validation_log_loss': losses,
        'training_games': int(training.game_id.nunique()), 'validation_games': int(validation.game_id.nunique()),
        'test_games': int(test.game_id.nunique()), 'test_season': 20252026,
        'test': {name: live_model.metrics(test, values) for name, values in probabilities.items()},
        'paired_strength_comparison': paired_game_interval(test, probabilities['pregame_strength'], probabilities['state_only']),
        'by_elapsed_minutes': {}, 'active_models_unchanged': True}
    for low, high in ((0, 20), (20, 40), (40, 60)):
        mask = test.seconds_left.between(3600 - high * 60 + 1, 3600 - low * 60)
        result['by_elapsed_minutes'][f'{low}-{high}'] = {
            name: live_model.metrics(test[mask], values[mask]) for name, values in probabilities.items()}
    atomic_json(result, OUTPUT / 'live_strength_report.json')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pregame', action='store_true')
    parser.add_argument('--pregame-folds', type=fold_count, default=3)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--live-strength', action='store_true', help='Compare verified pregame Elo on complete recent live seasons')
    parser.add_argument('--fetch-live', action='store_true')
    parser.add_argument('--live-validation-games', type=sample_count, default=120)
    parser.add_argument('--live-test-games', type=sample_count, default=240)
    parser.add_argument('--prospective', action='store_true', help='Read frozen pregame picks without modifying the account database')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    OUTPUT.chmod(0o700)
    if args.live_strength:
        print(json.dumps(live_strength_study(), indent=2))
        return
    active_paths = [PROJECT / 'data/active_model.json', PROJECT / 'data/live/active.json']
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in active_paths}
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'active_models_unchanged': True,
              'source_active_manifests': before}
    if args.pregame or not (args.live or args.fetch_live or args.prospective):
        report['pregame'] = pregame_study(args.pregame_folds)
    if args.live or args.fetch_live or not (args.pregame or args.prospective):
        report['live'] = live_study(args.fetch_live, args.live_validation_games, args.live_test_games)
    if args.prospective:
        report['prospective'] = prospective_study()
    if before != {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in active_paths}:
        raise RuntimeError('Active release changed during the study; do not mix evaluation versions.')
    filename = 'validation_report.json' if 'pregame' in report and 'live' in report else ('pregame_report.json' if 'pregame' in report else 'live_report.json')
    if 'live' in report and (args.live_validation_games, args.live_test_games) != (120, 240):
        filename = filename.replace('.json', f'_v{args.live_validation_games}_t{args.live_test_games}.json')
    if 'pregame' in report and args.pregame_folds != 3:
        filename = filename.replace('.json', f'_f{args.pregame_folds}.json')
    elif 'pregame' not in report and 'live' not in report:
        filename = 'prospective_report.json'
    atomic_json(report, OUTPUT / filename)
    print(json.dumps({'report': str(OUTPUT / filename), 'active_models_unchanged': True}), flush=True)


if __name__ == '__main__':
    main()
