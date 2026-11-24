"""NHL-only chronological model-family search for the combined-success rule."""
import gzip
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, score_day, score_features
from goal_performance import score_quality
from nhl_five_hour import fingerprints, load_protocol
from research_goal_prediction import candidates, fit_predict
from research_nhl_combined import evaluate
from update_data import PROJECT_DIR, atomic_json

DEVELOPMENT = (20202021, 20212022)
CONFIRMATION = 20232024
BLENDS = {'poisson_boost_blend': ('poisson', 'poisson_boosting'),
          'poisson_recent_blend': ('poisson', 'ridge_two_year_half_life')}


def select(reports):
    best = max(reports, key=lambda key: reports[key]['combined_accuracy'])
    guards = {key: score_quality(row, reports['incumbent:mode']) for key, row in reports.items()}
    qualified = [key for key in reports if guards[key]['accepted']]
    eligible = max(qualified, key=lambda key: reports[key]['combined_accuracy'])
    return best, eligible, guards


def main():
    output = PROJECT_DIR / 'data/evaluations/nhl-combined-models-20261117'
    if output.exists():
        raise ValueError('Do not overwrite an evaluated study.')
    protocol = load_protocol(PROJECT_DIR / 'data/goals')
    assert protocol['code_sha256'] == fingerprints()
    release = PROJECT_DIR / 'data/goals/nhl/nhl/releases' / protocol['release']
    assert all(hashlib.sha256((release / name).read_bytes()).hexdigest() == digest
               for name, digest in protocol['files'].items())
    templates = candidates(joblib.load(release / 'model.joblib')['pregame'])
    output.mkdir(parents=True, mode=0o700)
    spec = {'objective': 'One team exact and the other within one goal; includes both exact, excludes both off by one.',
            'development_seasons': DEVELOPMENT, 'confirmation_season': CONFIRMATION,
            'models': list(templates), 'equal_weight_blends': BLENDS,
            'decisions': ['mode', 'combined'], 'selection_metric': 'combined_accuracy',
            'activation': False, 'final_holdout_accessed': False,
            'note': 'Revisited earlier-season research; no prospective five-hour accuracy claim.'}
    atomic_json(spec, output / 'experiment-spec.json')
    (output / 'run-source.py').write_bytes(Path(__file__).read_bytes())
    history = json.loads(gzip.decompress((release / 'history.json.gz').read_bytes()))
    history = [game for game in history if game['season'] <= CONFIRMATION]
    x, actual, games, _ = score_features(history, 'nhl')
    seasons = np.array([game['season'] for game in games])
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    supported = (x[:, 3] >= MIN_SAMPLES) & (x[:, 7] >= MIN_SAMPLES)
    saved, targets, folds = {}, [], []
    with threadpool_limits(limits=1):
        for season in DEVELOPMENT:
            testing = supported & (seasons == season)
            targets.append(actual[testing])
            rates, reports = {}, {}
            for name, template in templates.items():
                rates[name] = fit_predict(template, x, actual, days, supported & (seasons < season), testing)
                print('Fitted', season, name, flush=True)
            for name, members in BLENDS.items():
                rates[name] = np.mean([rates[member] for member in members], axis=0)
            for name, values in rates.items():
                saved.setdefault(name, []).append(values)
                for decision in ('mode', 'combined'):
                    reports[name + ':' + decision] = evaluate(actual[testing], values, decision == 'combined')
            folds.append({'season': season, 'reports': reports})
        truth = np.concatenate(targets)
        predictions = {name: np.concatenate(parts) for name, parts in saved.items()}
        reports = {name + ':' + decision: evaluate(truth, values, decision == 'combined')
                   for name, values in predictions.items() for decision in ('mode', 'combined')}
        selected, eligible, guards = select(reports)
        selection = {'best_combined': selected, 'best_passing_five_guards': eligible,
                     'development': reports, 'guards': guards}
        atomic_json(selection, output / 'selection.json')
        np.savez_compressed(output / 'development-predictions.npz', actual=truth, **predictions)
        print('Locked selection', selected, 'guard-eligible', eligible, flush=True)
        testing = supported & (seasons == CONFIRMATION)
        confirmation, confirmation_rates = {}, {}
        def forecast(name):
            if name not in confirmation_rates:
                confirmation_rates[name] = (np.mean([forecast(member) for member in BLENDS[name]], axis=0)
                    if name in BLENDS else fit_predict(templates[name], x, actual, days,
                                                       supported & (seasons < CONFIRMATION), testing))
            return confirmation_rates[name]
        for choice in dict.fromkeys(('incumbent:mode', 'poisson:combined', selected, eligible)):
            name, decision = choice.split(':')
            confirmation[choice] = evaluate(actual[testing], forecast(name), decision == 'combined')
        np.savez_compressed(output / 'confirmation-predictions.npz', actual=actual[testing], **confirmation_rates)
    assert protocol['code_sha256'] == fingerprints()
    result = {**spec, **selection, 'folds': folds, 'confirmation': confirmation,
              'confirmation_guards': {key: score_quality(value, confirmation['incumbent:mode'])
                                      for key, value in confirmation.items()},
              'maximum_input_season': int(seasons.max()), 'activated': False}
    atomic_json(result, output / 'results.json')
    print(json.dumps({'selected': selected, 'eligible': eligible, 'confirmation': confirmation,
                      'confirmation_guards': result['confirmation_guards']}, indent=2))


if __name__ == '__main__':
    main()
