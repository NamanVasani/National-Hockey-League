"""'Tested on past games' summary for the Goal prediction page (the live NHL goal model, nhl_goal_model.py).

Same walk-forward protocol as research/goal_model_eval_2026_12.py: the model is refitted every week using only games
that finished before that week, then predicts that week's games. Held-out seasons 2023-24, 2024-25, 2025-26 (the
half-life of 120 days was chosen on 2022-23), plus the current season so far as a separate, equally honest check.
Writes docs/goal_model_backtest_2026_12.json, which the app shows on /goal-prediction and /goal-performance.

Run:  .venv/bin/python research/goal_backtest_2026_12.py
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import nhl_goal_model as gm  # noqa: E402
from goal_model_eval_2026_12 import history  # noqa: E402

HELD_OUT, CURRENT, HALF_LIFE = [20232024, 20242025, 20252026], 20262027, 120.0
OUT = ROOT / 'docs' / 'goal_model_backtest_2026_12.json'


def walk_forward(games, seasons):
    rest = gm.back_to_back(games)
    targets = [g for g in games if g['season'] in seasons]
    weeks = sorted({gm._day(g) - timedelta(days=gm._day(g).weekday()) for g in targets})
    rows = []
    for week in weeks:
        params = gm.fit(games, week, half_life=HALF_LIFE, rest=rest)  # games strictly before this week only
        for g in (g for g in targets if week <= gm._day(g) < week + timedelta(days=7)):
            b2b = rest[(str(g['game_id']), 'home')], rest[(str(g['game_id']), 'away')]
            forecast = gm.forecast(params, g['home'], g['away'], *b2b)
            rows.append({'game_id': str(g['game_id']), 'date': gm._day(g).isoformat(), 'season': g['season'],
                         'home': g['home'], 'away': g['away'], 'home_name': g.get('home_name') or g['home'],
                         'away_name': g.get('away_name') or g['away'],
                         'predicted': [int(v) for v in forecast['score']], 'actual': [g['home_score'], g['away_score']],
                         'fitted_through': (week - timedelta(days=1)).isoformat()})
    return rows


def summary(rows):
    if not rows:
        return None
    p = np.asarray([r['predicted'] for r in rows])
    a = np.asarray([r['actual'] for r in rows])
    return {'games': len(rows), 'first_date': rows[0]['date'], 'last_date': rows[-1]['date'],
            'exact_score': round(float((p == a).all(1).mean()), 4),
            'winner': round(float(((p[:, 0] > p[:, 1]) == (a[:, 0] > a[:, 1])).mean()), 4),
            'goals_off_per_team': round(float(np.abs(p - a).mean()), 3),
            'total_goals_off': round(float(np.abs(p.sum(1) - a.sum(1)).mean()), 3)}


def main():
    games = history()
    held = walk_forward(games, HELD_OUT)
    now = walk_forward(games, [CURRENT])
    examples = []
    # A fair, unpicked sample: 12 games spread evenly over the whole season (newest first),
    # so the right/wrong mix matches the season average instead of one lucky or unlucky night.
    step = max(1, len(now) // 12)
    for r in now[::-1][::step][:12]:
        h, a = r['predicted']
        x, y = r['actual']
        examples.append({**{k: r[k] for k in ('date', 'home', 'away', 'home_name', 'away_name', 'predicted', 'actual')},
                         'exact': [h, a] == [x, y], 'winner_right': (h > a) == (x > y),
                         'goals_off': abs(h - x) + abs(a - y)})
    report = {'model': gm.POLICY, 'half_life_days': HALF_LIFE,
              'method': ('Refitted every week on games that finished before that week, then scored on that week. '
                         'Nothing from a tested game or later was used to predict it.'),
              'held_out_seasons': HELD_OUT, 'held_out': summary(held), 'this_season': summary(now),
              'examples': examples, 'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
    OUT.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ('held_out', 'this_season')}, indent=1))


if __name__ == '__main__':
    main()
