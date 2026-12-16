"""Walk-forward check of the NHL goal model vs the current fixed pair and a league-average baseline.

Validation season 2022-23 picks the half-life; seasons 2023-24, 2024-25 and 2025-26 are held out.
Every model is refitted weekly on games strictly before the forecast week (no future data).
Usage: python research/goal_model_eval_2026_12.py [output.json]
"""
from collections import Counter
from datetime import timedelta
import gzip
import json
from pathlib import Path
import sys

import joblib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import nhl_goal_model as gm  # noqa: E402
from goal_features import score_features  # noqa: E402
from goal_prediction import baseline, eligible, estimate  # noqa: E402
from nhl_distribution import probability_grid  # noqa: E402
from research_nhl_combined import combined_decision  # noqa: E402

VALIDATION, TEST = [20222023], [20232024, 20242025, 20252026]


def history():
    active = json.loads((ROOT / 'data/goals/nhl/nhl/active.json').read_text())['release']
    raw = (ROOT / 'data/goals/nhl/nhl/releases' / active / 'history.json.gz').read_bytes()
    return eligible(json.loads(gzip.decompress(raw)))


def grid_probability(rates, actual):
    home, away, mass, _ = probability_grid(rates)
    h, a = actual
    return float(mass[h - int(home[0]), a - int(away[0])]) if h <= home[-1] and a <= away[-1] else 0.


def summarize(picks, actual, probabilities):
    picks, actual = np.asarray(picks), np.asarray(actual)
    counts = Counter(f'{h}-{a}' for h, a in picks)
    winner = ((picks[:, 0] > picks[:, 1]) == (actual[:, 0] > actual[:, 1])).mean()
    return {'games': len(picks), 'goal_mae_per_team': float(np.abs(picks - actual).mean()),
            'total_goals_mae': float(np.abs(picks.sum(1) - actual.sum(1)).mean()),
            'exact_score_hit_rate': float((picks == actual).all(1).mean()),
            'winner_accuracy': float(winner),
            'log_loss_exact_score': float(-np.log(np.maximum(probabilities, 1e-12)).mean()),
            'distinct_scorelines': len(counts), 'top_scorelines': counts.most_common(8),
            'top_scoreline_share': counts.most_common(1)[0][1] / len(picks),
            'predicted_total_std': float(picks.sum(1).std()), 'predicted_home_goals_std': float(picks[:, 0].std())}


def run(games, seasons, half_life, include_others=True):
    rest = gm.back_to_back(games)
    values, _, ordered, _ = score_features(games, 'nhl')
    feature_row = {str(g['game_id']): v for g, v in zip(ordered, values)}
    bundle = joblib.load(next((ROOT / 'data/goals/fixed-pair').glob('*/model.joblib')))
    out = {'new': ([], []), 'current': ([], []), 'league_average': ([], [])}
    actual = []
    targets = [g for g in games if g['season'] in seasons]
    weeks = sorted({gm._day(g) - timedelta(days=gm._day(g).weekday()) for g in targets})
    for week in weeks:
        params = gm.fit(games, week, half_life=half_life, rest=rest)
        league = gm.fit(games, week, half_life=10_000, ridge=1e9, rest=rest)  # no team strength = league average
        for g in (g for g in targets if week <= gm._day(g) < week + timedelta(days=7)):
            a = [g['home_score'], g['away_score']]; actual.append(a)
            b2b = rest[(str(g['game_id']), 'home')], rest[(str(g['game_id']), 'away')]
            f = gm.forecast(params, g['home'], g['away'], *b2b)
            out['new'][0].append(f['score']); out['new'][1].append(gm.probability_of(params, g['home'], g['away'], a, *b2b))
            if not include_others:
                continue
            base = gm.forecast(league, g['home'], g['away'])
            out['league_average'][0].append(base['score'])
            out['league_average'][1].append(gm.probability_of(league, g['home'], g['away'], a))
            row = np.asarray([feature_row[str(g['game_id'])]])
            r = (.5 * baseline(row) + .5 * estimate(bundle['weighted_poisson'], row[:, bundle['columns']]))[0]
            out['current'][0].append(combined_decision(r)); out['current'][1].append(grid_probability(r, a))
    return {name: summarize(p, actual, pr) for name, (p, pr) in out.items() if p}


def main():
    games = history()
    tuning = {hl: run(games, VALIDATION, hl, False)['new']['log_loss_exact_score'] for hl in (120, 240, 480)}
    best = min(tuning, key=tuning.get)
    report = {'validation_season': VALIDATION, 'held_out_seasons': TEST, 'half_life_log_loss_validation': tuning,
              'chosen_half_life_days': best, 'held_out': run(games, TEST, best),
              'note': ('The current fixed pair was trained with data through 2026-11-16, so its held-out numbers are '
                       'partly in-sample (an advantage for it). New model and league average are strictly walk-forward.')}
    text = json.dumps(report, indent=1)
    print(text)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text)


if __name__ == '__main__':
    main()
