"""Deep QA round 4 (2026-12-12): readable text, local times, clean errors, guessable passwords, honest goal labels."""
from email.message import Message
from io import BytesIO
from pathlib import Path
import re
import unittest

import auth
from app import AppHandler

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'


class FakeRequest:
    """Just enough of a request for AppHandler._read_json."""

    def __init__(self, body, length=None, content_type='application/json'):
        self.headers = Message()
        self.headers['Content-Type'] = content_type
        self.headers['Content-Length'] = str(len(body)) if length is None else length
        self.rfile = BytesIO(body)


class JsonErrors(unittest.TestCase):
    def read(self, body, length=None):
        return AppHandler._read_json(FakeRequest(body, length))

    def test_broken_json_gives_a_plain_message_not_parser_internals(self):
        for body in (b'xx', b'{"email":', b'\xff\xfe'):
            with self.assertRaises(ValueError) as caught:
                self.read(body)
            self.assertEqual(str(caught.exception), 'Send a valid JSON request.')
            self.assertNotIn('line 1 column', str(caught.exception))

    def test_non_number_length_is_a_size_error(self):
        with self.assertRaises(ValueError) as caught:
            self.read(b'{}', length='abc')
        self.assertEqual(str(caught.exception), 'Invalid request size.')

    def test_valid_json_still_reads(self):
        self.assertEqual(self.read(b'{"email": "a@example.com"}'), {'email': 'a@example.com'})


class GuessablePasswords(unittest.TestCase):
    def test_straight_alphabet_and_keyboard_runs_are_blocked(self):
        for password in ('abcdefghij', 'JIHGFEDCBA', 'qwertyuiopas', '1234567890'):
            self.assertTrue(auth.guessable_password(password), password)

    def test_normal_passwords_still_pass(self):
        for password in ('Blue-Kettle-9271', 'abcdefghijX', 'Green-Lamp-5512'):
            self.assertFalse(auth.guessable_password(password), password)


class ReadableText(unittest.TestCase):
    def test_no_css_text_below_16px_or_forced_all_caps(self):
        for name in ('app.css', 'sports.css', 'graphite.css'):
            css = (WEB / name).read_text()
            for value, unit in re.findall(r'font-size:\s*(\d*\.?\d+)(px|rem|em)\b', css):
                size = float(value) * (16 if unit != 'px' else 1)
                self.assertGreaterEqual(size, 16, f'{name}: font-size {value}{unit}')
            self.assertNotIn('uppercase', css.replace(' ', ''), name)

    def test_no_wide_letter_spacing(self):
        for name in ('app.css', 'sports.css', 'graphite.css'):
            for value, unit in re.findall(r'letter-spacing:\s*(-?\d*\.?\d+)(px|em)', (WEB / name).read_text()):
                em = float(value) / 16 if unit == 'px' else float(value)
                self.assertLessEqual(em, 0.02, f'{name}: letter-spacing {value}{unit}')

    def test_no_all_caps_labels_in_page_text(self):
        banned = ('NHL MATCH CENTER', 'ICEEDGE ORIGINAL', 'THE RINK WAKES', 'A MOTION STORY', 'PREGAME INTELLIGENCE',
                  "' SEASON'", 'NOT SCORED', "'PENDING'", "'TRUE'", 'NOT PREDICTED', "MATCH CENTER'",
                  'A FOOTBALL MOTION STORY', 'GENERIC PLAYER', "'MATCH POINT'", 'READ THE MOMENT', '<strong>ICE</strong>EDGE')
        for path in [*WEB.glob('*.html'), *WEB.glob('*.js'), ROOT / 'app.py']:
            text = path.read_text()
            for phrase in banned:
                self.assertNotIn(phrase, text, f'{path.name}: {phrase}')
        self.assertNotIn(".upper() + ' MATCH", (ROOT / 'app.py').read_text())


class LocalTimes(unittest.TestCase):
    def test_header_clock_uses_the_visitors_time_not_utc(self):
        for name in ('app.js', 'fixed-goals.js', 'index.html'):
            text = (WEB / name).read_text()
            self.assertNotIn('UTC · ', text, name)
            self.assertIn('Your time · ', text, name)


class QuietPages(unittest.TestCase):
    def test_invalid_day_is_not_reported_as_a_broken_feed(self):
        source = (WEB / 'app.js').read_text()
        self.assertIn('error.status = response.status;', source)
        self.assertIn("error.status === 400 ? 'Pick another day' : 'Feed temporarily unavailable'", source)

    def test_goal_prediction_page_says_which_success_measure_it_shows(self):
        source = (WEB / 'fixed-goals.js').read_text()
        self.assertIn('How “Successful” is counted here', source)
        self.assertIn('Goal performance page uses your broader rule', source)

    def test_connect_google_apple_links_start_hidden_until_the_server_supports_them(self):
        page = (WEB / 'index.html').read_text()
        self.assertIn('<p id="connect-providers" hidden>', page)
        self.assertIn('id="connect-google" href="/api/auth/google?link=1" hidden', page)
        self.assertIn('id="connect-apple" href="/api/auth/apple?link=1" hidden', page)
        source = (WEB / 'sport-ui.js').read_text()
        self.assertIn("fetch('/api/auth/providers')", source)
        self.assertIn('providers[name] === true', source)

    def test_no_other_sport_files_remain(self):
        """IceEdge is NHL-only since 2026-12-16 (other sports archived under the archive/multi-sport-2026-12-16 tag)."""
        for name in ('sport-app.js', 'sport-motion.js', 'football-story.css', 'sport-3d.mjs'):
            self.assertFalse((WEB / name).exists(), name)
        self.assertNotIn('sport-menu', (WEB / 'index.html').read_text())


if __name__ == '__main__':
    unittest.main()
