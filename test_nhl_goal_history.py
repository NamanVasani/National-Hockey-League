"""API history freshness, atomic failure and goal-only integration."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

from goal_prediction import GoalPrediction
from nhl_goal_history import collect, history, normalize
from update_data import REPORTS, atomic_json


class ApiGoalHistoryChecks(TestCase):
    def test_reference_report_failure_does_not_hide_the_fixture_board(self):
        with TemporaryDirectory() as root:
            predictor = Mock()
            predictor.fixtures_with_freshness.return_value = ([], False)
            service = GoalPrediction(nhl_predictor=lambda: predictor, root=root)
            with patch.object(service, 'load', side_effect=RuntimeError('unreadable reference')):
                board = service.board('nhl', 'nhl', '2026-11-05')
            self.assertEqual(board['games'], [])
            self.assertIsNone(board['training_check'])
            self.assertFalse(board['qualified_model_active'])

    def test_goal_history_never_reads_csv_and_other_sports_keep_their_provider(self):
        with TemporaryDirectory() as root, patch('nhl_goal_history.history', return_value=[]) as api, \
                patch('pandas.read_csv', side_effect=AssertionError('CSV accessed')):
            hub = Mock()
            service = GoalPrediction(hub=hub, root=root)
            self.assertEqual(service.history('nhl', 'nhl'), [])
            api.assert_called_once_with(Path(root) / 'api-history')
            service.history('football', 'eng.1')
            hub.history.assert_called_once_with('football', 'eng.1')

    def test_empty_season_is_valid_but_missing_completed_games_are_rejected(self):
        payload = {'season': 20262027, 'registry': [], 'reports': {key: [] for key in REPORTS}}
        self.assertEqual(normalize(payload), [])
        payload['registry'] = [{'id': 2026020001, 'season': 20262027, 'gameType': 2,
            'gameStateId': 7, 'homeScore': 3, 'visitingScore': 2, 'period': 3,
            'homeTeamId': 1, 'visitingTeamId': 2, 'gameDate': '2026-10-01'}]
        with self.assertRaisesRegex(ValueError, 'registry differ'):
            normalize(payload)

    def test_failed_refresh_preserves_previous_snapshot(self):
        with TemporaryDirectory() as root:
            path = Path(root) / 'sources/20262027.json'
            atomic_json({'previous': True}, path)
            original = path.read_bytes()
            with patch('nhl_goal_history.fetch_season_games', return_value=[]), \
                    patch('nhl_goal_history.fetch_report', return_value=[]), \
                    patch('nhl_goal_history.normalize', side_effect=ValueError('incomplete')):
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    collect(20262027, root, refresh=True)
            self.assertEqual(path.read_bytes(), original)

    def test_current_cache_refreshes_hourly_and_validates_season_identity(self):
        with TemporaryDirectory() as root, patch('nhl_goal_history.current_season', return_value=20262027), \
                patch('nhl_goal_history.season_range', return_value=[20262027]), \
                patch('nhl_goal_history.normalize', return_value=[]) as check, \
                patch('nhl_goal_history.collect') as fetch:
            path = Path(root) / 'sources/20262027.json'
            payload = {'season': 20262027, 'fetched_at': datetime.now(timezone.utc).isoformat()}
            atomic_json(payload, path)
            self.assertEqual(history(root), [])
            fetch.assert_not_called(); check.assert_called_once_with(payload)
            payload['fetched_at'] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            atomic_json(payload, path)
            fetch.return_value = path
            history(root)
            fetch.assert_called_once_with(20262027, root, refresh=True)
            payload['season'] = 20252026
            atomic_json(payload, path)
            with self.assertRaisesRegex(ValueError, 'another season'):
                history(root)

    def test_season_rollover_refreshes_an_incomplete_previous_season(self):
        with TemporaryDirectory() as root, patch('nhl_goal_history.current_season', return_value=20262027), \
                patch('nhl_goal_history.season_range', return_value=[20252026]), \
                patch('nhl_goal_history.normalize', return_value=[]), \
                patch('nhl_goal_history.collect') as fetch:
            path = Path(root) / 'sources/20252026.json'
            atomic_json({'season': 20252026, 'fetched_at': '2025-11-01T12:00:00+00:00'}, path)
            fetch.return_value = path
            history(root)
            fetch.assert_called_once_with(20252026, root, refresh=True)


if __name__ == '__main__':
    main()
