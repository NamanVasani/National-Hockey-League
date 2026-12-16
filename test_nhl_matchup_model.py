"""Team/venue alignment, chronological fitting and later-outcome isolation."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor

from goal_features import score_features
from nhl_matchup_model import matchup_rows, fit_matchup, evaluate, prior_xg
from nhl_test_fixtures import match


class MatchupModelChecks(TestCase):
    def test_xg_is_lagged_by_league_day_and_missing_recent_games_are_not_skipped(self):
        games = [{**match(i), 'home': 'a', 'away': 'b'} for i in range(40)]
        records = [{'game_id': game['game_id'], 'side': side, 'xg_for': 2., 'xg_against': 2.,
                    'regulation_goals_for': 2, 'regulation_goals_against': 2}
                   for game in games for side in ('home', 'away')]
        frame = pd.DataFrame(records)
        features = prior_xg(games, frame)
        self.assertTrue(np.isnan(features[29]).all())
        np.testing.assert_equal(features[30, :, 0], [2., 2.])
        changed = frame.copy(); changed.loc[changed.game_id == '39', 'xg_for'] = 10000
        np.testing.assert_equal(prior_xg(games, changed), features)
        same_day = {**games[-1], 'game_id': 'same-day'}
        extended = prior_xg([*games, same_day], frame)
        np.testing.assert_equal(extended[-1], extended[-2])
        missing = frame[~frame.game_id.isin([str(i) for i in range(30, 40)])]
        later = [{**match(50 + i), 'home': 'a', 'away': 'b'} for i in range(35)]
        self.assertTrue(np.isnan(prior_xg([*games, *later], missing)[-1]).all())

    def test_team_rows_stay_aligned_with_targets_and_unseen_teams_work(self):
        games = [match(i) for i in range(512)]
        values, actual, games, _ = score_features(games, 'nhl')
        rows = matchup_rows(games, values)
        self.assertEqual(rows.loc[0, 'attack_team'], games[0]['home'])
        self.assertEqual(rows.loc[1, 'attack_team'], games[0]['away'])
        self.assertEqual(rows.loc[0, 'defence_team'], rows.loc[1, 'attack_team'])
        self.assertEqual(rows.loc[0, 'is_home'], 1)
        self.assertEqual(rows.loc[1, 'is_home'], 0)
        self.assertEqual(rows.loc[0, 'elo_difference'], -rows.loc[1, 'elo_difference'])
        days = np.array([game['game_date'] for game in games], dtype='datetime64[D]')
        training = np.arange(len(games)) < 400
        rows.loc[np.repeat(~training, 2), 'attack_team'] = 'unseen-test-team'
        result = fit_matchup(rows, actual, days, training, ~training, .01)
        self.assertEqual(result.shape, (112, 2))
        self.assertTrue(np.isfinite(result).all())
        with self.assertRaisesRegex(ValueError, 'precede'):
            fit_matchup(rows, actual, days, ~training, training, .01)

    def test_later_test_results_cannot_select_the_model(self):
        games = []
        for year in range(2016, 2022):
            for i in range(160):
                day = datetime(year, 9, 1, 12, tzinfo=timezone.utc) + timedelta(days=i)
                games.append({**match(), 'game_id': str(len(games)), 'home': 'a', 'away': 'b',
                              'season': year * 10001 + 1, 'game_date': day.date().isoformat(),
                              'start_time_utc': day.isoformat(), 'home_score': 3 + i % 2, 'away_score': 2})
        xg = pd.DataFrame([{'game_id': game['game_id'], 'side': side, 'xg_for': 2., 'xg_against': 2.,
                           'regulation_goals_for': 2, 'regulation_goals_against': 2}
                          for game in games for side in ('home', 'away')])
        with patch('nhl_matchup_model.official_targets', side_effect=lambda games, actual: actual.copy()):
            original = evaluate(games, DummyRegressor(), xg)
            changed = deepcopy(games)
            for game in changed:
                if game['season'] == original['test_season']:
                    game.update(home_score=20, away_score=10)
            later = evaluate(changed, DummyRegressor(), xg)
        self.assertEqual(original['selected'], later['selected'])
        self.assertEqual(original['validation'], later['validation'])
        self.assertEqual(original['validation_checks'], later['validation_checks'])
        self.assertNotEqual(original['test'], later['test'])
        self.assertFalse(original['activated'])


if __name__ == '__main__':
    main()
