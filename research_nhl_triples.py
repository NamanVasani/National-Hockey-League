"""All unique equal-weight three-model NHL combinations on saved development predictions."""
import hashlib
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from goal_performance import score_quality
from research_nhl_combined import evaluate
from research_nhl_pairs import comparisons
from update_data import PROJECT_DIR, atomic_json


def main():
    source = PROJECT_DIR / 'data/evaluations/nhl-combined-models-20261117'
    output = PROJECT_DIR / 'data/evaluations/nhl-all-triples-20261117'
    if output.exists():
        raise ValueError('Do not overwrite completed research.')
    names = json.loads((source / 'experiment-spec.json').read_bytes())['models']
    assert len(names) == 9 and len(set(names)) == 9
    output.mkdir(parents=True, mode=0o700)
    spec = {'models': names, 'combinations': 84, 'weights': 'One third per model, average goal rates before score selection.',
            'period': '2020–21 and 2021–22 chronological development',
            'success_rule': 'Both exact OR one exact and the other within one; both off by one fails.',
            'source_predictions_sha256': hashlib.sha256((source / 'development-predictions.npz').read_bytes()).hexdigest(),
            'new_training': False, 'confirmation_accessed': False, 'final_holdout_accessed': False, 'activated': False}
    atomic_json(spec, output / 'experiment-spec.json')
    (output / 'run-source.py').write_bytes(Path(__file__).read_bytes())
    with np.load(source / 'development-predictions.npz') as saved:
        actual = saved['actual']
        rates = {name: saved[name] for name in names}
    assert actual.shape == (2150, 2) and all(value.shape == actual.shape for value in rates.values())
    rows = []
    with threadpool_limits(limits=1):
        reference = evaluate(actual, rates['incumbent'])
        for members, values in comparisons(rates, (3,)):
            report = evaluate(actual, values, combined=True)
            successes = report['exact_correct'] + report['near_correct']
            assert successes + report['missed'] == len(actual)
            row = {'models': list(members), 'matches_tested': len(actual), 'successful': successes,
                   'failed': report['missed'], 'success_percentage': 100 * report['combined_accuracy'],
                   'exact': report['exact_correct'], 'near_correct': report['near_correct'],
                   'guards': score_quality(report, reference), 'metrics': report}
            rows.append(row)
            print(' + '.join(members), 'Successful:', successes, 'Failed:', row['failed'],
                  'Success rate:', f'{row["success_percentage"]:.2f}%', flush=True)
    assert len(rows) == len({tuple(row['models']) for row in rows}) == 84
    atomic_json({**spec, 'rows': rows, 'reference': reference}, output / 'results.json')
    with (output / 'all-results.txt').open('w') as stream:
        stream.write('NHL HISTORICAL DEVELOPMENT ONLY — 2020–21 and 2021–22\n'
                     'Each three-model combination uses equal weights. Success follows the user rule.\n'
                     'Not verified live five-hour accuracy. No models activated.\n\n')
        for index, row in enumerate(sorted(rows, key=lambda item: -item['successful']), 1):
            stream.write(f'{index}. ' + ' + '.join(row['models']) + '\n'
                         f'Matches tested: {row["matches_tested"]:,}\n'
                         f'Successful predictions: {row["successful"]:,}\n'
                         f'Failed predictions: {row["failed"]:,}\n'
                         f'Success rate: {row["success_percentage"]:.2f}%\n\n')


if __name__ == '__main__':
    main()
