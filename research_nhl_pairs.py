"""All individual NHL rate models and unique equal-weight pairs, development only."""
import csv
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from goal_performance import score_quality
from research_nhl_combined import evaluate
from update_data import PROJECT_DIR, atomic_json


def comparisons(rates, group_sizes=(1, 2)):
    for size in group_sizes:
        for members in combinations(rates, size):
            yield members, np.mean([rates[name] for name in members], axis=0)


def main():
    source = PROJECT_DIR / 'data/evaluations/nhl-combined-models-20261117'
    output = PROJECT_DIR / 'data/evaluations/nhl-all-pairs-20261117'
    if output.exists():
        raise ValueError('Preserve existing results; do not overwrite a completed comparison.')
    names = json.loads((source / 'experiment-spec.json').read_bytes())['models']
    assert len(names) == 9 and len(set(names)) == 9
    output.mkdir(parents=True, mode=0o700)
    spec = {'models': names, 'single_models': 9, 'unique_pairs': 36,
            'pair_policy': 'Equal-weight mean of predicted goal rates, then optimize the combined-success decision.',
            'period': '2020–21 and 2021–22 chronological development',
            'objective': 'Both exact OR one exact and the other within one; both off by one fails.',
            'source_predictions_sha256': hashlib.sha256((source / 'development-predictions.npz').read_bytes()).hexdigest(),
            'new_training': False, 'later_confirmation_accessed': False, 'final_holdout_accessed': False, 'activated': False}
    atomic_json(spec, output / 'experiment-spec.json')
    (output / 'run-source.py').write_bytes(Path(__file__).read_bytes())
    with np.load(source / 'development-predictions.npz') as saved:
        actual = saved['actual']
        rates = {name: saved[name] for name in names}
    assert actual.shape == (2150, 2) and all(value.shape == actual.shape for value in rates.values())
    rows = []
    with threadpool_limits(limits=1):
        reference = evaluate(actual, rates['incumbent'])
        for members, values in comparisons(rates):
            report = evaluate(actual, values, combined=True)
            guards = score_quality(report, reference)
            successes = report['exact_correct'] + report['near_correct']
            assert successes + report['missed'] == len(actual)
            rows.append({'models': list(members), 'kind': 'Single' if len(members) == 1 else 'Pair',
                         'games': len(actual), 'exact': report['exact_correct'], 'near_correct': report['near_correct'],
                         'successes': successes, 'missed': report['missed'],
                         'success_percent': 100 * report['combined_accuracy'],
                         'guards': guards, 'metrics': report})
            print(' + '.join(members), f'{successes}/{len(actual)}', f'{100 * report["combined_accuracy"]:.2f}%', flush=True)
    assert len(rows) == 45 and sum(row['kind'] == 'Single' for row in rows) == 9
    result = {**spec, 'rows': rows, 'reference': reference,
              'note': 'Development comparison only. Ranking these revisited games is not evidence of future five-hour accuracy.'}
    atomic_json(result, output / 'results.json')
    with (output / 'all-accuracies.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['Type', 'Model 1', 'Model 2', 'Games', 'Exact', 'Near-correct', 'Successful', 'Failed', 'Success %', 'Five guards passed'])
        for row in rows:
            writer.writerow([row['kind'], row['models'][0], row['models'][1] if len(row['models']) == 2 else '',
                             row['games'], row['exact'], row['near_correct'], row['successes'], row['missed'],
                             f'{row["success_percent"]:.2f}', sum(row['guards']['checks'].values())])


if __name__ == '__main__':
    main()
