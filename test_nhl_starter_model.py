"""Verified starter identities, strictly prior goalie form, shadow capture and guarded training."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
import joblib
from sklearn.dummy import DummyRegressor

import auth
from goal_prediction import GoalPrediction
from nhl_probability_trial import resolve
from nhl_starter_model import (validate_stats, GoalieHistory, aligned_stats, evaluate, capture_shadow, progress,
                               SIDE_FEATURES, runtime, refresh_current)
from test_nhl_pregame import fixture, NOW, Clock
from nhl_test_fixtures import match
from update_data import atomic_json


def appearance(game_id=2026020235, day='2026-11-01', player=1, home=True):
    return {'gameId': game_id, 'gameDate': day, 'playerId': player, 'gamesStarted': 1, 'gamesPlayed': 1,
            'goalieFullName': 'Home Goalie' if home else 'Away Goalie', 'homeRoad': 'H' if home else 'R',
            'teamAbbrev': 'BOS' if home else 'VGK', 'opponentTeamAbbrev': 'VGK' if home else 'BOS',
            'saves': 28, 'shotsAgainst': 30, 'goalsAgainst': 2, 'timeOnIce': 3600}


class StarterChecks(TestCase):
    def test_source_counts_are_complete_and_ambiguous_performance_is_explicitly_missing(self):
        row = appearance(); payload = {'data': [row], 'total': 1}; before = deepcopy(payload)
        rows, withheld = validate_stats(payload, 20262027)
        self.assertEqual(payload, before); self.assertTrue(rows[0]['stats_verified']); self.assertFalse(withheld)
        bad = {**row, 'goalsAgainst': 3}
        rows, withheld = validate_stats({'data': [bad], 'total': 1}, 20262027)
        self.assertFalse(rows[0]['stats_verified']); self.assertIn(str(row['gameId']), withheld)
        for broken in ({'data': [row], 'total': 2}, {'data': [row, row], 'total': 2},
                       {'data': [{**row, 'gamesStarted': None}], 'total': 1},
                       {'data': [{**row, 'gameId': 2026030001}], 'total': 1}):
            with self.assertRaises(ValueError):
                validate_stats(broken, 20262027)

    def test_same_day_and_future_counts_never_enter_goalie_features_and_missing_games_occupy_the_window(self):
        rows = [appearance(2026020001+i, f'2026-10-{i+1:02}', player=1) for i in range(30)]
        rows.append(appearance(2026020031, '2026-10-31', player=1))
        history = GoalieHistory(rows)
        before = history.features('2026-10-30', [1, 2])
        changed = deepcopy(rows)
        for row in changed:
            if row['gameDate'] >= '2026-10-30':
                row.update(saves=0, shotsAgainst=100, goalsAgainst=100)
        np.testing.assert_equal(before, GoalieHistory(changed).features('2026-10-30', [1, 2]))
        changed[28]['stats_verified'] = False
        values = GoalieHistory(changed).features('2026-10-30', [1, 2])
        self.assertEqual(values[5], 29); self.assertEqual(values[6], 1)
        self.assertEqual(len(values), 2*len(SIDE_FEATURES))
        self.assertTrue(np.isfinite(values).all())
        self.assertEqual(history.identity('HOME GÓALIE', '2026-11-01'), 1)
        with self.assertRaises(ValueError):
            history.identity('Unknown Player', '2026-11-01')
        with self.assertRaises(ValueError):
            history.identity('Home Goalie', '2026-10-01')
        with self.assertRaises(ValueError):
            GoalieHistory([appearance(player=1), appearance(player=2)]).identity('Home Goalie', '2026-11-02')

    def test_starters_are_explicit_not_inferred_from_saves_or_playing_time(self):
        game = {**fixture(), 'home_score': 3, 'away_score': 2}
        rows = [appearance(), appearance(player=2, home=False)]
        starters, _, rejected = aligned_stats([game], rows)
        self.assertFalse(starters)  # Wrong game date cannot quietly match.
        for row in rows:
            row['gameDate'] = game['game_date']
        starters, _, rejected = aligned_stats([game], rows)
        self.assertEqual(starters[str(game['game_id'])], [1, 2]); self.assertFalse(rejected)
        rows[0]['gamesStarted'] = 0
        starters, _, rejected = aligned_stats([game], rows)
        self.assertFalse(starters); self.assertIn(str(game['game_id']), rejected)

    def test_later_test_outcomes_cannot_change_validation_or_qualification(self):
        games, rows = [], []
        for year in range(2017, 2023):
            for i in range(160):
                day = datetime(year, 9, 1, 12, tzinfo=timezone.utc)+timedelta(days=i)
                game_id = year*1000000+20000+i
                game = {**match(), 'game_id': str(game_id), 'home': 'BOS', 'away': 'VGK',
                        'season': year*10001+1, 'game_date': day.date().isoformat(),
                        'start_time_utc': day.isoformat(), 'home_score': 3+i%2, 'away_score': 2}
                games.append(game)
                rows.extend([appearance(game_id, game['game_date'], 1), appearance(game_id, game['game_date'], 2, False)])
        _, original = evaluate(games, DummyRegressor(), rows)
        changed = deepcopy(games)
        for game in changed:
            if game['season'] == original['test_season']:
                game.update(home_score=20, away_score=10)
        _, later = evaluate(changed, DummyRegressor(), rows)
        self.assertEqual(original['validation'], later['validation'])
        self.assertEqual(original['checks'], later['checks'])
        self.assertEqual(original['historical_quality_qualified'], later['historical_quality_qualified'])
        self.assertNotEqual(original['test'], later['test']); self.assertFalse(original['activated'])

    def test_shadow_capture_requires_fresh_confirmation_and_preserves_the_reference(self):
        game = fixture(); rows = [appearance(game_id=2026020230), appearance(2026020230, player=2, home=False)]
        context = GoalieHistory(rows)
        reference = DummyRegressor().fit([[0], [1]], [[3.2, 2.2], [3.2, 2.2]])
        candidate = DummyRegressor().fit([[0], [1]], [[4.2, 2.2], [4.2, 2.2]])
        report = {'data_cutoff': '2026-11-01', 'created_at': (NOW-timedelta(hours=2)).isoformat(),
                  'source_release': 'a'*32, 'artifact_sha256': 'b'*64, 'historical_quality_qualified': False,
                  'prospective_trial': {'horizon': 'starter_15_minutes', 'matches': 500}}
        evidence = {'status': 'confirmed', 'captured_at': NOW.isoformat(),
                    'home': {'starting_goalie': {'name': 'Home Goalie'}},
                    'away': {'starting_goalie': {'name': 'Away Goalie'}}}
        with TemporaryDirectory() as root, patch('nhl_starter_model.datetime', Clock):
            service = GoalPrediction(root=root)
            service.load = Mock(return_value=(None, None, [], lambda game: ([1.]*70, {'home': 35, 'away': 35})))
            path = Path(root)/'starters/seasons/20262027.json'; atomic_json({'fixed': 'source'}, path)
            provenance = {'20262027': {'fetched_at': NOW.isoformat(), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}}
            bundle = ({'reference': reference, 'candidate': candidate}, report, 'c'*64, context, provenance)
            with patch('nhl_starter_model.runtime', return_value=bundle), patch.object(auth, 'pregame_evidence', return_value={'status': 'unavailable'}) as source:
                capture_shadow(service, game)
                with service.ledger() as connection:
                    self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0], 0)
                source.return_value = evidence
                capture_shadow(service, game); capture_shadow(service, game)
                with service.ledger() as connection:
                    frozen = json.loads(connection.execute('SELECT payload FROM score_horizons').fetchone()[0])
                    self.assertEqual(frozen['score'], [4, 2]); self.assertEqual(frozen['reference_score'], [3, 2])
                    self.assertEqual(frozen['confirmed_goalie_ids'], [1, 2])
                    self.assertEqual(connection.execute('SELECT count(*) FROM score_picks').fetchone()[0], 0)
                    resolve(connection, [{**game, 'state': 'OFF', 'home_score': 4, 'away_score': 1}])
                    self.assertEqual(json.loads(connection.execute('SELECT payload FROM score_horizons').fetchone()[0]), frozen)
                status = progress(service)
                self.assertEqual(status['settled'], 1); self.assertEqual(status['captured'], 1)
                self.assertFalse(status['auto_promotion']); self.assertNotIn('fixed_review', status)
                self.assertEqual(status['interim_metrics']['starter_aware']['games'], 1)

    def test_api_history_normalizes_counts_without_truncating_fractional_goals(self):
        game = pd.DataFrame([{'game_id': 2026020001, 'season': 20262027, 'type': 'R',
            'date_time_GMT': '2026-10-01T12:00:00Z', 'home_team_id': 1, 'away_team_id': 2,
            'home_goals': 3., 'away_goals': 2., 'venue_time_zone_offset': 0}])
        people = pd.DataFrame([{'team_id': i, 'abbreviation': side, 'teamName': side} for i, side in ((1, 'BOS'), (2, 'VGK'))])
        teams = pd.DataFrame([{'game_id': 2026020001, 'team_id': i, 'shots': 30, 'powerPlayGoals': 0,
            'powerPlayOpportunities': 2, 'faceOffWinPercentage': 50, 'goals': 3 if i == 1 else 2,
            **{key: 0 for key in ('hits', 'blocked', 'pim', 'giveaways', 'takeaways')}} for i in (1, 2)])
        goalies = pd.DataFrame([{'game_id': 2026020001, 'team_id': i, 'saves': 28, 'shots': 30,
             'evenShotsAgainst': 30, 'powerPlayShotsAgainst': 0, 'shortHandedShotsAgainst': 0} for i in (1, 2)])
        from nhl_goal_history import normalize
        registry = [{'id': 2026020001, 'season': 20262027, 'gameType': 2, 'gameStateId': 7,
            'homeScore': 3, 'visitingScore': 2, 'period': 3, 'homeTeamId': 1,
            'visitingTeamId': 2, 'gameDate': '2026-10-01'}]
        payload = {'season': 20262027, 'registry': registry, 'reports': {}}
        with patch('nhl_goal_history.parse_season', return_value=(game, teams, goalies, people)):
            result = normalize(payload)[0]
            self.assertIs(type(result['home_score']), int); self.assertIs(type(result['away_score']), int)
            game.loc[0, 'home_goals'] = 3.5
            with self.assertRaisesRegex(ValueError, 'score sources disagree'):
                normalize(payload)

    def test_artifact_checksum_is_checked_before_loading_and_current_cache_can_repair(self):
        import nhl_starter_model as module
        with TemporaryDirectory() as root, patch('nhl_starter_model.datetime', Clock):
            directory = Path(root)/'starters'; directory.mkdir()
            path = directory/'model.joblib'; joblib.dump({'reference': DummyRegressor(), 'candidate': DummyRegressor()}, path)
            report = {'artifact_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                      'code_sha256': hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()}
            atomic_json(report, directory/'model.json')
            (directory/'model.json.sha256').write_text(hashlib.sha256((directory/'model.json').read_bytes()).hexdigest())
            payload = {'total': 1, 'data': [appearance()]}
            atomic_json({'fetched_at': NOW.isoformat(), 'payload': payload}, directory/'seasons/20262027.json')
            service = GoalPrediction(root=root); service.load = Mock(return_value=(None, {'version': 'test'}, [], None))
            self.assertIsNotNone(runtime(service))
            path.write_bytes(b'corrupt artifact')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                runtime(service)
            (directory/'seasons/20262027.json').write_text('{')
            with patch('nhl_starter_model.fetch_json', return_value=payload) as fetch:
                status = refresh_current(directory)
                self.assertEqual(status['state'], 'fresh'); self.assertEqual(fetch.call_count, 1)
                refresh_current(directory); self.assertEqual(fetch.call_count, 1)


if __name__ == '__main__':
    main()
