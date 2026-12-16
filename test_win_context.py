"""Context inputs of the winner model: training and live serving must give the same numbers, with no look-ahead."""
import sys
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import nhl_context_features as cf  # noqa: E402
from test_model_study_2026_12 import synthetic  # noqa: E402


def training_rows(game, teams, goalies):
    data = game[['game_id', 'date_time_GMT', 'home_team_id', 'away_team_id']].copy()
    data.attrs['feature_version'] = 'tie_aware_elo_v2'
    return cf.add_context(data, game, teams, goalies).set_index('game_id')


class ContextInputs(unittest.TestCase):
    def setUp(self):
        self.game, self.teams, self.goalies = synthetic(n_games=80)
        self.full = training_rows(self.game, self.teams, self.goalies)

    def test_version_names(self):
        self.assertEqual(self.full.attrs['feature_version'], 'tie_aware_elo_v2+context_v1')
        self.assertTrue(cf.uses_context('tie_aware_elo_v2+context_v1'))
        self.assertFalse(cf.uses_context('tie_aware_elo_v2'))
        self.assertEqual(cf.base_version('tie_aware_elo_v2+context_v1'), 'tie_aware_elo_v2')
        self.assertTrue(np.isfinite(self.full[cf.CONTEXT_COLUMNS].to_numpy(float)).all())

    def test_serving_equals_training_using_only_earlier_games(self):
        checked = 0
        for row in self.game.itertuples():
            if row.Index < 30:
                continue
            earlier = self.game['date_time_GMT'] < row.date_time_GMT
            history = self.game[earlier]
            ids = set(history['game_id'])
            context = cf.ServingContext(history, self.teams[self.teams.game_id.isin(ids)],
                                        self.goalies[self.goalies.game_id.isin(ids)])
            served = context.row(row.home_team_id, row.away_team_id, row.date_time_GMT,
                                 venue_offset=row.venue_time_zone_offset, season=row.season)
            expected = self.full.loc[row.game_id, cf.CONTEXT_COLUMNS]
            for column in cf.CONTEXT_COLUMNS:
                self.assertAlmostEqual(served[column], float(expected[column]), places=6, msg=f'{row.game_id} {column}')
            checked += 1
        self.assertGreater(checked, 40)

    def test_full_history_serves_past_dates_without_later_games(self):
        context = cf.ServingContext(self.game, self.teams, self.goalies)
        row = self.game.iloc[50]
        served = context.row(row.home_team_id, row.away_team_id, row.date_time_GMT,
                             venue_offset=row.venue_time_zone_offset, season=row.season)
        expected = self.full.loc[row.game_id, cf.CONTEXT_COLUMNS]
        for column in cf.CONTEXT_COLUMNS:
            self.assertAlmostEqual(served[column], float(expected[column]), places=6, msg=column)

    def test_changing_a_result_never_changes_that_game_or_earlier_inputs(self):
        teams = self.teams.copy()
        target = 1040
        rows = teams.game_id == target
        teams.loc[rows, ['goals', 'shots']] = [[9, 60], [0, 5]]
        teams.loc[rows, 'won'] = [True, False]
        changed = training_rows(self.game, teams, self.goalies)
        earlier = self.game.loc[self.game.game_id <= target, 'game_id']
        pd.testing.assert_frame_equal(self.full.loc[earlier, cf.CONTEXT_COLUMNS], changed.loc[earlier, cf.CONTEXT_COLUMNS])

    def test_model_inputs_add_context_columns_only_for_context_bundles(self):
        import NHL
        frame = pd.DataFrame({f'home_roll_{c}': [1.0] for c in NHL.BASE_STATS})
        for c in NHL.BASE_STATS:
            frame[f'away_roll_{c}'] = 0.5
        for side in ('home', 'away'):
            frame[f'{side}_season_win_pct'] = .5
            frame[f'{side}_roll_save_pct'] = .9
            frame[f'{side}_roll_even_save_pct'] = .91
            frame[f'{side}_days_rest'] = 2.0
            frame[f'{side}_pregame_elo'] = 1500.0
        frame.attrs['feature_version'] = 'tie_aware_elo_v2'
        _, base = NHL.model_inputs(frame)
        self.assertEqual(len(base), 16)
        frame.attrs['feature_version'] = 'tie_aware_elo_v2+context_v1'
        with self.assertRaises(ValueError):
            NHL.model_inputs(frame)
        for column in cf.CONTEXT_COLUMNS:
            frame[column] = 0.0
        _, extended = NHL.model_inputs(frame)
        self.assertEqual(extended, base + cf.CONTEXT_COLUMNS)


if __name__ == '__main__':
    unittest.main()
