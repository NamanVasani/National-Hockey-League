"""Shot orientation, outcome leakage exclusions and resumable source validation."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import numpy as np
import pandas as pd
from unittest.mock import Mock

from nhl_shot_quality import collect, geometry, modern_shots, shot_type, fit_forward_shots


class ShotQualityChecks(TestCase):
    def test_forward_shot_models_never_fit_the_feature_season(self):
        history = pd.DataFrame({'season': [20202021, 20212022], 'goal': [0, 1],
                                'distance': [60., 10.], 'angle': [30., 0.], 'shot_type': ['wrist', 'wrist']})
        model = Mock()
        with patch('nhl_shot_quality.make_shot_model', return_value=model):
            self.assertIs(fit_forward_shots(history, 20222023), model)
            model.fit.assert_called_once()
            with self.assertRaisesRegex(ValueError, 'strictly before'):
                fit_forward_shots(history, 20212022)

    def setUp(self):
        self.registry = {'id': 2023020001, 'season': 20232024, 'gameType': 2, 'gameStateId': 7,
                         'homeScore': 1, 'visitingScore': 0, 'homeTeamId': 1, 'visitingTeamId': 2}
        self.play = {'eventId': 1, 'typeDescKey': 'goal', 'homeTeamDefendingSide': 'left',
                     'periodDescriptor': {'number': 1, 'periodType': 'REG'},
                     'details': {'xCoord': 80, 'yCoord': 0, 'eventOwnerTeamId': 1, 'shotType': 'wrist', 'goalieInNetId': 99}}
        self.payload = {'id': self.registry['id'], 'season': self.registry['season'], 'gameType': 2,
                        'gameState': 'OFF', 'homeTeam': {'id': 1, 'score': 1, 'sog': 1},
                        'awayTeam': {'id': 2, 'score': 0, 'sog': 0}, 'plays': [self.play]}

    def test_direction_geometry_and_shot_type_are_consistent_across_old_and_new_formats(self):
        self.assertEqual(geometry(80, 0, 1), (9., 0.))
        self.assertEqual(geometry(-80, 0, -1), (9., 0.))
        self.assertEqual(geometry(-80, 0, 1), (169., 0.))
        self.assertTrue(np.isnan(geometry(80, 0, None)[0]))
        self.assertEqual(shot_type('Wrist Shot'), shot_type('wrist'))
        with self.assertRaises(ValueError):
            geometry(200, 0, 1)
        frame = modern_shots(self.payload, self.registry)
        self.assertEqual(frame.distance.tolist(), [9.])
        self.assertNotIn('strength', frame)
        self.assertNotIn('emptyNet', frame)
        self.assertNotIn('situationCode', frame)

    def test_duplicate_events_conflicts_shootouts_and_incomplete_feeds(self):
        data = deepcopy(self.payload)
        data['plays'].append(deepcopy(self.play))
        self.assertEqual(len(modern_shots(data, self.registry)), 1)
        data['plays'][-1]['details']['xCoord'] = 70
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            modern_shots(data, self.registry)
        data = deepcopy(self.payload); data['homeTeam']['sog'] = 2
        with self.assertRaisesRegex(ValueError, 'coverage'):
            modern_shots(data, self.registry)
        data = deepcopy(self.payload); data['plays'].append({**self.play, 'eventId': 2,
            'periodDescriptor': {'number': 5, 'periodType': 'SO'}})
        self.assertEqual(len(modern_shots(data, self.registry)), 1)
        data['homeTeam']['score'] = 2
        with self.assertRaisesRegex(ValueError, 'identity or final'):
            modern_shots(data, self.registry)

    def test_collection_reuses_verified_cache_and_repairs_corrupt_source(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary); registry = root / 'registry'; registry.mkdir()
            (registry / '20232024.json').write_text(json.dumps({'rows': [self.registry]}))
            with patch('nhl_shot_quality.CACHE', registry), patch('nhl_shot_quality.fetch_json', return_value=self.payload) as fetch:
                self.assertTrue(collect([20232024], root)['complete'])
                self.assertTrue(collect([20232024], root)['complete'])
                self.assertEqual(fetch.call_count, 1)
                source = root / 'official' / f'{self.registry["id"]}.json.gz'
                source.write_bytes(b'interrupted download')
                self.assertTrue(collect([20232024], root)['complete'])
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(json.loads(gzip.decompress(source.read_bytes()))['id'], self.registry['id'])


if __name__ == '__main__':
    main()
