"""Checks for calibration and last-known-goalie inputs in private backtests."""
import numpy as np
import pandas as pd
import argparse
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
import validate_models
import improve_models
import research_strength
import NHL
import auth
import app
import joblib
import hashlib
from datetime import datetime, timezone, timedelta
from validate_models import calibrate, scores, paired_game_interval, prospective_study, recent_states, sample_count, fold_count
from NHL import (BASE_STATS, assemble_dataset, build_goalie_features,
                 build_team_features, known_goalie_form, predict_matchup)


def check_metrics():
    perfect = scores([0, 1], [.0, 1.0])
    assert perfect['accuracy'] == 1 and perfect['brier'] == 0 and perfect['calibration_error'] == 0
    assert scores([0, 1], [.2, .8], [1, 1])['calibration_error'] < .21
    probabilities = calibrate([0, 1, 0, 1, 0, 1], [.1, .9, .2, .8, .3, .7], [.1, .5, .9])
    assert np.isfinite(probabilities).all() and probabilities[0] < probabilities[1] < probabilities[2]


def check_promotion_policy():
    from sklearn.dummy import DummyClassifier
    count = 600
    frame = pd.DataFrame({'game_id': range(count * 2), 'season': [20232024] * count + [20242025] * count,
        'date_time_GMT': pd.date_range('2023-01-01', periods=count * 2, freq='6h', tz='UTC'),
        'home_win': [0, 1] * count})
    for name in BASE_STATS:
        frame['home_roll_' + name] = frame['away_roll_' + name] = 1.
    for name in ('season_win_pct', 'roll_save_pct', 'roll_even_save_pct', 'days_rest', 'pregame_elo'):
        frame['home_' + name] = frame['away_' + name] = 1.
    _, columns = NHL.model_inputs(frame)
    prior = {'model': DummyClassifier(strategy='prior'), 'scaler': None, 'validation_season': 20242025,
             'feat_cols': columns, 'feature_version': 'test'}
    with patch.object(NHL, 'current_season', return_value=20242025):
        try:
            NHL.promotion_quality(frame, prior, prior)
            raise AssertionError('Promotion accepted 600 games from an unfinished season')
        except ValueError:
            pass
    assert NHL.promotion_quality(frame, prior, prior)['accepted']
    bad = {**prior, 'model': DummyClassifier(strategy='constant', constant=1)}
    assert not NHL.promotion_quality(frame, bad, prior)['accepted']
    labels = frame.loc[frame.season == 20242025, 'home_win'].to_numpy()
    reference = np.where(labels, .8, .2)
    candidate = np.where(labels, .95, .05)
    candidate[:60] = np.where(labels[:60], .49, .51)
    with patch.object(NHL, 'predict_probabilities', side_effect=[candidate, reference]):
        guard = NHL.promotion_quality(frame, prior, prior)
    assert not guard['accepted'] and not guard['checks']['accuracy']
    assert all(guard['checks'][key] for key in ('log_loss', 'brier', 'calibration'))
    try:
        NHL.promotion_quality(frame, {**prior, 'validation_season': 20252026}, prior)
        raise AssertionError('Changed promotion protocol was silently accepted')
    except ValueError:
        pass


def check_reference_and_input_capture():
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'):
        future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        prediction = {'start_time_utc': future}
        assert auth.record_reference(1, prediction, .52, 'frozen-test')
        assert not auth.record_reference(1, prediction, .9, 'frozen-test')
        assert auth.record_reference(2, prediction, .9, 'frozen-test')
        assert not auth.record_reference(3, {'start_time_utc': past}, .52, 'frozen-test')
        payload = {'id': 1, 'gameState': 'FUT', 'startTimeUTC': future, 'matchup': {'goalieComparison': {}}}
        assert auth.record_pregame_inputs(1, 'landing', payload)
        assert not auth.record_pregame_inputs(1, 'landing', payload)
        assert not auth.record_pregame_inputs(1, 'landing', {**payload, 'gameState': 'LIVE'})
        assert not auth.record_pregame_inputs(1, 'landing', {**payload, 'startTimeUTC': past})
        with auth._db() as connection:
            assert [row[0] for row in connection.execute('SELECT home_probability FROM reference_predictions')] == [.52, .52]
            assert connection.execute('SELECT COUNT(*) FROM pregame_inputs').fetchone()[0] == 1


def check_source_drift():
    from data_quality import report
    games = pd.DataFrame({'game_id': range(120), 'season': [20232024] * 60 + [20242025] * 60,
                           'date_time_GMT': pd.date_range('2023-01-01', periods=120, tz='UTC')})
    teams = pd.DataFrame([{'game_id': game, 'team_id': team, 'giveaways': 7 if game < 60 else 15}
                          for game in range(120) for team in (1, 2)])
    goalies = pd.DataFrame({'game_id': [1], 'team_id': [1], 'player_id': [11]})
    result = report(games, teams, goalies, pd.DataFrame({'team_id': [1, 2]}))
    assert not result['identity_flags']
    assert result['distribution_alerts'][0]['feature'] == 'giveaways'
    assert result['distribution_alerts'][0]['mean_ratio'] > 2
    assert report(games, teams, goalies.assign(team_id=99), pd.DataFrame({'team_id': [1, 2]}))['identity_flags']
    for invalid in ('unknown', np.inf, 1.5):
        assert report(games, teams, goalies.assign(player_id=invalid),
                      pd.DataFrame({'team_id': [1, 2]}))['identity_flags']
    missing = teams.copy()
    missing.loc[missing.game_id >= 60, 'giveaways'] = np.nan
    result = report(games, missing, goalies, pd.DataFrame({'team_id': [1, 2]}))
    assert result['status'] == 'review'
    assert result['distribution_alerts'][0]['missing_rate_change'] == 1
    assert result['distribution_alerts'][0]['mean_ratio'] is None
    for invalid in (np.inf, -np.inf):
        result = report(games, teams.assign(giveaways=invalid), goalies,
                        pd.DataFrame({'team_id': [1, 2]}))
        assert result['latest_200_games']['giveaways'] == {'mean': None, 'missing_rate': 1.0}
        json.dumps(result, allow_nan=False)
    duplicated = pd.concat([games, games.iloc[:1]], ignore_index=True)
    assert report(duplicated, teams, goalies, pd.DataFrame({'team_id': [1, 2]}))['identity_flags']


def check_goalie_cutoff():
    dates = pd.to_datetime(['2025-10-01', '2025-10-03', '2025-10-05'], utc=True)
    data = pd.DataFrame({'game_id': [1, 2, 3], 'date_time_GMT': dates,
        'home_team_id': [1] * 3, 'away_team_id': [2] * 3})
    starters = pd.DataFrame([{'date_time_GMT': day, 'team_id': team, 'goalie_id': (10 + team if index < 2 else 100 + team),
        'savePercentage': value, 'evenStrengthSavePercentage': value} for index, day in enumerate(dates)
        for team, value in ((1, 80 + index * 5), (2, 90 + index))])
    before = known_goalie_form(data, starters).set_index('game_id')
    assert before.loc[2, 'home_roll_save_pct'] == 80
    assert before.loc[3, 'home_roll_save_pct'] == 82.5
    changed = starters.copy()
    changed.loc[changed['date_time_GMT'] == dates[-1], ['savePercentage', 'evenStrengthSavePercentage', 'goalie_id']] = 1
    after = known_goalie_form(data, changed).set_index('game_id')
    pd.testing.assert_frame_equal(before, after)


def check_cleaning_repairs_and_conflicts():
    from update_data import load_legacy
    game = pd.DataFrame({'game_id': [1], 'type': ['R'], 'season': [20252026],
                         'date_time_GMT': ['2025-10-01']})
    teams = pd.DataFrame([{'game_id': 1, 'team_id': team, 'HoA': side,
        **{c: 1 for c in BASE_STATS}, 'won': team == 1, 'faceOffWinPercentage': 50}
        for team, side in ((1, 'home'), (2, 'away'))])
    goalies = pd.DataFrame({'game_id': [1], 'team_id': [1], 'player_id': [11],
        'shots': [np.nan], 'saves': [12], 'evenShotsAgainst': [10],
        'powerPlayShotsAgainst': [2], 'shortHandedShotsAgainst': [1],
        'savePercentage': [92.3], 'evenStrengthSavePercentage': [90.],
        'powerPlaySavePercentage': [100.]})
    with TemporaryDirectory() as directory:
        root = Path(directory)
        originals = {'game.csv': game, 'game_teams_stats.csv': teams,
                     'game_goalie_stats.csv': goalies, 'team_info.csv': pd.DataFrame({'team_id': [1, 2]})}
        for name, frame in originals.items():
            frame.to_csv(root / name, index=False)
        before = {name: (root / name).read_bytes() for name in originals}
        assert NHL.load_and_clean(root)[2].shots.iloc[0] == 13
        assert before == {name: (root / name).read_bytes() for name in originals}
        preserved = goalies.copy()
        preserved['shots'] = 17
        preserved.to_csv(root / 'game_goalie_stats.csv', index=False)
        assert NHL.load_and_clean(root)[2].shots.iloc[0] == 17
        incomplete = goalies.copy()
        incomplete['evenShotsAgainst'] = np.nan
        incomplete.to_csv(root / 'game_goalie_stats.csv', index=False)
        assert NHL.load_and_clean(root)[2].shots.isna().all()
        for name in ('game.csv', 'game_teams_stats.csv', 'game_goalie_stats.csv'):
            for original_name, contents in before.items():
                (root / original_name).write_bytes(contents)
            duplicate = pd.concat([originals[name], originals[name].iloc[[0]]], ignore_index=True)
            duplicate.to_csv(root / name, index=False)
            NHL.load_and_clean(root)  # identical rows are harmless
            if name == 'game.csv':
                duplicate.loc[duplicate.index[-1], 'date_time_GMT'] = '2025-10-02'
            elif name == 'game_teams_stats.csv':
                duplicate.loc[duplicate.index[-1], 'shots'] = 999
            else:
                duplicate.loc[duplicate.index[-1], 'saves'] = 11
            duplicate.to_csv(root / name, index=False)
            for load in (lambda: NHL.load_and_clean(root), lambda: load_legacy(20262027, root)):
                try:
                    load()
                    raise AssertionError('Conflicting duplicate rows were silently accepted')
                except ValueError:
                    pass
        for name, contents in before.items():
            (root / name).write_bytes(contents)
        for column, value in (('faceOffWinPercentage', 101), ('shots', np.inf), ('hits', -1)):
            altered = teams.copy()
            altered[column] = altered[column].astype(float)
            altered.loc[0, column] = value
            altered.to_csv(root / 'game_teams_stats.csv', index=False)
            try:
                NHL.load_and_clean(root)
                raise AssertionError('Invalid numerical statistics were accepted')
            except ValueError:
                pass


def check_tie_aware_elo():
    games = pd.DataFrame({'game_id': [1, 2], 'season': [20002001]*2, 'type': ['R']*2,
        'date_time_GMT': pd.to_datetime(['2000-10-01', '2000-10-03'], utc=True)})
    rows = pd.DataFrame([{'game_id': game, 'team_id': team, 'HoA': side,
        **{c: 0 for c in BASE_STATS}, 'goals': 2, 'won': False}
        for game in (1, 2) for team, side in ((1, 'home'), (2, 'away'))])
    corrected = build_team_features(games, rows).set_index(['game_id', 'team_id'])
    expected_change = NHL.ELO_K * (.5 - 1/(1+10**(-NHL.ELO_HOME_ADVANTAGE/400)))
    assert abs(corrected.loc[(2, 1), 'pregame_elo'] - (1500+expected_change)) < 1e-10
    assert abs(corrected.loc[(2, 2), 'pregame_elo'] - (1500-expected_change)) < 1e-10
    legacy = build_team_features(games, rows, feature_version='legacy_v1').set_index(['game_id', 'team_id'])
    assert abs(corrected.loc[(2, 1), 'pregame_elo'] - legacy.loc[(2, 1), 'pregame_elo'] - NHL.ELO_K*.5) < 1e-10
    for home_wins in (True, False):
        decided = rows.copy()
        decided['won'] = decided.team_id.eq(1) == home_wins
        pd.testing.assert_frame_equal(build_team_features(games, decided),
            build_team_features(games, decided, feature_version='legacy_v1'))
    invalid = rows.copy()
    invalid.loc[0, 'goals'] = 3
    try:
        build_team_features(games, invalid)
        raise AssertionError('A no-winner, unequal-score result was counted as a draw')
    except ValueError:
        pass


def check_wider_validation():
    frame = pd.DataFrame({'game_id': [1, 1, 2, 2], 'home_win': [0, 0, 1, 1]})
    comparison = paired_game_interval(frame, [.1, .1, .9, .9], [.5] * 4)
    assert comparison['games'] == 2 and comparison['bootstrap_95_percent_interval'][0] > 0
    duplicated = pd.concat([frame, frame])
    assert paired_game_interval(duplicated, [.1, .1, .9, .9] * 2, [.5] * 8) == comparison
    assert sample_count('600') == 600
    assert fold_count('6') == 6
    for value in ('0', '11'):
        try:
            fold_count(value)
            raise AssertionError('Unbounded pregame folds were accepted')
        except argparse.ArgumentTypeError:
            pass
    for value in ('0', '1501'):
        try:
            sample_count(value)
            raise AssertionError('Unbounded live sample was accepted')
        except argparse.ArgumentTypeError:
            pass
    with TemporaryDirectory() as directory:
        root = Path(directory)
        cache = root / 'live_cache' / '20252026'
        cache.mkdir(parents=True)
        old = cache / 'selected_games.json'
        old.write_text(json.dumps({'selected_game_ids': [1, 2]}))
        before = old.read_bytes()
        new = cache / 'selected_games_3.json'
        new.write_text(json.dumps({'selected_game_ids': [1, 2, 3]}))
        for game_id in (1, 2, 3):
            pd.DataFrame({'game_id': [game_id], 'season': [20252026]}).to_csv(cache / f'{game_id}.csv', index=False)
        with patch.object(validate_models, 'OUTPUT', root):
            assert len(recent_states(20252026, 2)) == 2
            assert len(recent_states(20252026, 3)) == 3
        assert old.read_bytes() == before
        database = root / 'picks.sqlite3'
        with sqlite3.connect(database) as connection:
            connection.execute('''CREATE TABLE prediction_snapshots (game_id, game_date, home, away,
                home_probability, predicted_winner, actual_winner, captured_at, captured_state)''')
            connection.executemany('INSERT INTO prediction_snapshots VALUES (?,?,?,?,?,?,?,?,?)', [
                (1, '2026-10-01', 'H', 'A', .8, 'H', 'H', '2026-10-01T10:00:00Z', 'FUT'),
                (2, '2026-10-01', 'H', 'A', .9, 'H', 'H', '2026-10-01T20:00:00Z', 'OFF'),
                (3, '2026-10-02', 'H', 'A', .4, 'A', None, '2026-10-02T10:00:00Z', 'FUT')])
        before = database.read_bytes()
        report = prospective_study(database)
        assert report['scored_games'] == 1 and report['excluded_not_pregame'] == 1 and report['pending_games'] == 1
        assert report['metrics']['accuracy'] == 1 and database.read_bytes() == before
        assert report['scored_games_without_model_version'] == 1 and report['by_model'] == []
        written = validate_models.write_prospective_report(database, root / 'private' / 'evaluation.json')
        assert written['prospective']['scored_games'] == 1 and database.read_bytes() == before
        assert (root / 'private' / 'evaluation.json').stat().st_mode & 0o777 == 0o600
        with sqlite3.connect(database) as connection:
            connection.execute('ALTER TABLE prediction_snapshots ADD COLUMN excluded_from_performance DEFAULT 0')
            connection.execute('UPDATE prediction_snapshots SET excluded_from_performance=1 WHERE game_id=1')
        before = database.read_bytes()
        report = prospective_study(database)
        assert report['scored_games'] == 0 and report['excluded_from_performance'] == 1
        assert report['scored_games_without_model_version'] == 0 and database.read_bytes() == before


def check_training_matches_serving():
    dates = pd.to_datetime(['2023-10-01', '2023-10-03', '2023-10-05',
        '2024-10-01', '2024-10-03', '2024-10-05', '2025-10-01', '2025-10-03'], utc=True)
    games = pd.DataFrame({'game_id': range(1, 9), 'date_time_GMT': dates,
        'season': [20232024] * 3 + [20242025] * 3 + [20252026] * 2, 'type': ['R'] * 8,
        'home_team_id': [1] * 8, 'away_team_id': [2] * 8,
        'outcome': ['away win REG'] * 3 + ['home win REG'] * 4 + ['tbc win OT']})
    rows, goalie_rows = [], []
    for game_id in range(1, 9):
        for team_id, side in ((1, 'home'), (2, 'away')):
            rows.append({'game_id': game_id, 'team_id': team_id, 'HoA': side,
                **{stat: game_id + team_id for stat in BASE_STATS}, 'won': (team_id == 1) == (game_id >= 4)})
            goalie_rows.append({'game_id': game_id, 'team_id': team_id, 'player_id': team_id + 10,
                'timeOnIce': 3600, 'savePercentage': 80 + game_id + team_id,
                'evenStrengthSavePercentage': 85 + game_id + team_id})
    team_form = build_team_features(games, pd.DataFrame(rows))
    raw_goalies = pd.DataFrame(goalie_rows)
    starters = build_goalie_features(games, raw_goalies)
    assembled = assemble_dataset(games, team_form, starters).set_index('game_id')
    assert 8 not in assembled.index  # unknown winner must not become an away-win label
    target = assembled.loc[7]
    assert target['home_season_win_pct'] == .5  # six prior games, not last season's 100%
    altered = raw_goalies.copy()
    altered.loc[altered.game_id >= 7, ['player_id', 'savePercentage', 'evenStrengthSavePercentage']] = 1
    changed = assemble_dataset(games, team_form, build_goalie_features(games, altered)).set_index('game_id')
    pd.testing.assert_series_equal(target, changed.loc[7])
    features = ['diff_' + stat for stat in BASE_STATS] + ['diff_season_win_pct', 'diff_save_pct',
        'diff_even_save_pct', 'diff_days_rest', 'diff_elo']
    class Capture:
        def predict_proba(self, row):
            self.row = row
            return np.array([[.4, .6]])
    capture = Capture()
    info = pd.DataFrame({'team_id': [1, 2], 'abbreviation': ['AAA', 'BBB'], 'teamName': ['A team', 'B team']})
    assert predict_matchup('AAA', 'BBB', capture, None, features, team_form, starters,
        info, dates[6], verbose=False)['home_win_probability'] == .6
    expected = [target['home_roll_' + stat] - target['away_roll_' + stat] for stat in BASE_STATS]
    expected += [target['home_' + column] - target['away_' + column] for column in
        ('season_win_pct', 'roll_save_pct', 'roll_even_save_pct', 'days_rest', 'pregame_elo')]
    np.testing.assert_allclose(capture.row.iloc[0].to_numpy(), expected)


def check_extended_inputs_cutoff():
    games = pd.DataFrame({'game_id': [1, 2, 3, 4],
        'date_time_GMT': pd.date_range('2025-10-01', periods=4, freq='2D', tz='UTC'),
        'home_team_id': [1]*4, 'home_goals': [1, 2, 3, 100], 'away_goals': [3, 2, 1, 1000]})
    teams = pd.DataFrame([{'game_id': i, 'team_id': team, 'HoA': side, 'goals': i if team == 1 else 4-i,
        'shots': i*10 if team == 1 else (4-i)*10, 'won': team == 1} for i in range(1, 5)
        for team, side in ((1, 'home'), (2, 'away'))])
    target = pd.DataFrame({'game_id': [4]})
    before = improve_models.advanced_inputs(games, teams, target)
    assert before['diff_recent_wins'].iloc[0] == 1
    assert before['diff_goals_against'].iloc[0] == 0
    different_score_convention = games.copy()
    different_score_convention.loc[different_score_convention.game_id < 4, 'home_goals'] += 1
    pd.testing.assert_frame_equal(before, improve_models.advanced_inputs(different_score_convention, teams, target))
    changed_games, changed_teams = games.copy(), teams.copy()
    changed_games.loc[changed_games.game_id == 4, ['home_goals', 'away_goals']] = -999
    changed_teams.loc[changed_teams.game_id == 4, ['shots', 'goals']] = 0
    changed_teams.loc[changed_teams.game_id == 4, 'won'] = False
    after = improve_models.advanced_inputs(changed_games, changed_teams, target)
    pd.testing.assert_frame_equal(before, after)
    frame = pd.DataFrame({'season': [1]*500})
    _, baseline = improve_models.selected_training(frame, ['diff_elo', *improve_models.ADVANCED_FEATURES], 'all_history')
    _, extended = improve_models.selected_training(frame, ['diff_elo', *improve_models.ADVANCED_FEATURES], 'all_history_extended')
    assert baseline == ['diff_elo'] and len(extended) == 6


def check_validation_only_selection():
    assert improve_models.select_configuration({'all_history': .7, 'recent_five_seasons': .6}) == 'recent_five_seasons'
    for losses in ({}, {'all_history': float('nan')}):
        try:
            improve_models.select_configuration(losses)
            raise AssertionError('Invalid selection losses accepted')
        except ValueError:
            pass
    frame = pd.DataFrame({'season': np.repeat(range(6), 500)})
    recent, columns = improve_models.selected_training(frame,
        ['diff_elo', 'diff_giveaways', 'diff_takeaways'], 'recent_no_turnovers')
    assert len(recent) == 2500 and recent.season.min() == 1 and columns == ['diff_elo']
    # Ranking can be perfect with uninformative probabilities; select by proper loss.
    data = pd.DataFrame({'season': np.repeat([20222023, 20232024, 20242025], 500),
        'home_win': np.tile([0, 1], 750), 'date_time_GMT': pd.date_range('2022-01-01', periods=1500)})
    for stat in BASE_STATS:
        data['home_roll_' + stat] = data['away_roll_' + stat] = 0
    for column in ('season_win_pct', 'roll_save_pct', 'roll_even_save_pct', 'days_rest', 'pregame_elo'):
        data['home_' + column] = data['away_' + column] = 0
    with TemporaryDirectory() as directory, patch.object(NHL.joblib, 'dump',
            side_effect=lambda bundle, path: path.write_bytes(b'test')) as dumped:
        NHL.train_and_evaluate(data, Path(directory) / 'test.joblib')
        bundle = dumped.call_args.args[0]
        assert bundle['selection_metric'] == 'earlier_validation_log_loss'
        assert bundle['feature_version'] == NHL.FEATURE_VERSION
        assert len(bundle['fit_diagnostics']) == 7 and bundle['refit_training_games'] == 1000
        assert bundle['comparison']['test_did_not_select_model']
        assert len(bundle['comparison']['configurations']) == 127
        with patch.object(NHL, 'current_season', return_value=20242025):
            try:
                NHL.train_and_evaluate(data, Path(directory) / 'partial-season.joblib')
                raise AssertionError('An in-progress season became a completed validation/test season')
            except ValueError as exc:
                assert 'three seasons' in str(exc)


def check_incumbent_refit_preserves_winner_accuracy():
    from sklearn.base import BaseEstimator, ClassifierMixin
    import model_selection
    assert model_selection.scores([1, 1, 0], np.full((3, 2), .5), [0, 1])['accuracy'] == 2/3
    class SignalClassifier(ClassifierMixin, BaseEstimator):
        def __init__(self, column=0):
            self.column = column
        def fit(self, x, y):
            self.classes_ = np.array([0, 1])
            return self
        def predict_proba(self, x):
            p = np.asarray(x)[:, self.column]
            return np.column_stack((1 - p, p))
    labels = np.tile([0, 1], 100)
    reference, candidate = np.where(labels, .8, .2), np.where(labels, .95, .05)
    candidate[::10] = .51
    values = np.column_stack((reference, candidate))
    with patch.object(model_selection, 'candidates', return_value=[('candidate', SignalClassifier(1))]):
        results = [model_selection.select_models(values[:80], labels[:80], values[80:160], labels[80:160],
                   values[160:], target, incumbent=SignalClassifier()) for target in (labels[160:], 1-labels[160:])]
    for estimator, report in results:
        assert estimator.column == 0 and report['selected_members'] == ['incumbent']
        assert not report['incumbent_guard']['accepted']
        assert not report['incumbent_guard']['checks']['accuracy']
        assert report['incumbent_guard']['checks']['log_loss']
        assert not report['incumbent_guard']['test_used_for_selection']
    assert results[0][1]['incumbent_guard'] == results[1][1]['incumbent_guard']


def check_strength_inputs_and_daily_scoring():
    dates = pd.date_range('2025-10-01', periods=5, freq='2D', tz='UTC')
    games = pd.DataFrame({'game_id': range(1, 6), 'date_time_GMT': dates, 'season': [20252026] * 5})
    teams = pd.DataFrame([{'game_id': i, 'team_id': team, 'HoA': side, 'won': team == 1,
        'settled_in': 'REG', 'goals': i if team == 1 else 0, 'shots': 30 if team == 1 else 20}
        for i in range(1, 6) for team, side in ((1, 'home'), (2, 'away'))])
    goalies = pd.DataFrame([{'game_id': i, 'team_id': team, 'saves': 18 if team == 1 else 24,
        'shots': float('nan'), 'evenShotsAgainst': 20 if team == 1 else 30,
        'powerPlayShotsAgainst': 0, 'shortHandedShotsAgainst': 0}
        for i in range(1, 6) for team in (1, 2)])
    target = pd.DataFrame({'game_id': [4], 'home_days_rest': [2.], 'away_days_rest': [2.], 'diff_days_rest': [0.]})
    before = research_strength.strength_inputs(games, teams, goalies, target)
    assert before.diff_goal_margin_30.iloc[0] == 4
    assert abs(before.diff_team_save_30.iloc[0] - .1) < 1e-12
    changed, changed_goalies = teams.copy(), goalies.copy()
    changed.loc[changed.game_id >= 4, ['goals', 'shots']] = 999
    changed.loc[changed.game_id >= 4, 'won'] = False
    changed.loc[changed.game_id >= 4, 'settled_in'] = 'SO'
    changed_goalies.loc[changed_goalies.game_id >= 4, 'saves'] = 0
    after = research_strength.strength_inputs(games, changed, changed_goalies, target)
    pd.testing.assert_frame_equal(before, after)
    bad = goalies.copy()
    bad[['evenShotsAgainst', 'powerPlayShotsAgainst', 'shortHandedShotsAgainst']] = 0
    try:
        research_strength.strength_inputs(games, teams, bad, target)
        raise AssertionError('Invalid goalie ratios were silently filled or dropped')
    except ValueError:
        pass
    with TemporaryDirectory() as directory, patch.object(research_strength, 'OUTPUT', Path(directory)):
        cached = Path(directory) / 'summary_cache' / '20252026.json'
        cached.parent.mkdir()
        official = [{'gameId': int(row.game_id), 'teamId': int(row.team_id), 'wins': int(row.won),
            'goalsFor': int(row.goals), 'winsInRegulation': int(row.won), 'winsInShootout': 0}
            for row in teams.itertuples()]
        cached.write_text(json.dumps(official))
        missing = teams.copy()
        missing['settled_in'] = None
        enriched = research_strength.official_results(games, missing)
        assert enriched.settled_in.eq('REG').all() and missing.settled_in.isna().all()
        official[0]['goalsFor'] = 999
        cached.write_text(json.dumps(official))
        try:
            research_strength.official_results(games, missing)
            raise AssertionError('Mismatched official results accepted')
        except ValueError:
            pass
    frame = pd.DataFrame({'date_time_GMT': pd.to_datetime(['2025-10-02T01:00Z',
        '2025-10-02T02:00Z', '2025-10-02T23:00Z']), 'home_win': [1, 0, 1], 'probability': [.8, .8, .8]})
    daily = research_strength.daily_scores(frame, 'probability')
    assert daily['game_days'] == 2 and daily['days_at_least_70_percent'] == 1
    assert daily['days'][0] == {'day': '2025-10-01', 'correct': 1, 'games': 2, 'accuracy': .5}


def check_pregame_model_versions():
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'):
        root = Path(directory).resolve()
        artifact = root / 'model.joblib'
        joblib.dump({'model': None, 'scaler': None, 'feat_cols': [],
            'model_name': 'test', 'test_metrics': {'accuracy': .5}}, artifact)
        checksum = hashlib.sha256(artifact.read_bytes()).hexdigest()
        artifact.with_suffix('.joblib.sha256').write_text(checksum)
        day = app.current_game_day().isoformat()
        games = pd.DataFrame({'game_id': [1], 'date_time_GMT': pd.to_datetime([day], utc=True)})
        teams = pd.DataFrame({'team_id': range(1, 33), 'season': [20262027] * 32,
                              'HoA': ['home', 'away'] * 16, 'won': [True, False] * 16})
        names = pd.DataFrame({'team_id': range(1, 33),
            'abbreviation': [f'T{i:02}' for i in range(1, 33)],
            'teamName': [f'Team {i}' for i in range(1, 33)]})
        with patch.object(app, 'PROJECT_DIR', root), \
                patch.object(app, 'load_and_clean', return_value=(games, teams, pd.DataFrame(), names)), \
                patch.object(app, 'build_team_features', return_value=teams), \
                patch.object(app, 'build_goalie_features', return_value=pd.DataFrame()), \
                patch.object(app, 'predict_matchup', return_value={'home_win_probability': .6, 'predicted_winner': 'T01'}):
            predictor = app.Predictor(root, artifact)
            prediction = predictor.predict('T01', 'T02', day)
        assert predictor.model_sha256 == checksum == prediction['model_sha256']

        with sqlite3.connect(auth.DB_PATH) as connection:
            connection.execute('''CREATE TABLE prediction_snapshots (
                game_id INTEGER PRIMARY KEY, game_date TEXT, away TEXT, home TEXT,
                away_name TEXT, home_name TEXT, predicted_winner TEXT, predicted_winner_name TEXT,
                home_probability REAL, captured_at TEXT, captured_state TEXT, actual_winner TEXT, correct INTEGER)''')
            connection.execute('INSERT INTO prediction_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (99, day, 'T02', 'T01', 'Team 2', 'Team 1', 'T02', 'Team 2', .25,
                 day + 'T00:00:00Z', 'FUT', 'T02', 1))
        legacy = auth.prediction_snapshot(99)
        assert legacy['model_sha256'] is None and legacy['home_probability'] == .25
        assert legacy['correct'] == 1 and legacy['captured_at'] == day + 'T00:00:00Z'
        first = auth.record_prediction(1, prediction, 'FUT')
        replacement = {**prediction, 'model_sha256': 'b' * 64, 'home_probability': .8}
        assert auth.record_prediction(1, replacement, 'FUT') == first
        refreshed = auth.refresh_pending_prediction(1, replacement)
        assert refreshed['model_sha256'] == 'b' * 64 and refreshed['home_probability'] == .8
        auth.finalize_prediction(1, 'T01')
        settled = auth.prediction_snapshot(1)
        assert auth.refresh_pending_prediction(1, prediction) == settled
        auth.record_prediction(2, prediction, 'FUT')
        auth.record_reference(2, {'start_time_utc': (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()}, .52, 'test-reference')
        auth.finalize_prediction(2, 'T02')
        for invalid in ('', 'a' * 63, 'A' * 64, 1, []):
            try:
                auth.record_prediction(1000, {**prediction, 'model_sha256': invalid}, 'FUT')
                raise AssertionError('Invalid model version accepted')
            except auth.AuthError:
                pass
        before = auth.DB_PATH.read_bytes()
        report = prospective_study(auth.DB_PATH)
        assert auth.DB_PATH.read_bytes() == before and report['scored_games'] == 3
        assert report['scored_games_without_model_version'] == 1
        assert report['reference_predictions_saved'] == 1
        reference = next(row for row in report['by_model'] if row['model_sha256'] == checksum)['reference_comparisons']
        assert reference[0]['games'] == 1 and reference[0]['protocol'] == 'test-reference'
        versions = {row['model_sha256']: row for row in report['by_model']}
        assert versions[checksum]['scored_games'] == 1 and versions[checksum]['metrics']['accuracy'] == 0
        assert versions['b' * 64]['scored_games'] == 1 and versions['b' * 64]['metrics']['accuracy'] == 1
        assert auth.prediction_snapshot(99) == legacy


def check_prospective_live_capture():
    today = datetime.now(timezone.utc).date().isoformat()
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'audit.sqlite3'):
        prediction = {'game_date': today, 'home': 'HOM', 'away': 'AWY', 'home_name': 'Home',
            'away_name': 'Away', 'winner': 'HOM', 'winner_name': 'Home', 'home_probability': .6}
        auth.record_prediction(1, prediction, 'FUT')
        def capture(state='LIVE', period=1, remaining=900, home=0, away=0, probability=.6, day=today):
            return auth.record_live_estimate(1, day, state, period, remaining, home, away, probability, 'a' * 64)
        assert capture()
        assert not capture(probability=.9)  # first probability is immutable
        assert capture(remaining=600, home=1, probability=.7)
        assert not capture(state='OFF')
        assert not capture(state='FUT')
        assert not capture(period=3, remaining=0, home=1)
        assert not capture(period=4, home=1)
        assert not capture(day=(datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat())
        for probability in (float('nan'), float('inf'), -1, 2):
            try:
                capture(probability=probability)
                raise AssertionError('Invalid probability was stored')
            except auth.AuthError:
                pass
        before = prospective_study(auth.DB_PATH)
        assert before['live_states']['saved_states'] == 2 and before['live_states']['scored_states'] == 0
        auth.finalize_prediction(1, 'HOM')
        assert not capture(remaining=300, home=2, probability=.9)
        report = prospective_study(auth.DB_PATH)
        assert report['live_states']['scored_games'] == 1 and report['live_states']['scored_states'] == 2
        with sqlite3.connect(auth.DB_PATH) as connection:
            assert connection.execute('SELECT home_probability FROM live_estimates ORDER BY bucket').fetchall() == [(.6,), (.7,)]


if __name__ == '__main__':
    check_metrics()
    check_promotion_policy()
    check_reference_and_input_capture()
    check_source_drift()
    check_cleaning_repairs_and_conflicts()
    check_tie_aware_elo()
    check_goalie_cutoff()
    check_training_matches_serving()
    check_wider_validation()
    check_validation_only_selection()
    check_incumbent_refit_preserves_winner_accuracy()
    check_extended_inputs_cutoff()
    check_strength_inputs_and_daily_scoring()
    check_prospective_live_capture()
    check_pregame_model_versions()
    print('Calibration, game-level uncertainty, preserved samples, read-only prospective scoring and serving cutoffs: OK')
