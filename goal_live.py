"""Integer final-score estimates conditioned on verified in-progress game states."""
import re

import numpy as np
from goal_features import final_scores, score_day, nhl_season_masks


def train_remaining(games, values, actual, supported, snapshot_path):
    """Learn remaining goals from observed states, with whole-game date splits."""
    import pandas as pd
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.multioutput import MultiOutputRegressor
    from goal_performance import nhl_live_metrics
    states = pd.read_csv(snapshot_path)
    lookup = {int(game['game_id']): index for index, game in enumerate(games) if str(game['game_id']).isdigit()}
    states = states[states.game_id.isin(lookup)].copy()
    indices = states.game_id.map(lookup).to_numpy(dtype=int)
    states = states.loc[supported[indices]].copy()
    indices = states.game_id.map(lookup).to_numpy(dtype=int)
    current = np.column_stack(((states.total_goals + states.score_diff) / 2,
                               (states.total_goals - states.score_diff) / 2))
    valid = (np.isfinite(current).all(axis=1) & (current >= 0).all(axis=1)
             & (current == np.floor(current)).all(axis=1) & (actual[indices] >= current).all(axis=1)
             & states.seconds_left.between(0, 3600).to_numpy() & states.overtime.isin([0, 1]).to_numpy()
             & ((states.seconds_left.to_numpy() > 0) | (states.overtime.to_numpy() == 1))
             & ((states.overtime.to_numpy() == 0) | (current[:, 0] == current[:, 1])))
    states, indices, current = states.loc[valid].copy(), indices[valid], current[valid]
    if states.game_id.nunique() < 100:
        return None, {'available': False, 'reason': 'Need at least 100 supported complete games with observed live states.'}
    rates = np.column_stack(((values[indices, 0] + values[indices, 5]) / 2,
                             (values[indices, 4] + values[indices, 1]) / 2))
    inputs = np.column_stack((current, states.seconds_left, states.overtime, rates))
    targets = actual[indices] - current
    dates = np.array([score_day(games[index], 'nhl').isoformat() for index in indices])
    before, validation, test = nhl_season_masks(dates, np.ones(len(dates), dtype=bool))
    validation_day, test_day = min(dates[validation]), min(dates[test])
    if min(states.loc[mask].game_id.nunique() for mask in (before, validation, test)) < 10:
        return None, {'available': False, 'reason': 'Need ten whole games in each chronological live-score split.'}
    weight = 1 / states.groupby('game_id').game_id.transform('size').to_numpy()
    def model():
        return MultiOutputRegressor(HistGradientBoostingRegressor(loss='poisson', max_iter=80,
            max_leaf_nodes=15, min_samples_leaf=80, l2_regularization=10, early_stopping=False, random_state=42))
    def error(predicted, mask):
        assert np.isfinite(predicted).all() and (predicted >= 0).all()
        return float(np.average(abs(targets[mask] - predicted).mean(axis=1), weights=weight[mask]))
    candidate = model().fit(inputs[before], targets[before], sample_weight=weight[before])
    validation_remaining = candidate.predict(inputs[validation])
    val_error = error(validation_remaining, validation)
    reference = rates * (states.seconds_left.to_numpy() / 3600)[:, None]
    overtime = states.overtime.to_numpy() == 1
    # Serving uses the prior rate ratio for the single overtime decider.
    ot_rates = np.maximum(rates[overtime], 1e-8)
    reference[overtime] = ot_rates / ot_rates.sum(axis=1, keepdims=True)
    def score(prediction, mask):
        return nhl_live_metrics(actual[indices[mask]], prediction, current[mask],
                                states.overtime.to_numpy()[mask], weight[mask])
    candidate_score, reference_score = score(validation_remaining, validation), score(reference[validation], validation)
    checks = {'remaining_mae': val_error <= error(reference[validation], validation),
              'score_mae': candidate_score['mae'] <= reference_score['mae'],
              'joint_log_loss': candidate_score['joint_log_loss'] <= reference_score['joint_log_loss'],
              'exact_match_accuracy': candidate_score['exact_match_accuracy'] >= reference_score['exact_match_accuracy']}
    accepted = all(checks.values())
    fitted = dates < test_day
    candidate = model().fit(inputs[fitted], targets[fitted], sample_weight=weight[fitted])
    test_remaining = candidate.predict(inputs[test])
    test_error = error(test_remaining, test)
    report = {'available': True, 'accepted': bool(accepted),
        'training_games': int(states.loc[before].game_id.nunique()),
        'validation_games': int(states.loc[validation].game_id.nunique()),
        'historical_test_fit_games': int(states.loc[fitted].game_id.nunique()),
        'final_fit_games': int(states.game_id.nunique()) if accepted else 0,
        'states': len(states), 'test_games': int(states.loc[test].game_id.nunique()), 'test_states': int(test.sum()),
        'validation_start': validation_day, 'test_start': test_day, 'test_mae': test_error,
        'baseline_test_mae': error(reference[test], test), 'validation_mae': val_error,
        'quality_guard': {'policy': 'conditional_live_joint_v3', 'checks': checks,
            'candidate_validation': candidate_score, 'reference_validation': reference_score,
            'test_used_for_selection': False},
        'evaluation_split': 'completed NHL seasons; current season excluded',
        'test_score_metrics': score(test_remaining, test), 'baseline_test_score_metrics': score(reference[test], test),
        'features': ['current_home', 'current_away', 'seconds_left', 'overtime', 'home_prior_rate', 'away_prior_rate'],
        'note': 'Remaining-goal model. Whole games split by date; equal total weight per game. '
                'No final-state inputs. Missing manpower, live shot quality and empty-net snapshots are not invented.'}
    if accepted:
        candidate.fit(inputs, targets, sample_weight=weight)
        return candidate, report
    return None, report


def remaining_fraction(game, sport, competition):
    period, clock = int(game.get('period') or 0), str(game.get('clock', '')).strip()
    if sport in ('nhl', 'basketball'):
        match = re.fullmatch(r'(\d{1,2}):(\d{2})(?:\.\d+)?', clock)
        if period < 1:
            raise ValueError('Waiting for a verified game clock.')
        if match and int(match[2]) < 60:
            seconds = int(match[1]) * 60 + int(match[2])
        elif sport == 'basketball' and re.fullmatch(r'\d{1,2}\.\d+', clock) and float(clock) < 60:
            seconds = float(clock)
        else:
            raise ValueError('Waiting for a verified game clock.')
        if sport == 'nhl':
            if game.get('period_type') == 'SO':
                raise ValueError('A shootout score forecast is unavailable.')
            periods, length = 3, 1200
        else:
            periods, length = 4, 720 if competition == 'nba' else 600
        if seconds > (length if period <= periods else 300):
            raise ValueError('The game clock exceeds its period length.')
        remaining = max(0, periods - period) * length + seconds
        return remaining / (periods * length)
    if sport in ('football', 'rugby'):
        match = re.fullmatch(r'(\d{1,3})(?::(\d{2}))?[\'’]?(?:\+(\d{1,2})[\'’]?)?', clock)
        if not match or (match[2] and int(match[2]) >= 60):
            raise ValueError('Waiting for a verified elapsed match clock.')
        elapsed = int(match[1]) + int(match[2] or 0) / 60 + int(match[3] or 0)
        duration = 90 if sport == 'football' else 80
        end = 120 if sport == 'football' and period in (3, 4) else duration
        remaining = max(0, end - elapsed)
        if period == 1:
            remaining = max(duration / 2, remaining)
        elif sport == 'football' and period == 3:
            remaining = max(15, remaining)
        if sport == 'football' and remaining == 0:
            raise ValueError('Remaining added time is unverified; waiting for a verified clock or confirmed final result.')
        return remaining / duration
    raise ValueError('No verified clock model is available for this sport.')


def live_score(game, sport, competition, prediction, history, learned=None, live_model_version=None):
    current = np.asarray([game['home_score'], game['away_score']], dtype=float)
    expected = np.asarray(prediction['expected'], dtype=float)
    if (current.shape != (2,) or expected.shape != (2,) or not np.isfinite(current).all()
            or not np.isfinite(expected).all() or (current < 0).any() or (current != np.floor(current)).any()):
        raise ValueError('Invalid live scores.')
    if sport in ('tennis', 'volleyball', 'table-tennis'):
        score = final_scores([expected], sport, history, game.get('best_of'), current=current)[0]
        # shortcut: completed sets only, upgrade when verified point-by-point inputs are available.
        method = 'Current completed sets and historical score model; point-by-point inputs unavailable.'
    else:
        fraction = remaining_fraction(game, sport, competition)
        if sport in ('nhl', 'basketball') and (fraction == 0 or
                (sport == 'nhl' and int(game.get('period', 0)) > 3 and current[0] != current[1])):
            raise ValueError('Waiting for the confirmed final result or the next overtime period.')
        if learned is not None and sport == 'nhl':
            if not live_model_version:
                raise ValueError('The learned live model needs its own release version.')
            inputs = [[*current, fraction * 3600 if int(game.get('period', 0)) <= 3 else 0,
                       int(int(game.get('period', 0)) > 3), *prediction.get('prior_rate', expected.tolist())]]
            remaining = np.asarray(learned.predict(inputs))[0]
            if not np.isfinite(remaining).all() or (remaining < 0).any():
                raise RuntimeError('The live score model returned invalid remaining goals.')
            expected = current + remaining
            method = 'Learned remaining-goal model using score, clock, overtime and prior team scoring rates.'
        else:
            expected = current + np.maximum(0, expected) * fraction
            method = 'Current score plus historical scoring rate over the remaining scheduled time.'
        if sport == 'nhl' and int(game.get('period', 0)) > 3:
            from nhl_distribution import probability_grid
            home, away, mass, _ = probability_grid(np.maximum(expected-current, 0), current, sudden_death=True)
            i, j = np.unravel_index(mass.argmax(), mass.shape)
            score = np.array([home[i], away[j]])
            expected = np.array([(mass.sum(axis=1)*home).sum(), (mass.sum(axis=0)*away).sum()])
        else:
            score = final_scores([expected], sport, history, current=current)[0]
    result = dict(prediction)
    result['pregame_model_version'] = prediction.get('pregame_model_version', prediction.get('model_version', 'unknown'))
    result['live_model_version'] = live_model_version if learned is not None and sport == 'nhl' else None
    result['model_version'] = result['live_model_version'] or result['pregame_model_version']
    result.update(score=[int(value) for value in score], kind='live', method=method,
                  current_score=current.astype(int).tolist())
    if sport == 'nhl':
        result['remaining_expected'] = (expected - current).tolist()
        result['score_phase'] = 'overtime' if int(game.get('period', 0)) > 3 else 'regulation'
    result['unavailable_live_features'] = ['live shots / shot quality', 'manpower and penalty time', 'empty-net state']
    return result
