"""NHL combined-success development; never activate models or rewrite forecasts."""
import gzip
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, final_scores, score_day, score_features
from goal_performance import metrics, nhl_match_success, nhl_rate_metrics, nhl_joint_metrics, score_quality
from nhl_distribution import probability_grid
from research_goal_prediction import candidates, fit_predict
from update_data import PROJECT_DIR, atomic_json


def combined_decision(rates):
    home, away, mass, _ = probability_grid(rates)
    success = mass.copy()
    success[1:, :] += mass[:-1, :]
    success[:-1, :] += mass[1:, :]
    success[:, 1:] += mass[:, :-1]
    success[:, :-1] += mass[:, 1:]
    success[home[:, None] == away[None, :]] = -np.inf
    row, column = np.unravel_index(success.argmax(), success.shape)
    return [int(home[row]), int(away[column])]


def evaluate(actual, rates, combined=False):
    points = np.array([combined_decision(row) for row in rates]) if combined else final_scores(rates, 'nhl')
    return {**metrics(actual, points, 1), **nhl_match_success(actual, points),
            **nhl_rate_metrics(actual, rates), **nhl_joint_metrics(actual, rates, points)}


def main():
    output = PROJECT_DIR / 'data/evaluations/nhl-combined-success-20261117'
    if output.exists():
        raise ValueError('Preserve the existing study; choose a new declared experiment directory.')
    output.mkdir(parents=True, mode=0o700)
    spec = {'objective': 'Both exact OR one exact and the other within one; both off by one fails.',
            'development_seasons': [20202021, 20212022], 'confirmation_season': 20222023,
            'candidates': ['incumbent_mode', 'incumbent_combined', 'poisson_mode', 'poisson_combined'],
            'selection': 'Highest development combined success; all five original guards reported separately.',
            'activation': False, 'final_holdout_accessed': False,
            'limits': 'Revisited historical development; not timestamped five-hour prospective evidence.'}
    atomic_json(spec, output / 'experiment-spec.json')
    protocol_path = PROJECT_DIR / 'data/goals/five-hour-trial.json'
    protocol_raw = protocol_path.read_bytes()
    protocol = json.loads(protocol_raw)
    directory = PROJECT_DIR / 'data/goals/nhl/nhl/releases' / protocol['release']
    assert all(hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
               for name, digest in protocol['files'].items())
    history = json.loads(gzip.decompress((directory / 'history.json.gz').read_bytes()))
    history = [game for game in history if game['season'] <= spec['confirmation_season']]
    values, actual, games, _ = score_features(history, 'nhl')
    seasons = np.array([game['season'] for game in games])
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    templates = candidates(joblib.load(directory / 'model.joblib')['pregame'])
    predictions, targets, folds = {}, [], []
    with threadpool_limits(limits=1):
        for season in spec['development_seasons']:
            testing = supported & (seasons == season)
            target = actual[testing]
            targets.append(target)
            fold = {}
            for model in ('incumbent', 'poisson'):
                rates = fit_predict(templates[model], values, actual, days, supported & (seasons < season), testing)
                predictions.setdefault(model, []).append(rates)
                for combined in (False, True):
                    fold[model + ('_combined' if combined else '_mode')] = evaluate(target, rates, combined)
            folds.append({'season': season, 'metrics': fold})
            print('Completed development season', season, flush=True)
        y = np.concatenate(targets)
        development = {model + suffix: evaluate(y, np.concatenate(parts), combined)
                       for model, parts in predictions.items() for suffix, combined in (('_mode', False), ('_combined', True))}
        selected = max(development, key=lambda name: development[name]['combined_accuracy'])
        guards = {name: score_quality(row, development['incumbent_mode']) for name, row in development.items()}
        # Lock the choice before looking at the later development confirmation outcomes.
        atomic_json({'selected': selected, 'development': development, 'guards': guards}, output / 'selection.json')
        testing = supported & (seasons == spec['confirmation_season'])
        confirmation = {}
        for name in dict.fromkeys(('incumbent_mode', selected)):
            model, decision = name.split('_')
            rates = fit_predict(templates[model], values, actual, days, supported & (seasons < spec['confirmation_season']), testing)
            confirmation[name] = evaluate(actual[testing], rates, decision == 'combined')
    assert protocol_raw == protocol_path.read_bytes()
    result = {**spec, 'selected': selected, 'development': development, 'folds': folds,
              'guards': guards, 'confirmation': confirmation,
              'confirmation_guards': score_quality(confirmation[selected], confirmation['incumbent_mode']),
              'activated': False, 'maximum_input_season': int(seasons.max()),
              'source_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    atomic_json(result, output / 'results.json')
    print(json.dumps({'selected': selected, 'development': development, 'guards': guards,
                      'confirmation': confirmation, 'confirmation_guards': result['confirmation_guards']}, indent=2))


if __name__ == '__main__':
    main()
