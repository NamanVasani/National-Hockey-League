"""Official starter markers, source identity, observation time and evidence freshness."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import auth
import app
from nhl_pregame import parse_roster, fetch_roster, roster_url, RosterRedirect

NOW = datetime(2026, 11, 2, 18, tzinfo=timezone.utc)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def fixture():
    return {'game_id': 2026020235, 'season': 20262027, 'game_date': '2026-11-02',
            'state': 'PRE', 'home': 'BOS', 'away': 'VGK', 'home_name': 'Boston Bruins',
            'away_name': 'Vegas Golden Knights', 'start_time_utc': (NOW+timedelta(minutes=10)).isoformat()}


def roster_html(game=None):
    game = game or fixture()
    parts = ['<html><table><tr><td><table id="GameInfo"><tr><td>Club Playing Roster</td></tr>',
             '<tr><td>Monday, November 2, 2026</td></tr><tr><td>Game 0235</td></tr></table></td></tr></table>']
    for side, identifier in (('away', 'Visitor'), ('home', 'Home')):
        parts.append(f'<table id="{identifier}"><tr><td>{game[side+"_name"].upper()}<br>Game 10</td></tr></table>')
    for side in ('away', 'home'):
        parts.append('<table><tr><td>#</td><td>Pos</td><td>Name</td></tr>')
        for index in range(20):
            bold = 'bold + italic' if index < 5 or index == 18 else ''
            position = 'G' if index >= 18 else 'D' if index < 6 else 'C'
            parts.append('<tr>'+''.join(f'<td class="{bold}">{value}</td>' for value in
                         (index+1, position, f'{side.upper()} PLAYER {index+1}'))+'</tr>')
        parts.append('</table>')
    parts.append('* Starting Lineup in Bold</html>')
    return ''.join(parts)


class PregameChecks(TestCase):
    def test_failed_feed_status_survives_throttled_checks_until_a_successful_retry(self):
        game = fixture(); game['game_type'] = 'Regular season'
        game['start_time_utc'] = (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
        predictor = app.Predictor.__new__(app.Predictor)
        predictor._quality_checked = predictor.model_sha256 = 'same'
        predictor._input_checked, predictor._input_failures = {}, set()
        predictor.fixtures = Mock(return_value=[game])
        with patch.object(app, 'fetch_json', side_effect=[RuntimeError('feed failed'), {'id': game['game_id']}]) as fetch, \
                patch.object(auth, 'record_pregame_inputs'):
            self.assertEqual(predictor.collect_pregame_inputs()['failed_game_ids'], [game['game_id']])
            self.assertEqual(predictor.collect_pregame_inputs()['failed_game_ids'], [game['game_id']])
            self.assertEqual(fetch.call_count, 2)
            predictor._input_checked.clear(); fetch.side_effect = None; fetch.return_value = {'id': game['game_id']}
            self.assertEqual(predictor.collect_pregame_inputs()['failed_game_ids'], [])

    def test_report_requires_explicit_starters_and_verifies_game_identity(self):
        game = fixture(); raw = roster_html()
        result = parse_roster(raw, game)
        self.assertEqual(result['home']['starting_goalie']['number'], 19)
        self.assertEqual(len(result['away']['players']), 20)
        self.assertEqual(len(result['away']['starting_skaters']), 5)
        for changed in ({'game_id': 2026020236}, {'game_date': '2026-11-03'},
                        {'home_name': 'Another Team'}, {'season': 20252026}):
            with self.assertRaises(ValueError):
                parse_roster(raw, {**game, **changed})
        for changed in (raw.replace('Starting Lineup in Bold', 'Projected lineup'),
                        raw.replace('bold + italic', 'italic'), raw.replace('Game 0235', 'Game 02350'),
                        raw.replace('Club Playing Roster', 'Final'),
                        raw.replace('<td class="bold + italic">19</td>', '<td class="">19</td>')):
            with self.assertRaises(ValueError):
                parse_roster(changed, game)

    def test_fetch_does_not_turn_missing_reports_or_finished_reports_into_confirmation(self):
        game = fixture()
        response = Mock(status=200); response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False); response.headers.get_content_type.return_value = 'text/html'
        response.read.return_value = roster_html().encode()
        with patch('nhl_pregame.build_opener') as factory, patch('nhl_pregame.datetime', Clock):
            factory.return_value.open.return_value = response
            payload = fetch_roster(game)
            self.assertEqual(payload['evidence']['status'], 'confirmed')
            self.assertIsNone(fetch_roster({**game, 'start_time_utc': NOW.isoformat()}))
            factory.return_value.open.side_effect = HTTPError(roster_url(game), 404, '', {}, None)
            self.assertIsNone(fetch_roster(game))
            factory.return_value.open.side_effect = HTTPError(roster_url(game), 503, '', {}, None)
            with self.assertRaises(RuntimeError):
                fetch_roster(game)
        with self.assertRaises(RuntimeError):
            RosterRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example/report')

    def test_only_fresh_matching_checksummed_pregame_observations_are_confirmed(self):
        game = fixture(); raw = roster_html()
        payload = {'id': game['game_id'], 'startTimeUTC': game['start_time_utc'], 'gameState': 'PRE',
                   'home': game['home'], 'away': game['away'], 'game_date': game['game_date'], 'html': raw}
        with TemporaryDirectory() as root, patch.object(auth, 'DB_PATH', Path(root)/'inputs.sqlite3'), patch.object(auth, 'datetime', Clock):
            # A goalieComparison table alone never becomes a confirmed starter.
            auth.record_pregame_inputs(game['game_id'], 'landing', {**payload, 'matchup': {'goalieComparison': {}}})
            self.assertEqual(auth.pregame_evidence(game, NOW)['status'], 'unavailable')
            self.assertTrue(auth.record_pregame_inputs(game['game_id'], 'roster', payload))
            confirmed = auth.pregame_evidence(game, NOW)
            self.assertEqual(confirmed['status'], 'confirmed'); self.assertFalse(confirmed['used_by_model'])
            self.assertNotIn('observedAt', payload)
            self.assertEqual(auth.pregame_evidence(game, NOW+timedelta(minutes=6))['status'], 'unavailable')
            self.assertEqual(auth.pregame_evidence({**game, 'home': 'NYR'}, NOW)['status'], 'unavailable')
            self.assertEqual(auth.pregame_evidence({**game, 'start_time_utc': (NOW+timedelta(minutes=20)).isoformat()}, NOW)['status'], 'unavailable')
            self.assertFalse(auth.record_pregame_inputs(game['game_id'], 'roster', {**payload, 'startTimeUTC': NOW.isoformat()}))
            self.assertTrue(auth.record_pregame_inputs(game['game_id'], 'roster', {**payload, 'html': None}))
            self.assertEqual(auth.pregame_evidence(game, NOW)['status'], 'unavailable')
            with auth._db() as connection:
                connection.execute("UPDATE pregame_inputs SET payload=payload||' ' WHERE source='roster'")
            with self.assertRaisesRegex(ValueError, 'checksum'):
                auth.pregame_evidence(game, NOW)


if __name__ == '__main__':
    main()
