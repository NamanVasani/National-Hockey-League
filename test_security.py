"""Isolated security regressions; never read production accounts or provider secrets."""

from datetime import date
import hashlib
from io import BytesIO
import json
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request

import app
import auth
import operations
from production import WSGIHandler


def denied(action, kind=auth.AuthError):
    try:
        action()
    except kind:
        return
    raise AssertionError('Unsafe operation was accepted')


def check_accounts_and_flow():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        password = 'Isolated-strong-password9'
        local = auth.create_user('victim@example.test', password)
        token = auth.issue_session(local['id'])
        profile = {'email': local['email'], 'subject': 'verified-provider-subject'}
        denied(lambda: auth.verified_social_user('google', profile))
        assert auth.verify_user(local['email'], password) == local
        assert auth.user_from_session(token) == local
        with auth._db() as connection:
            assert connection.execute('SELECT count(*) FROM social_identities').fetchone()[0] == 0
            row = connection.execute('SELECT salt, password_hash FROM users').fetchone()
            assert row['password_hash'] != password and len(row['salt']) == 32
        denied(lambda: connection.execute('SELECT 1'), sqlite3.ProgrammingError)

        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        auth.create_oauth_flow('google', state, nonce, token)
        denied(lambda: auth.consume_oauth_flow('apple', state, nonce))
        denied(lambda: auth.consume_oauth_flow('google', state, secrets.token_urlsafe(24)))
        flow = auth.consume_oauth_flow('google', state, nonce)
        denied(lambda: auth.consume_oauth_flow('google', state, nonce))
        linked = auth.verified_social_user('google', profile, flow['linking_session'])
        assert linked == local and auth.verify_user(local['email'], password) == local
        assert auth.verified_social_user('google', {**profile, 'email': 'changed@example.test'}) == local
        denied(lambda: auth.verified_social_user('google', {**profile, 'subject': 'other-subject'}))
        denied(lambda: auth.verified_social_user('apple', profile))
        denied(lambda: auth.verified_social_user('google', profile, 'missing-session'))
        other = auth.create_user('other@example.test', password)
        other_token = auth.issue_session(other['id'])
        denied(lambda: auth.verified_social_user('google', profile, hashlib.sha256(other_token.encode()).hexdigest()))

        for logout_before_exchange in (True, False):
            state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            token = auth.issue_session(local['id'])
            auth.create_oauth_flow('apple', state, nonce, token)
            if logout_before_exchange:
                auth.end_session(token)
                denied(lambda: auth.consume_oauth_flow('apple', state, nonce))
            else:
                flow = auth.consume_oauth_flow('apple', state, nonce)
                auth.end_session(token)
                denied(lambda: auth.verified_social_user('apple', profile, flow['linking_session']))
        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        auth.create_oauth_flow('google', state, nonce)
        with auth._db() as connection:
            connection.execute("UPDATE oauth_flows SET expires_at = '2000-01-01'")
        denied(lambda: auth.consume_oauth_flow('google', state, nonce))
        assert auth.DB_PATH.stat().st_mode & 0o777 == 0o600
        for malformed in ({'email': local['email']}, None, {'email': [], 'subject': 'x'}):
            denied(lambda: auth.verified_social_user('google', malformed))


def check_provider_boundaries():
    for address in ('http://appleid.apple.com/auth/keys', 'https://attacker.test/',
                    'https://appleid.apple.com:8080/', 'https://user@appleid.apple.com/'):
        denied(lambda: auth._identity_url(address))
    handler = auth.IdentityRedirect()
    denied(lambda: handler.redirect_request(Request('https://oauth2.googleapis.com/token'),
           None, 302, '', {}, 'https://openidconnect.googleapis.com/steal'))
    for result in ({}, {'access_token': 'bad\ntoken'}, {'access_token': 1}):
        with patch.object(auth, '_request_json', return_value=result):
            denied(lambda: auth.verified_profile('google', 'code', 'nonce', 'http://localhost:8000'))
    for profile in ({'email_verified': False, 'email': 'v@example.test', 'sub': 'x'},
                    {'email_verified': True, 'email': 'v@example.test'}):
        with patch.object(auth, '_request_json', side_effect=[{'access_token': 'test-token'}, profile]):
            denied(lambda: auth.verified_profile('google', 'code', 'nonce', 'http://localhost:8000'))


def check_http_security():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'), \
            patch.dict('os.environ', {'ICEEDGE_PUBLIC_ORIGIN': 'https://iceedge.example',
                'GOOGLE_CLIENT_ID': 'test-client', 'GOOGLE_CLIENT_SECRET': 'Never-public-test-secret9',
                'GOOGLE_REDIRECT_URI': 'https://iceedge.example/api/auth/google/callback'}):
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=date.today(), active_teams=[]), False)
        service.server_port = 8000

        def request(path, cookie='', method='GET', body=b'', address='127.0.0.1', **headers):
            route = urlparse(path)
            env = {'REQUEST_METHOD': method, 'PATH_INFO': route.path, 'QUERY_STRING': route.query,
                   'REMOTE_ADDR': address, 'HTTP_HOST': 'iceedge.example', 'HTTP_COOKIE': cookie,
                   'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body)}
            env.update(headers)
            return WSGIHandler(env, service)

        try:
            assert request('/health', HTTP_HOST='').status.startswith('421')
            assert request('/api/auth/logout', method='POST', HTTP_SEC_FETCH_SITE='cross-site').status.startswith('403')
            assert request('/api/auth/google?link=1').status.startswith('401')
            local = auth.create_user('existing@example.test', 'Isolated-strong-password9')
            signed_cookie = 'ie_session=' + auth.issue_session(local['id'])
            assert request('/login', signed_cookie).status.startswith('303')
            assert request('/login?error=Provider%20unavailable', signed_cookie).status.startswith('200')
            redirect = request('/api/auth/google')
            location = dict(redirect.response_headers)['Location']
            state = parse_qs(urlparse(location).query)['state'][0]
            cookie = next(value.split(';')[0] for key, value in redirect.response_headers if key == 'Set-Cookie')
            assert 'Never-public-test-secret9' not in location
            malformed = request('/api/auth/google/callback?' + urlencode({'state': '😈', 'code': 'x'}), cookie)
            assert dict(malformed.response_headers)['Location'] != '/'
            duplicate = request('/api/auth/google/callback?' + urlencode({'state': [state, state], 'code': 'x'}, doseq=True), cookie)
            assert dict(duplicate.response_headers)['Location'] != '/'
            with patch.object(auth, 'verified_profile', return_value={'email': 'new@example.test', 'subject': 'new-subject'}) as verify:
                callback = '/api/auth/google/callback?' + urlencode({'state': state, 'code': 'x'})
                assert dict(request(callback, cookie).response_headers)['Location'] == '/'
                assert dict(request(callback, cookie).response_headers)['Location'] != '/'
                assert verify.call_count == 1
                fake = secrets.token_urlsafe(24)
                fake_cookie = 'ie_oauth=google.' + fake + '.' + secrets.token_urlsafe(24)
                assert dict(request('/api/auth/google/callback?' + urlencode({'state': fake, 'code': 'x'}), fake_cookie).response_headers)['Location'] != '/'
                assert verify.call_count == 1
            login = json.dumps({'email': 'no-user@example.test', 'password': 'Invalid-password9'}).encode()
            with patch.object(auth, 'verify_user', side_effect=auth.AuthError('Incorrect email or password.')):
                for index in range(10):
                    assert request('/api/auth/login', method='POST', body=login, address=f'192.0.2.{index}').status.startswith('401')
                assert request('/api/auth/login', method='POST', body=login, address='192.0.2.20').status.startswith('429')
            with patch.object(app, 'MAX_RATE_BUCKETS', len(service._request_times)):
                assert service.rate_limited('new-rate-key')
            with patch.object(app.time, 'monotonic', return_value=service._last_rate_cleanup + 601):
                assert not service.rate_limited('after-cleanup')
                assert len(service._request_times) == 1
        finally:
            service.server_close()


def check_backup_manifest_race():
    with TemporaryDirectory() as temporary:
        project = Path(temporary)
        (project / 'data' / 'processed').mkdir(parents=True)
        connection = sqlite3.connect(project / 'data' / 'iceedge.sqlite3')
        connection.execute('CREATE TABLE users (id TEXT)')
        connection.commit()
        connection.close()
        artifact = project / 'model.joblib'
        artifact.write_bytes(b'private-test-artifact')
        artifact.with_suffix('.joblib.sha256').write_text(operations.digest(artifact))
        for filename in ('game.csv', 'game_teams_stats.csv', 'game_goalie_stats.csv', 'team_info.csv'):
            (project / 'data' / 'processed' / filename).write_text('test\n1\n')
        active = project / 'data' / 'active_model.json'
        reference = {'model': 'model.joblib', 'previous_model': 'model.joblib',
                     'data_dir': 'data/processed', 'previous_data_dir': 'data/processed'}
        captured = json.dumps(reference).encode()
        active.write_bytes(captured)
        original_read, reads = Path.read_bytes, 0

        def racing_read(path):
            nonlocal reads
            contents = original_read(path)
            if path == active:
                reads += 1
                if reads == 2:
                    active.write_text(json.dumps({**reference, 'model': 'new-missing.joblib'}))
            return contents

        with patch.object(Path, 'read_bytes', racing_read):
            saved = operations.backup(project)
        assert (saved / 'data' / 'active_model.json').read_bytes() == captured
        assert operations.recovery_check(saved)['recovery_verified']
        broken = saved / 'data' / 'active_model.json'
        broken.write_text(json.dumps({**reference, 'model': 'uncovered.joblib'}))
        record = json.loads((saved / 'backup.json').read_text())
        record['files']['data/active_model.json'] = operations.digest(broken)
        (saved / 'backup.json').write_text(json.dumps(record))
        denied(lambda: operations.verify_backup(saved), RuntimeError)


def check_remember_me_cookie():
    """Sign-in 'Remember me': on = 30-day cookie, off = browser-session cookie; still HttpOnly/Strict."""
    remembered = app.AppHandler._session_cookie('t', True)
    session_only = app.AppHandler._session_cookie('t', True, False)
    assert 'Max-Age=2592000' in remembered and 'Max-Age' not in session_only
    assert all(flag in session_only for flag in ('HttpOnly', 'SameSite=Strict', 'Secure'))


if __name__ == '__main__':
    check_remember_me_cookie()
    check_accounts_and_flow()
    check_provider_boundaries()
    check_http_security()
    check_backup_manifest_race()
    print('Account isolation, revoked links, single-use OAuth, request limits and backup consistency: OK')
