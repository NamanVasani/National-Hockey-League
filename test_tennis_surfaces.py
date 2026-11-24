from copy import deepcopy
from unittest import TestCase
import numpy as np
from sports import TENNIS_SURFACES, feature_rows, result_policy
from test_sports import match


class TennisSurfaceChecks(TestCase):
    def test_verified_identity_date_and_existing_provider_surface(self):
        for (tournament, venue), (surface, source) in TENNIS_SURFACES.items():
            game = dict(match(sport='tennis'), game_type=tournament, venue=venue, game_date='2026-06-01', surface='unknown')
            mapped = result_policy(game, 'tennis')
            self.assertEqual((mapped['surface'], mapped['surface_source']), (surface, source))
            self.assertEqual(game['surface'], 'unknown')
            self.assertEqual(result_policy(dict(game, game_type='Unverified London tournament'), 'tennis')['surface'], 'unknown')
            self.assertEqual(result_policy(dict(game, game_date='2027-06-01'), 'tennis')['surface'], 'unknown')
            self.assertEqual(result_policy(dict(game, surface='hard'), 'tennis')['surface'], 'hard')

    def test_surface_rating_uses_only_prior_days_and_matching_surface(self):
        games = [dict(match(i, 'tennis'), home='a', away='b', surface='grass', winner='home') for i in range(3)]
        original = np.asarray(feature_rows(games, 'tennis')[0])
        changed = deepcopy(games)
        changed[-1]['winner'] = 'away'
        np.testing.assert_array_equal(original, feature_rows(changed, 'tennis')[0])
        self.assertEqual(original[0, -1], 0)
        self.assertGreater(original[1, -1], 0)
        games[1]['surface'] = 'clay'
        self.assertEqual(feature_rows(games, 'tennis')[0][1][-1], 0)
        games[1]['start_time_utc'] = games[0]['start_time_utc']
        games[1]['surface'] = 'grass'
        self.assertEqual(feature_rows(games, 'tennis')[0][1][-1], 0)

    def test_withdrawn_match_never_becomes_played_result(self):
        game = result_policy(dict(match(sport='tennis'), status_detail='Player withdrawn'), 'tennis')
        self.assertFalse(game['model_eligible'])
        self.assertEqual(game['result_type'], 'no_play')
