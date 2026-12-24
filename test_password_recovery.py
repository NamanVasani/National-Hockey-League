"""Isolated recovery regressions. Never send mail or modify real accounts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import app
import auth
from production import WSGIHandler


class PasswordRecoveryChecks(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = patch.object(auth, 'DB_PATH', Path(self.temporary.name) / 'accounts.sqlite3')
        self.database.start()
        self.addCleanup(self.database.stop)
        self.settings = patch.object(auth, 'mail_settings', return_value={'sender': 'support@example.test'})
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.user = auth.create_user('recover@example.test', 'Original-test-password9')

    def issue(self):
        with patch.object(auth, '_deliver_message') as deliver:
            auth.send_password_recovery(self.user['email'], 'https://example.test')
            body = deliver.call_args.args[0].get_content()
        link = next(line for line in body.splitlines() if line.startswith('https://'))
        self.assertEqual(urlparse(link).path, '/reset-password')
        self.assertEqual(urlparse(link).query, '')
        return parse_qs(urlparse(link).fragment)['token'][0]

    def test_single_use_reset_revokes_sessions_and_preserves_user_identity(self):
        session = auth.issue_session(self.user['id'])
        auth.create_oauth_flow('google', 's' * 32, 'n' * 32, session)
        token = self.issue()
        with auth._db() as connection:
            stored = dict(connection.execute('SELECT * FROM password_resets').fetchone())
        self.assertEqual(stored['token_hash'], hashlib.sha256(token.encode()).hexdigest())
        self.assertNotIn(token, json.dumps(stored))
        def consume(_):
            try:
                auth.reset_password(token, 'Replacement-test-password9')
                return True
            except auth.AuthError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(consume, range(2))), 1)
        self.assertIsNone(auth.user_from_session(session))
        with self.assertRaises(auth.AuthError):
            auth.consume_oauth_flow('google', 's' * 32, 'n' * 32)
        self.assertEqual(auth.verify_user(self.user['email'], 'Replacement-test-password9')['id'], self.user['id'])
        with self.assertRaises(auth.AuthError):
            auth.verify_user(self.user['email'], 'Original-test-password9')

    def test_expired_replaced_and_failed_delivery_tokens_are_unusable(self):
        old = self.issue()
        token = self.issue()
        with self.assertRaises(auth.AuthError):
            auth.reset_password(old, 'Replacement-test-password9')
        with self.assertRaises(auth.AuthError):
            auth.reset_password(token, 'short')
        with auth._db() as connection:
            connection.execute("UPDATE password_resets SET expires_at = '2000-01-01T00:00:00+00:00'")
        with self.assertRaises(auth.AuthError):
            auth.reset_password(token, 'Replacement-test-password9')
        with patch.object(auth, '_deliver_message', side_effect=OSError('delivery rejected')):
            with self.assertRaises(auth.AuthError):
                auth.send_password_recovery(self.user['email'], 'https://example.test')
        with auth._db() as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0], 0)
        self.assertEqual(auth.verify_user(self.user['email'], 'Original-test-password9')['id'], self.user['id'])
        with patch.object(auth, '_deliver_message') as deliver:
            auth.send_password_recovery('unknown@example.test', 'https://example.test')
            deliver.assert_not_called()

    def test_public_routes_are_generic_rate_limited_and_require_same_origin(self):
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=date.today()), False)
        service.server_port = 8000
        self.addCleanup(service.server_close)
        def request(path, payload=None, origin=None):
            body = json.dumps(payload).encode() if payload is not None else b''
            env = {'REQUEST_METHOD': 'POST' if payload is not None else 'GET', 'PATH_INFO': path,
                   'HTTP_HOST': '127.0.0.1:8000', 'CONTENT_TYPE': 'application/json',
                   'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body)}
            if origin:
                env['HTTP_ORIGIN'] = origin
            return WSGIHandler(env, service)
        with patch.object(service, 'queue_recovery', return_value=True) as queue:
            first = request('/api/auth/recovery/request', {'email': self.user['email']})
            second = request('/api/auth/recovery/request', {'email': 'unknown@example.test'})
            self.assertTrue(first.status.startswith('202'))
            self.assertEqual(first.body, second.body)
            self.assertEqual(queue.call_count, 2)
            self.assertTrue(request('/api/auth/recovery/request', {'email': self.user['email']}, 'https://evil.test').status.startswith('403'))
            with patch.object(auth, 'mail_settings', return_value=None):
                self.assertTrue(request('/api/auth/recovery/request', {'email': 'other@example.test'}).status.startswith('503'))
            for _ in range(2):
                request('/api/auth/recovery/request', {'email': self.user['email']})
            self.assertTrue(request('/api/auth/recovery/request', {'email': self.user['email']}).status.startswith('429'))
        self.assertTrue(request('/reset-password').status.startswith('200'))
        token = self.issue()
        response = request('/api/auth/recovery/confirm', {'token': token, 'password': 'Replacement-test-password9'})
        self.assertTrue(response.status.startswith('200'), response.body)
        self.assertFalse(any(name.lower() == 'set-cookie' for name, _ in response.response_headers))

    def test_delivery_queue_is_bounded_and_does_not_wait_for_mail(self):
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=1, refreshed_at=None), False)
        release = threading.Event()
        with patch.object(auth, 'send_password_recovery', side_effect=lambda *args: release.wait(3)):
            try:
                self.assertTrue(all(service.queue_recovery('unknown@example.test', 'https://example.test') for _ in range(8)))
                self.assertFalse(service.queue_recovery('unknown@example.test', 'https://example.test'))
            finally:
                release.set()
                service._mail_pool.shutdown(wait=True)
                service.server_close()


if __name__ == '__main__':
    main()
