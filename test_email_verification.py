"""Account-preserving verification and TLS delivery checks; no real mail is sent."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.error import URLError
from unittest.mock import patch

import app
import auth
from production import WSGIHandler


def rejected(action):
    try:
        action()
    except auth.AuthError:
        return
    raise AssertionError('Invalid verification was accepted')


def check_migration():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'old.sqlite3'):
        connection = sqlite3.connect(auth.DB_PATH)
        connection.execute('CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT UNIQUE, salt TEXT, password_hash TEXT, created_at TEXT)')
        salt = '01' * 16
        expected_hash = auth._hash_password('Legacy-test-password9', salt)
        connection.execute('INSERT INTO users VALUES (?, ?, ?, ?, ?)', ('existing', 'old@example.test', salt, expected_hash, auth._now()))
        connection.commit()
        connection.close()
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: auth.email_verification_status('existing'), range(24)))
        assert results == [{'email_verified': False}] * 24
        assert auth.verify_user('old@example.test', 'Legacy-test-password9')['id'] == 'existing'
        with auth._db() as connection:
            assert connection.execute('SELECT password_hash FROM users').fetchone()[0] == expected_hash


def check_tokens_and_mail():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        user = auth.create_user('owner@example.test', 'Verification-test-password9')
        other = auth.create_user('other@example.test', 'Verification-test-password9')
        session = auth.issue_session(user['id'])
        old = auth.issue_email_verification(user['id'])
        token = auth.issue_email_verification(user['id'])
        with auth._db() as connection:
            row = connection.execute('SELECT * FROM email_verifications').fetchone()
            assert row['token_hash'] == hashlib.sha256(token.encode()).hexdigest() and token not in str(dict(row))
        rejected(lambda: auth.confirm_email_verification(user['id'], old))
        rejected(lambda: auth.confirm_email_verification(other['id'], token))
        with auth._db() as connection:
            connection.execute("UPDATE email_verifications SET expires_at = '2000-01-01'")
        rejected(lambda: auth.confirm_email_verification(user['id'], token))
        token = auth.issue_email_verification(user['id'])
        assert auth.confirm_email_verification(user['id'], token) == {'email_verified': True}
        rejected(lambda: auth.confirm_email_verification(user['id'], token))
        assert auth.user_from_session(session) == user
        assert auth.verify_user(user['email'], 'Verification-test-password9') == user
        assert auth.email_verification_status(other['id']) == {'email_verified': False}
        settings = {'ICEEDGE_MAIL_PROVIDER': 'smtp', 'ICEEDGE_SMTP_HOST': 'smtp.example.test', 'ICEEDGE_SMTP_PORT': '587',
                    'ICEEDGE_SMTP_SECURITY': 'starttls', 'ICEEDGE_MAIL_FROM': 'hello@example.test',
                    'ICEEDGE_SMTP_USERNAME': 'mail-user', 'ICEEDGE_SMTP_PASSWORD': 'test-mail-secret'}
        with patch.dict('os.environ', settings), patch.object(auth.smtplib, 'SMTP') as smtp:
            mail = smtp.return_value.__enter__.return_value
            mail.send_message.return_value = {}
            assert auth.send_email_verification(other, 'https://iceedge.example')['status'] == 'sent'
            mail.starttls.assert_called_once()
            assert mail.starttls.call_args.kwargs['context'].check_hostname
            assert [call[0] for call in mail.method_calls][:4] == ['ehlo', 'starttls', 'ehlo', 'login']
            text = mail.send_message.call_args.args[0].get_content()
            assert '/verify-email#token=' in text and 'test-mail-secret' not in text
            delivered_token = text.split('#token=')[1].split()[0]
            assert auth.email_verification_status(other['id']) == {'email_verified': False}
            mail.send_message.side_effect = OSError('private-smtp-detail')
            rejected(lambda: auth.send_email_verification(other, 'https://iceedge.example'))
            rejected(lambda: auth.confirm_email_verification(other['id'], delivered_token))
            with auth._db() as connection:
                assert connection.execute('SELECT count(*) FROM email_verifications').fetchone()[0] == 0
        with patch.dict('os.environ', {**settings, 'ICEEDGE_SMTP_SECURITY': 'ssl', 'ICEEDGE_SMTP_PORT': '465'}), \
                patch.object(auth.smtplib, 'SMTP_SSL') as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value = {}
            auth.send_email_verification(other, 'https://iceedge.example')
            assert smtp.call_args.kwargs['context'].check_hostname
        for override in ({'ICEEDGE_SMTP_SECURITY': 'plain'}, {'ICEEDGE_SMTP_PORT': 'invalid'}, {'ICEEDGE_MAIL_FROM': 'bad\nheader'},
                         {'ICEEDGE_SMTP_PASSWORD': ''}, {'ICEEDGE_SMTP_HOST': ''}):
            with patch.dict('os.environ', {**settings, **override}):
                assert auth.mail_settings('https://iceedge.example') is None
        with patch.dict('os.environ', settings):
            assert auth.mail_settings('http://public.example') is None
            assert auth.mail_settings('https://iceedge.example/path') is None


def check_routes():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'), \
            patch.dict('os.environ', {'ICEEDGE_SMTP_HOST': '', 'ICEEDGE_PUBLIC_ORIGIN': ''}):
        user = auth.create_user('route@example.test', 'Verification-test-password9')
        cookie = 'ie_session=' + auth.issue_session(user['id'])
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=date.today()), False)
        service.server_port = 8000
        def request(path, method='GET', payload=None, logged_in=True, **headers):
            body = json.dumps(payload).encode() if payload is not None else b''
            env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'HTTP_HOST': '127.0.0.1:8000',
                   'HTTP_COOKIE': cookie if logged_in else '', 'CONTENT_TYPE': 'application/json',
                   'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body)}
            env.update(headers)
            return WSGIHandler(env, service)
        try:
            token = auth.issue_email_verification(user['id'])
            assert request('/verify-email', logged_in=False).status.startswith('200')
            assert auth.email_verification_status(user['id']) == {'email_verified': False}
            status = json.loads(request('/api/account').body)
            assert status['email_verified'] is False and status['verification_available'] is False
            assert token not in json.dumps(status)
            redirected = WSGIHandler({'REQUEST_METHOD': 'GET', 'PATH_INFO': '/login',
                'QUERY_STRING': 'next=/verify-email', 'HTTP_HOST': '127.0.0.1:8000', 'HTTP_COOKIE': cookie,
                'wsgi.input': BytesIO(b'')}, service)
            assert ('Location', '/verify-email') in redirected.response_headers
            assert request('/api/auth/verification/confirm', 'POST', {'token': token}, False).status.startswith('401')
            assert request('/api/auth/verification/confirm', 'POST', {'token': token}, HTTP_ORIGIN='https://evil.example').status.startswith('403')
            assert request('/api/auth/verification/confirm', 'POST', {'token': token, 'user_id': user['id']}).status.startswith('400')
            assert request('/api/auth/verification/request', 'POST', {}).status.startswith('503')
            with auth._db() as connection:
                assert connection.execute('SELECT token_hash FROM email_verifications').fetchone()[0] == hashlib.sha256(token.encode()).hexdigest()
            response = request('/api/auth/verification/confirm', 'POST', {'token': token})
            assert response.status.startswith('200') and json.loads(response.body)['email_verified'] is True
            assert request('/api/auth/verification/confirm', 'POST', {'token': token}).status.startswith('400')
        finally:
            service.server_close()


def check_confirmation_race_and_provider_email():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        user = auth.create_user('race@example.test', 'Verification-test-password9')
        token = auth.issue_email_verification(user['id'])
        def confirm(_):
            try:
                auth.confirm_email_verification(user['id'], token)
                return True
            except auth.AuthError:
                return False
        with ThreadPoolExecutor(max_workers=8) as executor:
            assert sum(executor.map(confirm, range(16))) == 1
        local = auth.create_user('local@example.test', 'Verification-test-password9')
        session_hash = hashlib.sha256(auth.issue_session(local['id']).encode()).hexdigest()
        auth.verified_social_user('apple', {'subject': 'relay-subject', 'email': 'relay@example.test'}, session_hash)
        assert auth.email_verification_status(local['id']) == {'email_verified': False}
        auth.verified_social_user('google', {'subject': 'same-email-subject', 'email': local['email']}, session_hash)
        assert auth.email_verification_status(local['id']) == {'email_verified': True}


def check_https_mail():
    settings = {'ICEEDGE_MAIL_PROVIDER': 'resend', 'RESEND_API_KEY': 're_isolated_testing_key',
                'ICEEDGE_MAIL_FROM': 'hello@example.test'}
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'), \
            patch.dict('os.environ', settings), patch.object(auth, 'build_opener') as opener:
        user = auth.create_user('https-mail@example.test', 'Verification-test-password9')
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"id":"isolated-message-id"}'
        result = auth.send_email_verification(user, 'https://iceedge.example')
        assert result['status'] == 'sent' and 'accepted' in result['message']
        request = opener.return_value.open.call_args.args[0]
        payload = json.loads(request.data)
        token = payload['text'].split('#token=')[1].split()[0]
        assert request.full_url == 'https://api.resend.com/emails' and request.get_method() == 'POST'
        assert payload['to'] == [user['email']]
        assert settings['RESEND_API_KEY'] not in payload['text'] and token not in request.full_url
        assert token not in json.dumps(result) and settings['RESEND_API_KEY'] not in json.dumps(result)
        assert not auth.email_verification_status(user['id'])['email_verified']
        assert isinstance(opener.call_args.args[0], auth.MailRedirect)
        rejected(lambda: auth.MailRedirect().redirect_request(request, None, 302, '', {}, 'https://evil.example'))
        for body, status in ((b'{"error":"private detail"}', 403), (b'bad JSON', 200),
                             (b'{}', 200), (b'x' * 65_537, 200)):
            response.read.return_value, response.status = body, status
            rejected(lambda: auth.send_email_verification(user, 'https://iceedge.example'))
            with auth._db() as connection:
                assert connection.execute('SELECT count(*) FROM email_verifications').fetchone()[0] == 0
        opener.return_value.open.side_effect = URLError('private-network-detail')
        rejected(lambda: auth.send_email_verification(user, 'https://iceedge.example'))
        for override in ({'RESEND_API_KEY': ''}, {'RESEND_API_KEY': 're_bad\nheader_key'}, {'ICEEDGE_MAIL_PROVIDER': 'unknown'}):
            with patch.dict('os.environ', override):
                assert auth.mail_settings('https://iceedge.example') is None


if __name__ == '__main__':
    check_migration()
    check_tokens_and_mail()
    check_routes()
    check_confirmation_race_and_provider_email()
    check_https_mail()
    print('Additive migration, account-bound expiring tokens, TLS delivery and verification routes: OK')
