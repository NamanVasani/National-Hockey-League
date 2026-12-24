"""Sanity check of the LIVE code path of the 24 Dec 2026 switches against the research numbers.

Live path = adopt_adaptive_win_model.build (production + context + adaptive inputs, NHL.model_inputs column order)
+ nhl_win_adaptive.SeasonWeightedLogistic, refitted every 7 days on games before that week (as the research);
the goal pick = goal model v2 (half-life 90 days, goalie weight 0) following that winner probability, refitted daily.
Serving inputs equal training inputs (test_live_model_switch.py), so these walk-forward numbers are what the live
model would have scored. Research (docs/MODEL_FIX_2026_12.md): winner 54.7 / 62.1 %, goals owner rule 35.5 / 40.5 %.

Run:  .venv/bin/python research/live_switch_sanity_2026_12.py
"""
import json
import sys
import warnings
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import NHL  # noqa: E402
from adopt_adaptive_win_model import build  # noqa: E402
from nhl_win_adaptive import SeasonWeightedLogistic  # noqa: E402
import model_fix_2026_12 as research  # noqa: E402


def main():
    pointer = json.loads((ROOT / 'data' / 'winner_rollback.json').read_text()) if (ROOT / 'data/winner_rollback.json').is_file() \
        else json.loads((ROOT / 'data' / 'active_model.json').read_text())
    _, adaptive = build(ROOT / pointer['data_dir'])
    rows, cols = NHL.model_inputs(adaptive)
    rows = rows[rows.season >= 20092010].sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)
    rows['day'] = pd.to_datetime(rows.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    game, teams, _, _ = NHL.load_and_clean(ROOT / pointer['data_dir'])
    goals = game.drop_duplicates('game_id').set_index('game_id')[['home_goals', 'away_goals']]
    rows = rows.join(goals, on='game_id')
    shots = teams.pivot_table(index='game_id', columns='HoA', values='shots', aggfunc='first')
    rows = rows.join(shots.rename(columns={'home': 'home_shots', 'away': 'away_shots'}), on='game_id')
    out = {'winner': {}, 'goals': {}}
    for season in research.TESTS:
        test = rows[rows.season == season]
        p = pd.Series(np.nan, index=test.index)
        days = sorted(test.day.unique())
        start = days[0]
        while start <= days[-1]:
            end = start + timedelta(days=7)
            block = test[(test.day >= start) & (test.day < end)]
            if len(block):
                train = rows[rows.day < start]
                assert train.day.max() < block.day.min()
                model = SeasonWeightedLogistic().fit(train[cols], train.home_win)
                p.loc[block.index] = model.predict_proba(block[cols])[:, 1]
            start = end
        m = research.win_metrics(rows.loc[p.index], p)
        out['winner'][str(season)] = {k: m[k] for k in ('games', 'accuracy', 'log_loss', 'home_pick_rate')}
        sub = rows[rows.season <= season]
        picks = research.goal_walk(sub, season, research.new_predictor(90., 0., True, True), p)
        g = research.goal_metrics(sub, picks)
        out['goals'][str(season)] = {k: g[k] for k in ('games', 'owner_rule', 'exact', 'team_within_1', 'score_winner_accuracy')}
        print(season, out['winner'][str(season)], out['goals'][str(season)], flush=True)
    (ROOT / 'docs' / 'live_switch_sanity_2026_12.json').write_text(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
