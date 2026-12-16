"""Score-model extensions that live OUTSIDE the fingerprinted NHL sources.

`goal_prediction.py` and `goal_performance.py` are fingerprinted by the permanent NHL fixed pair
(`nhl_fixed_pair.SOURCES` / `data/goals/fixed-pair.json`). Editing them withholds every NHL fixed-pair
forecast, so later features are added here instead: graded-only total-score measures on the score
performance page. (The Champions League team-strength model was removed with the other sports on 2026-12-16.)
"""
import json

import numpy as np

from goal_prediction import GoalPrediction
from score_totals import total_measures


class ScoreService(GoalPrediction):
    """`GoalPrediction` with total-score measures on the performance page."""

    def performance(self, sport, competition, day=None):
        result = super().performance(sport, competition, day)
        # Separate total-score measures over all graded original pregame picks (excluded/pending never count).
        pairs = []
        with self.ledger() as connection:
            for row in connection.execute('SELECT payload, actual FROM score_picks WHERE sport=? AND competition=?',
                                          (sport, competition)):
                actual = json.loads(row['actual']) if row['actual'] else None
                if not isinstance(actual, list):
                    continue
                payload = json.loads(row['payload'])
                score = payload.get('score') or np.floor(np.asarray(payload['expected']) + .5).astype(int).tolist()
                pairs.append((payload.get('expected', score), actual))
        result['totals'] = total_measures(sport, competition, pairs)
        return result
