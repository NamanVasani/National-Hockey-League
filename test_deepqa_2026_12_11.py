"""Deep QA 2026-12-11: honest baseline labels, per-account prediction slip, signup input checks, kickoff guard."""
from pathlib import Path
import os
import tempfile
import unittest

import auth
from sports import BASELINE_MIN_PICKS, baseline_check
from sports_validation import prediction_metrics

WEB = Path(__file__).resolve().parent / 'web'


def pick(winner, elo_home=0.5):
    return {'winner': winner, 'home_probability': 0.5, 'away_probability': 0.3, 'draw_probability': 0.2,
            'baselines': {'elo': {'home': elo_home, 'away': 1 - elo_home - 0.1, 'draw': 0.1}}}


class BaselineCheck(unittest.TestCase):
    def check(self, sport, records):
        return baseline_check(sport, records, prediction_metrics(records))

    def test_league_below_always_home_is_labelled_not_hidden(self):
        # The model picks away every time; home wins 60%: worse than always-home.
        records = [(pick('away'), 'home')] * 24 + [(pick('away'), 'away')] * 16
        result = self.check('football', records)
        self.assertEqual(result['verdict'], 'below_baseline')
        self.assertIn('Always pick the home side', result['message'])
        self.assertIn('40.0%', result['message'])

    def test_too_few_picks_are_not_judged(self):
        records = [(pick('away'), 'home')] * (BASELINE_MIN_PICKS - 1)
        self.assertEqual(self.check('football', records)['verdict'], 'too_few')

    def test_model_at_or_above_rules_is_ok(self):
        records = [(pick('home'), 'home')] * 25 + [(pick('home'), 'away')] * 10
        self.assertEqual(self.check('basketball', records)['verdict'], 'ok')

    def test_tennis_has_no_home_rule(self):
        records = [(pick('away', 0.2), 'away')] * 40
        names = [rule['name'] for rule in self.check('tennis', records)['rules']]
        self.assertEqual(names, ['Pick the Elo favourite'])


class SignupChecks(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.old = auth.DB_PATH
        auth.DB_PATH = Path(self.folder.name) / 'test.sqlite3'

    def tearDown(self):
        auth.DB_PATH = self.old
        self.folder.cleanup()

    def test_markup_in_new_email_is_rejected(self):
        for email in ('ü<script>@example.com', 'a"b@example.com', "x'y@example.com"):
            with self.assertRaisesRegex(auth.AuthError, 'valid email'):
                auth.create_user(email, 'Strong!pass2026x')
        self.assertEqual(auth.create_user('Ünï@exämple.com', 'Strong!pass2026x')['email'], 'ünï@exämple.com')

    def test_guessable_passwords_are_rejected(self):
        for password in ('1234567890', 'aaaaaaaaaa', 'ababababab', 'Password123'):
            with self.assertRaisesRegex(auth.AuthError, 'less guessable'):
                auth.create_user('p@example.com', password)


class BadLinks(unittest.TestCase):
    def test_unknown_sport_or_competition_redirects(self):
        from io import BytesIO
        from types import SimpleNamespace
        from unittest.mock import patch
        from production import WSGIHandler
        server = SimpleNamespace(server_port=8000, rate_limited=lambda *a, **k: False)
        for query, target in (('sport=bogus', '/'), ('sport=football&competition=nope', '/live?sport=football')):
            environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': '/live', 'HTTP_HOST': '127.0.0.1:8000',
                       'wsgi.input': BytesIO(), 'QUERY_STRING': query}
            with patch.object(WSGIHandler, '_user', return_value={'id': 'viewer'}):
                response = WSGIHandler(environ, server)
            self.assertTrue(response.status.startswith('30'), response.status)
            self.assertIn(('Location', target), response.response_headers)


class FrontEnd(unittest.TestCase):
    source = (WEB / 'sport-app.js').read_text(encoding='utf-8')

    def test_slip_is_stored_per_account(self):
        self.assertIn("'iceedge.slip.v2:' + account.id", self.source)
        self.assertNotIn("const slipKey = 'iceedge.slip.v1'", self.source)
        self.assertIn("removeItem('iceedge.slip.v1')", self.source)

    def test_calls_close_at_kickoff(self):
        self.assertIn('Date.parse(game.start_time_utc) <= Date.now()', self.source)

    def test_kickoff_on_another_local_day_shows_the_date(self):
        self.assertIn("start.toLocaleDateString('en-CA') === game.game_date", self.source)

    def test_baseline_label_is_shown(self):
        self.assertIn('baseline_check', self.source)
        self.assertIn("'forecast-caution baseline-warning'", self.source)


if __name__ == '__main__':
    os.environ.setdefault('ICEEDGE_ENV', '')
    unittest.main()
