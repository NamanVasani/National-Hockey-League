"""QA 2026-12-09: badge rate bucket, cache headers and friendly invalid-date messages."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
from production import WSGIHandler
from sports import validate_day


class QAFixes(unittest.TestCase):
    def request(self, path, query, server):
        environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': path, 'HTTP_HOST': '127.0.0.1:8000',
                   'wsgi.input': BytesIO(), 'QUERY_STRING': query}
        with patch.object(WSGIHandler, '_user', return_value={'id': 'viewer'}):
            return WSGIHandler(environ, server)

    def test_badges_use_their_own_bucket_and_are_cacheable(self):
        calls = []
        def limited(address, limit=120, window=60):
            calls.append((address, limit))
            return address == 'user:viewer'  # the normal API bucket is exhausted
        sports = SimpleNamespace(request=lambda *args: (b'<svg/>', 'image/svg+xml'), prepare=lambda *args: None)
        server = SimpleNamespace(server_port=8000, rate_limited=limited, sports=sports)
        response = self.request('/api/sports/football/eng.1/badge', 'id=1', server)
        self.assertTrue(response.status.startswith('200'), response.body)
        self.assertEqual(calls, [('badge:user:viewer', app.BADGE_RATE_LIMIT)])
        self.assertIn(('Cache-Control', 'private, max-age=86400'), response.response_headers)
        response = self.request('/api/sports/football/eng.1/live', 'date=2026-12-09', server)
        self.assertTrue(response.status.startswith('429'))
        self.assertEqual(calls[-1], ('user:viewer', 120))

    def test_invalid_dates_get_a_friendly_message(self):
        with self.assertRaisesRegex(ValueError, r'^Choose a valid date \(YYYY-MM-DD\)\.$'):
            validate_day('not-a-date')
        for raw in ("Invalid isoformat string: 'not-a-date'", 'month must be in 1..12', 'day is out of range for month'):
            self.assertEqual(app.friendly_feed_error(ValueError(raw)), 'Choose a valid date (YYYY-MM-DD).')
        self.assertEqual(app.friendly_feed_error(ValueError('Choose distinct participants.')), 'Choose distinct participants.')


if __name__ == '__main__':
    unittest.main()
