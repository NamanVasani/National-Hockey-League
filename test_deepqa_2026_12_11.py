"""Deep QA 2026-12-11: signup input checks and bad-link redirects (the other-sport baseline/slip checks left with
the other sports on 2026-12-16; see the archive/multi-sport-2026-12-16 tag)."""
from pathlib import Path
import os
import tempfile
import unittest

import auth

WEB = Path(__file__).resolve().parent / 'web'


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
            with self.assertRaisesRegex(auth.AuthError, 'less guessable|capital letter'):
                auth.create_user('p@example.com', password)


class BadLinks(unittest.TestCase):
    def test_unknown_sport_or_competition_redirects(self):
        from io import BytesIO
        from types import SimpleNamespace
        from unittest.mock import patch
        from production import WSGIHandler
        server = SimpleNamespace(server_port=8000, rate_limited=lambda *a, **k: False)
        for query, target in (('sport=bogus', '/'), ('sport=football&competition=nope', '/'), ('sport=nhl&competition=nope', '/live')):
            environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': '/live', 'HTTP_HOST': '127.0.0.1:8000',
                       'wsgi.input': BytesIO(), 'QUERY_STRING': query}
            with patch.object(WSGIHandler, '_user', return_value={'id': 'viewer'}):
                response = WSGIHandler(environ, server)
            self.assertTrue(response.status.startswith('30'), response.status)
            self.assertIn(('Location', target), response.response_headers)


if __name__ == '__main__':
    os.environ.setdefault('ICEEDGE_ENV', '')
    unittest.main()
