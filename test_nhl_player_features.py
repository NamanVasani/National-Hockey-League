"""Historical defensive-pair minutes retain their original team attribution."""
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

import numpy as np

from nhl_player_features import FEATURES, PlayerHistory


class PlayerFeatureChecks(TestCase):
    def test_departed_defenders_remain_in_historical_pair_denominator(self):
        with TemporaryDirectory() as root:
            features = Path(root)/'features'; features.mkdir()
            shifts = Path(root)/'shifts'; shifts.mkdir()
            games = []
            for index in range(30):
                game = {'game_id': str(index), 'home': 'A', 'away': 'B',
                        'start_time_utc': f'{date(2025, 1, 1)+timedelta(days=index)}T18:00:00+00:00'}
                games.append(game)
                home = (1, 2, 3, 4) if index < 29 else (3, 4, 5, 6)
                teams = {}
                for side, players in (('home', home), ('away', (7, 8, 9, 10))):
                    teams[side] = {'players': {str(p): {'position': 'D', 'xg': .1, 'goals': 0} for p in players},
                                   'xgf_per_60_regulation': 2., 'xga_per_60_regulation': 2.,
                                   'high_danger_xgf_per_60_regulation': 1., 'high_danger_xga_per_60_regulation': 1.}
                (features/f'{index}.json').write_text(json.dumps({'teams': teams}))
                pairs = {'3:4': 10, '7:8': 10, '9:10': 10, '1:2' if index < 29 else '5:6': 10}
                (shifts/f'{index}.json').write_text(json.dumps({'defensive_pairs_minutes': pairs}))
            active = {'home': [{'id': p, 'position': 'D'} for p in (3, 4, 5, 6)],
                      'away': [{'id': p, 'position': 'D'} for p in (7, 8, 9, 10)]}
            forecast = {**games[-1], 'game_id': 'next', 'start_time_utc': '2025-02-01T18:00:00+00:00'}
            vector, details = PlayerHistory(games, features, [], shifts).features(forecast, active, [100, 101])
            self.assertAlmostEqual(vector[FEATURES.index('home_retained_defensive_pair_fraction')], 310/600)
            self.assertEqual(vector[FEATURES.index('away_retained_defensive_pair_fraction')], 1.)
            self.assertEqual(details['home']['verified_pair_history_games'], 30)
            (features/'29.json').unlink()
            vector, details = PlayerHistory(games, features, [], shifts).features(forecast, active, [100, 101])
            self.assertEqual(details['home']['verified_pair_history_games'], 29)
            self.assertTrue(np.isnan(vector[FEATURES.index('home_retained_defensive_pair_fraction')]))


if __name__ == '__main__':
    main()
