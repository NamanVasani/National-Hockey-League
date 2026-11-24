"""Read-only diagnosis of mean estimates versus NHL integer score decoding."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json

import numpy as np
from goal_performance import metrics
from goal_features import final_scores
from update_data import PROJECT_DIR, atomic_json


def diagnose(actual, rates, scores):
    actual, rates, scores = np.asarray(actual), np.asarray(rates), np.asarray(scores)
    metrics(actual, scores, 1)
    if rates.shape != actual.shape or not np.isfinite(rates).all() or (rates < 0).any():
        raise ValueError('Diagnosis needs aligned non-negative finite rate estimates.')
    rounded = np.floor(rates + .5).astype(int)
    reference = final_scores(rates, 'nhl')
    pairs = Counter(map(tuple, scores.tolist()))
    rounded_pairs = Counter(map(tuple, rounded.tolist()))
    buckets = []
    for lower, upper in ((0., 2.5), (2.5, 2.75), (2.75, 3.), (3., 3.25), (3.25, 3.5), (3.5, 4.), (4., np.inf)):
        selected = (rates >= lower) & (rates < upper)
        if selected.any():
            buckets.append({'rate_lower': lower, 'rate_upper': upper if np.isfinite(upper) else None,
                'team_scores': int(selected.sum()), 'mean_rate_parameter': float(rates[selected].mean()),
                'observed_mean_goals': float(actual[selected].mean())})
    return {'games': len(actual), 'modal_pair_2_3_fraction': float(np.isin(scores, [2, 3]).all(axis=1).mean()),
            'rounded_3_3_fraction': float((rounded == [3, 3]).all(axis=1).mean()),
            'mean_rates': rates.mean(axis=0).tolist(), 'mean_actual_goals': actual.mean(axis=0).tolist(),
            'rate_standard_deviation': rates.std(axis=0).tolist(), 'outcome_standard_deviation': actual.std(axis=0).tolist(),
            'squared_residual_over_rate': np.mean((actual - rates)**2 / np.maximum(rates, 1e-8), axis=0).tolist(),
            'stored_points_match_decoder': bool(np.array_equal(reference, scores)),
            'point_pair_counts': [{'home': key[0], 'away': key[1], 'count': count} for key, count in pairs.most_common()],
            'rounded_pair_counts': [{'home': key[0], 'away': key[1], 'count': count} for key, count in rounded_pairs.most_common()],
            'rate_buckets': buckets,
            'interpretation': 'NHL cannot finish tied. Means near three often round to a tie, while the legal '
                'Poisson mode selects a neighbouring lower score. This is a decision-rule effect, not a three-goal cap. '
                'Conditional means naturally vary less than noisy outcomes; that variance gap alone does not prove '
                'underfitting. Residual ratios near one do not justify assuming strong overdispersion. '
                'The rate buckets use Poisson parameters, not the marginal means after conditioning on no tie.'}


def main():
    directory = PROJECT_DIR / 'data/goals/nhl/nhl'
    before = (directory / 'active.json').read_bytes()
    pointer = json.loads(before)
    release = directory / 'releases' / pointer['release']
    raw_report = (release / 'report.json').read_bytes()
    if hashlib.sha256(raw_report).hexdigest() != pointer['report_sha256']:
        raise ValueError('Active report checksum mismatch.')
    report = json.loads(raw_report)
    rows = json.loads(gzip.decompress((release / 'test-predictions.json.gz').read_bytes()))
    result = diagnose([[row['home_score'], row['away_score']] for row in rows],
                      [row['expected'] for row in rows], [row['score'] for row in rows])
    result.update(source_release=pointer['release'], checked_at=datetime.now(timezone.utc).isoformat(),
                  data_cutoff=report['data_cutoff'], future_accuracy_established=False)
    if (directory / 'active.json').read_bytes() != before:
        raise RuntimeError('Active release changed during diagnosis.')
    atomic_json(result, PROJECT_DIR / 'data/evaluations/nhl_goal_diagnosis.json')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
