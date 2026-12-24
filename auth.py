"""Local accounts, sessions, and optional Google/Apple OAuth for IceEdge."""

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import db_backend


DB_PATH = Path(os.getenv('ICEEDGE_DB', Path(__file__).resolve().parent / 'data' / 'iceedge.sqlite3'))
EMAIL = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+\Z')
# New accounts only: no markup or quoting characters in the address (existing accounts still sign in).
SIGNUP_EMAIL = re.compile(r'[^\s@<>"\'`\\,;()\[\]]+@[^\s@<>"\'`\\,;()\[\]]+\.[^\s@<>"\'`\\,;()\[\]]+\Z')
SESSION_DAYS = 30
DB_SCHEMA_VERSION = 3
_schema_lock = threading.Lock()
# The current model's performance history begins on its launch day.
PERFORMANCE_START_DATE = '2026-10-08'
PROVIDERS = {
    'google': {
        'authorize': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token': 'https://oauth2.googleapis.com/token',
        'userinfo': 'https://openidconnect.googleapis.com/v1/userinfo',
    },
    'apple': {
        'authorize': 'https://appleid.apple.com/auth/authorize',
        'token': 'https://appleid.apple.com/auth/token',
    },
}
APPLE_KEYS_URL = 'https://appleid.apple.com/auth/keys'
FLOW_TOKEN = re.compile(r'[A-Za-z0-9_-]{24,128}\Z')
IDENTITY_HOSTS = {'oauth2.googleapis.com', 'openidconnect.googleapis.com', 'appleid.apple.com'}


class AuthError(ValueError):
    pass


@contextmanager
def _db():
    """Account database: Postgres when DATABASE_URL is set (hosting), else the local SQLite file."""
    if db_backend.using_postgres():
        with db_backend.postgres_connection() as connection:
            yield connection
    else:
        with _sqlite_db() as connection:
            yield connection


@contextmanager
def _sqlite_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        if connection.execute('PRAGMA user_version').fetchone()[0] < DB_SCHEMA_VERSION:
            with _schema_lock:
                if connection.execute('PRAGMA user_version').fetchone()[0] < DB_SCHEMA_VERSION:
                    DB_PATH.chmod(0o600)
                    connection.execute('PRAGMA journal_mode = WAL')
                    # Serialize additive migrations, including concurrent first requests.
                    connection.execute('BEGIN IMMEDIATE')
                    connection.execute('''CREATE TABLE IF NOT EXISTS users (
                        id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
                        password_hash TEXT NOT NULL, created_at TEXT NOT NULL)''')
                    if 'email_verified_at' not in {row[1] for row in connection.execute('PRAGMA table_info(users)')}:
                        connection.execute('ALTER TABLE users ADD COLUMN email_verified_at TEXT')
                    connection.execute('''CREATE TABLE IF NOT EXISTS email_verifications (
                        user_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                        expires_at TEXT NOT NULL, created_at TEXT NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS sessions (
                        token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires_at TEXT NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES users(id))''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS social_identities (
                        provider TEXT NOT NULL, subject TEXT NOT NULL, user_id TEXT NOT NULL,
                        PRIMARY KEY (provider, subject), FOREIGN KEY (user_id) REFERENCES users(id))''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS oauth_flows (
                        state_hash TEXT PRIMARY KEY, provider TEXT NOT NULL, nonce TEXT NOT NULL,
                        expires_at TEXT NOT NULL, linking_session TEXT,
                        FOREIGN KEY (linking_session) REFERENCES sessions(token_hash) ON DELETE CASCADE)''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS prediction_snapshots (
                        game_id INTEGER PRIMARY KEY, game_date TEXT NOT NULL,
                        away TEXT NOT NULL, home TEXT NOT NULL,
                        away_name TEXT NOT NULL, home_name TEXT NOT NULL,
                        predicted_winner TEXT NOT NULL, predicted_winner_name TEXT NOT NULL,
                        home_probability REAL NOT NULL, captured_at TEXT NOT NULL,
                        captured_state TEXT NOT NULL, actual_winner TEXT, correct INTEGER,
                        model_sha256 TEXT)''')
                    if 'model_sha256' not in {row[1] for row in connection.execute('PRAGMA table_info(prediction_snapshots)')}:
                        connection.execute('ALTER TABLE prediction_snapshots ADD COLUMN model_sha256 TEXT')
                    if 'excluded_from_performance' not in {row[1] for row in connection.execute('PRAGMA table_info(prediction_snapshots)')}:
                        connection.execute('ALTER TABLE prediction_snapshots ADD COLUMN excluded_from_performance INTEGER NOT NULL DEFAULT 0')
                    connection.execute('''CREATE TABLE IF NOT EXISTS live_estimates (
                        game_id INTEGER NOT NULL, bucket INTEGER NOT NULL, game_date TEXT NOT NULL,
                        period INTEGER NOT NULL, seconds_remaining INTEGER NOT NULL,
                        home_score INTEGER NOT NULL, away_score INTEGER NOT NULL,
                        home_probability REAL NOT NULL CHECK(home_probability BETWEEN 0 AND 1),
                        model_sha256 TEXT NOT NULL, captured_at TEXT NOT NULL, home_win INTEGER,
                        PRIMARY KEY(game_id, bucket))''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS reference_predictions (
                        game_id INTEGER PRIMARY KEY, protocol TEXT NOT NULL, home_probability REAL NOT NULL
                        CHECK(home_probability BETWEEN 0 AND 1), captured_at TEXT NOT NULL,
                        start_time_utc TEXT NOT NULL)''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS reference_protocols (
                        protocol TEXT PRIMARY KEY, home_probability REAL NOT NULL,
                        declared_at TEXT NOT NULL)''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS pregame_inputs (
                        game_id INTEGER NOT NULL, source TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                        captured_at TEXT NOT NULL, start_time_utc TEXT NOT NULL, payload TEXT NOT NULL,
                        PRIMARY KEY(game_id, source, payload_sha256))''')
                    connection.execute('''CREATE TABLE IF NOT EXISTS password_resets (
                        user_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                        expires_at TEXT NOT NULL, created_at TEXT NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)''')
                    connection.execute(f'PRAGMA user_version = {DB_SCHEMA_VERSION}')
                    connection.commit()
        with connection:
            yield connection
    finally:
        connection.close()


def production_mode():
    """Hosted deployments set ICEEDGE_ENV=production (the Dockerfile does); localhost keeps the relaxed rules."""
    return os.getenv('ICEEDGE_ENV', '').strip().lower() == 'production'


def min_password_length():
    """New passwords: 8+ characters with a capital letter, a number and a symbol (owner rule 24 Dec 2026)."""
    return 8


PASSWORD_RULE = 'Use at least 8 characters with a capital letter, a number and a symbol like @ (example: Hockey@24).'


def password_rule_problem(password):
    """Why a new password breaks the simple rule, or None when it is fine."""
    if not min_password_length() <= len(password) <= 128:
        return PASSWORD_RULE
    if not any(c.isupper() for c in password) or not any(c.isdigit() for c in password):
        return PASSWORD_RULE
    if not any(not c.isalnum() and not c.isspace() for c in password):
        return PASSWORD_RULE
    return None


COMMON_PASSWORDS = {'passwordpassword', 'password123456', 'administrator1', 'qwertyuiopasdf', '12345678901234',
                    'changemechangeme', 'iceedgeiceedge', 'adminadminadmin', '1234567890', '0123456789',
                    '9876543210', 'qwertyuiop', 'password12', 'password123', 'password1234', 'iloveyou12', '1q2w3e4r5t'}


def weak_password_reason(password, email=''):
    """Why an owner/admin password is too weak for a public server, or None when it is acceptable."""
    if len(password) < 14:
        return 'must be at least 14 characters'
    if len(password) > 128:
        return 'must be at most 128 characters'
    if len(set(password)) < 6:
        return 'repeats too few different characters'
    if password.lower() in COMMON_PASSWORDS or (email and email.split('@')[0].lower() in password.lower()):
        return 'is too easy to guess'
    return None


def guessable_password(password):
    """Customer passwords: block the obvious ones (repeated or listed common passwords). Deep QA 2026-12-11."""
    lowered = password.lower()
    return len(set(password)) < 4 or lowered in COMMON_PASSWORDS or _straight_run(lowered)


_RUNS = ('abcdefghijklmnopqrstuvwxyz', '01234567890', 'qwertyuiopasdfghjklzxcvbnm')


def _straight_run(lowered):
    """True when the whole password is one keyboard/alphabet run, forwards or backwards (deep QA 4: 'abcdefghij')."""
    return any(lowered in run or lowered in run[::-1] for run in _RUNS)


def bootstrap_admin():
    """First boot on a host: create the owner account from ICEEDGE_ADMIN_EMAIL / ICEEDGE_ADMIN_PASSWORD.

    Never overwrites an existing account (change passwords with set_password.py or password recovery).
    In production a weak password stops the server from starting instead of creating a guessable admin.
    """
    email = os.getenv('ICEEDGE_ADMIN_EMAIL', '').strip().lower()
    password = os.getenv('ICEEDGE_ADMIN_PASSWORD', '')
    if not email and not password:
        return None
    if not email or not password:
        raise ValueError('Set both ICEEDGE_ADMIN_EMAIL and ICEEDGE_ADMIN_PASSWORD, or neither.')
    reason = weak_password_reason(password, email)
    if reason and production_mode():
        raise ValueError(f'ICEEDGE_ADMIN_PASSWORD {reason}; refusing to start in production.')
    with _db() as connection:
        if connection.execute('SELECT 1 FROM users WHERE email = ?', (email,)).fetchone():
            return 'exists'
    user = create_user(email, password, check_rule=False)
    with _db() as connection:
        connection.execute('UPDATE users SET email_verified_at = ? WHERE id = ?', (_now(), user['id']))
    return 'created'


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600_000).hex()


def create_user(email, password, check_rule=True):
    if not isinstance(email, str) or not isinstance(password, str):
        raise AuthError('Email and password must be text.')
    email = email.strip().lower()
    if len(email) > 254 or not SIGNUP_EMAIL.fullmatch(email):
        raise AuthError('Enter a valid email address.')
    problem = password_rule_problem(password) if check_rule else None
    if problem:
        raise AuthError(problem)
    if guessable_password(password):
        raise AuthError('Choose a less guessable password (avoid repeated characters and common passwords).')
    user_id, salt = secrets.token_hex(16), secrets.token_hex(16)
    with _db() as connection:
        try:
            connection.execute('INSERT INTO users (id, email, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)', (
                user_id, email, salt, _hash_password(password, salt), _now()))
        except sqlite3.IntegrityError as exc:
            raise AuthError('An account with this email already exists.') from exc
    return {'id': user_id, 'email': email}


def verify_user(email, password):
    if not isinstance(email, str) or not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise AuthError('Incorrect email or password.')
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise AuthError('Incorrect email or password.')
    with _db() as connection:
        row = connection.execute('SELECT * FROM users WHERE email = ?', (email,)).fetchone()
    salt = row['salt'] if row else '00' * 16
    actual = _hash_password(str(password), salt)
    if not row or not hmac.compare_digest(actual, row['password_hash']):
        raise AuthError('Incorrect email or password.')
    return {'id': row['id'], 'email': row['email']}


def verified_social_user(provider, profile, linking_session=None):
    """Bind verified provider subjects, never merge an account solely by email."""
    if not isinstance(profile, dict):
        raise AuthError('The sign-in provider returned an invalid identity.')
    email, subject = profile.get('email'), profile.get('subject')
    if (provider not in PROVIDERS or not isinstance(subject, str) or not 1 <= len(subject) <= 255
            or not isinstance(email, str)):
        raise AuthError('The sign-in provider returned an invalid identity.')
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise AuthError('The sign-in provider returned an invalid email address.')
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        link_user_id = None
        if linking_session is not None:
            session = connection.execute('SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?',
                                         (linking_session, _now())).fetchone()
            if not session:
                raise AuthError('Sign in again before connecting a provider.')
            link_user_id = session['user_id']
        row = connection.execute('''SELECT users.id, users.email FROM social_identities
            JOIN users ON users.id = social_identities.user_id WHERE provider = ? AND subject = ?''',
            (provider, subject)).fetchone()
        if row:
            if link_user_id and row['id'] != link_user_id:
                raise AuthError('That provider account is already connected to another IceEdge account.')
            if row['email'] == email:
                connection.execute('UPDATE users SET email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?', (_now(), row['id']))
            return dict(row)
        if link_user_id:
            user = connection.execute('SELECT id, email FROM users WHERE id = ?', (link_user_id,)).fetchone()
            if not user:
                raise AuthError('Sign in again before connecting a provider.')
            user = dict(user)
        else:
            if connection.execute('SELECT 1 FROM users WHERE email = ?', (email,)).fetchone():
                raise AuthError('An account already uses this email. Sign in with your existing method, then connect the provider from Your account.')
            user_id, salt = secrets.token_hex(16), secrets.token_hex(16)
            connection.execute('INSERT INTO users (id, email, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)', (
                user_id, email, salt, _hash_password(secrets.token_urlsafe(48), salt), _now()))
            user = {'id': user_id, 'email': email}
        connection.execute('INSERT INTO social_identities VALUES (?, ?, ?)', (provider, subject, user['id']))
        if user['email'] == email:
            connection.execute('UPDATE users SET email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?', (_now(), user['id']))
    return user


def email_verification_status(user_id):
    with _db() as connection:
        row = connection.execute('SELECT email_verified_at FROM users WHERE id = ?', (user_id,)).fetchone()
    if row is None:
        raise AuthError('Sign in again to verify your email.')
    return {'email_verified': row['email_verified_at'] is not None}


def issue_email_verification(user_id):
    """Internal mail token; API callers must never receive this secret."""
    token = secrets.token_urlsafe(32)
    now = _now()
    expires = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('DELETE FROM email_verifications WHERE expires_at <= ?', (now,))
        row = connection.execute('SELECT email_verified_at FROM users WHERE id = ?', (user_id,)).fetchone()
        if row is None or row['email_verified_at'] is not None:
            raise AuthError('Email is already verified or the account is unavailable.')
        connection.execute('''INSERT INTO email_verifications VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET token_hash = excluded.token_hash,
            expires_at = excluded.expires_at, created_at = excluded.created_at''',
            (user_id, hashlib.sha256(token.encode()).hexdigest(), expires, now))
    return token


def confirm_email_verification(user_id, token):
    if not isinstance(token, str) or not FLOW_TOKEN.fullmatch(token):
        raise AuthError('Verification link is invalid or expired. Request a new email.')
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT * FROM email_verifications WHERE user_id = ? AND token_hash = ? AND expires_at > ?',
            (user_id, hashlib.sha256(token.encode()).hexdigest(), _now())).fetchone()
        if row is None:
            raise AuthError('Verification link is invalid or expired. Request a new email.')
        connection.execute('UPDATE users SET email_verified_at = ? WHERE id = ?', (_now(), user_id))
        connection.execute('DELETE FROM email_verifications WHERE user_id = ?', (user_id,))
    return {'email_verified': True}


def mail_settings(base_url):
    origin = urlparse(base_url)
    sender = os.getenv('ICEEDGE_MAIL_FROM', '')
    local = origin.hostname in ('localhost', '127.0.0.1') and origin.scheme == 'http'
    if (not EMAIL.fullmatch(sender) or not origin.hostname or origin.username or origin.password
            or origin.path not in ('', '/') or origin.query or origin.fragment
            or not (origin.scheme == 'https' or local)):
        return None
    provider = os.getenv('ICEEDGE_MAIL_PROVIDER', 'smtp')
    if provider == 'resend':
        key = os.getenv('RESEND_API_KEY', '')
        if not key.startswith('re_') or not 16 <= len(key) <= 256 or not key.isascii() or any(c.isspace() for c in key):
            return None
        return {'provider': provider, 'key': key, 'sender': sender}
    if provider != 'smtp':
        return None
    security = os.getenv('ICEEDGE_SMTP_SECURITY', 'starttls')
    host = os.getenv('ICEEDGE_SMTP_HOST', '')
    username, password = os.getenv('ICEEDGE_SMTP_USERNAME', ''), os.getenv('ICEEDGE_SMTP_PASSWORD', '')
    try:
        port = int(os.getenv('ICEEDGE_SMTP_PORT') or ('465' if security == 'ssl' else '587'))
    except ValueError:
        return None
    if (not host or any(c.isspace() for c in host) or security not in ('ssl', 'starttls')
            or not 1 <= port <= 65535 or bool(username) != bool(password)):
        return None
    return {'provider': provider, 'host': host, 'port': port, 'security': security, 'sender': sender,
            'username': username, 'password': password}


class MailRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a mail API key or account-verification secret on redirects.
        raise AuthError('Refusing an email-provider redirect.')


def _deliver_message(message, settings, idempotency_key):
    if settings['provider'] == 'resend':
        request = Request('https://api.resend.com/emails', method='POST',
            data=json.dumps({'from': settings['sender'], 'to': [str(message['To'])],
                'subject': str(message['Subject']), 'text': message.get_content()}).encode(),
            headers={'Authorization': 'Bearer ' + settings['key'], 'Content-Type': 'application/json',
                'Idempotency-Key': idempotency_key})
        with build_opener(MailRedirect()).open(request, timeout=10) as response:
            raw = response.read(65_537)
            if response.status not in (200, 201) or len(raw) > 65_536:
                raise OSError('Delivery rejected')
            receipt = json.loads(raw)
            if not isinstance(receipt, dict) or not isinstance(receipt.get('id'), str) or not receipt['id']:
                raise OSError('Delivery not acknowledged')
    else:
        context = ssl.create_default_context()
        factory = smtplib.SMTP_SSL if settings['security'] == 'ssl' else smtplib.SMTP
        options = {'timeout': 10, **({'context': context} if settings['security'] == 'ssl' else {})}
        with factory(settings['host'], settings['port'], **options) as mail:
            if settings['security'] == 'starttls':
                mail.ehlo()
                mail.starttls(context=context)
                mail.ehlo()
            if settings['username']:
                mail.login(settings['username'], settings['password'])
            refused = mail.send_message(message, from_addr=settings['sender'], to_addrs=[str(message['To'])])
            if refused:
                raise OSError('Delivery rejected')


def send_email_verification(user, base_url):
    settings = mail_settings(base_url)
    if settings is None:
        raise AuthError('Email delivery is not configured yet. Your account is unchanged.')
    token = issue_email_verification(user['id'])
    message = EmailMessage()
    message['From'], message['To'] = settings['sender'], user['email']
    message['Subject'] = 'Confirm your IceEdge email address'
    message.set_content(f"Only continue if you created this IceEdge account. Sign in to that same account, then confirm your email.\n\n"
        f"{base_url.rstrip('/')}/verify-email#token={token}\n\nThis link expires in 30 minutes. If you did not request it, ignore this email.")
    try:
        _deliver_message(message, settings, 'verify-' + hashlib.sha256(token.encode()).hexdigest())
    except (OSError, ValueError) as exc:
        with _db() as connection:
            connection.execute('DELETE FROM email_verifications WHERE user_id = ? AND token_hash = ?',
                (user['id'], hashlib.sha256(token.encode()).hexdigest()))
        raise AuthError('Verification email could not be sent. Please try again later.') from exc
    return {'status': 'sent', 'message': 'Verification email accepted for delivery. Check your inbox or spam folder.'}


def recovery_email(email):
    if not isinstance(email, str) or len(email.strip()) > 254 or not EMAIL.fullmatch(email.strip()):
        raise AuthError('Enter a valid email address.')
    return email.strip().lower()


def send_password_recovery(email, base_url):
    """Background delivery; the public response never discloses account existence."""
    email = recovery_email(email)
    settings = mail_settings(base_url)
    if settings is None:
        raise AuthError('Email delivery is not configured yet.')
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        now = _now()
        connection.execute('DELETE FROM password_resets WHERE expires_at <= ?', (now,))
        user = connection.execute('SELECT id FROM users WHERE email = ?', (recovery_email(email),)).fetchone()
        if user is None:
            return
        expires = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        connection.execute('''INSERT INTO password_resets VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET token_hash = excluded.token_hash,
            expires_at = excluded.expires_at, created_at = excluded.created_at''',
            (user['id'], token_hash, expires, now))
    message = EmailMessage()
    message['From'], message['To'] = settings['sender'], email
    message['Subject'] = 'Reset your IceEdge password'
    message.set_content(f"To choose a new password, open this link and submit the form.\n\n"
        f"{base_url.rstrip('/')}/reset-password#token={token}\n\n"
        'This link expires in 30 minutes. If you did not request it, ignore this email. Your password is unchanged.')
    try:
        _deliver_message(message, settings, 'reset-' + token_hash)
    except (OSError, ValueError) as exc:
        with _db() as connection:
            connection.execute('DELETE FROM password_resets WHERE user_id = ? AND token_hash = ?', (user['id'], token_hash))
        raise AuthError('Password recovery email could not be sent.') from exc


def reset_password(token, password):
    if not isinstance(token, str) or not FLOW_TOKEN.fullmatch(token):
        raise AuthError('Reset link is invalid or expired. Request a new email.')
    if not isinstance(password, str) or password_rule_problem(password):
        raise AuthError(PASSWORD_RULE)
    if guessable_password(password):
        raise AuthError('Choose a less guessable password (avoid repeated characters and common passwords).')
    salt = secrets.token_hex(16)
    password_hash = _hash_password(password, salt)
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT user_id FROM password_resets WHERE token_hash = ? AND expires_at > ?',
            (hashlib.sha256(token.encode()).hexdigest(), _now())).fetchone()
        if row is None:
            raise AuthError('Reset link is invalid or expired. Request a new email.')
        user_id = row['user_id']
        connection.execute('UPDATE users SET salt = ?, password_hash = ?, email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?',
                           (salt, password_hash, _now(), user_id))
        connection.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
        connection.execute('DELETE FROM email_verifications WHERE user_id = ?', (user_id,))
        connection.execute('DELETE FROM password_resets WHERE user_id = ?', (user_id,))
    return {'message': 'Password changed. Sign in with your new password. All previous sessions have been signed out.'}


def create_oauth_flow(provider, state, nonce, linking_token=None):
    if (provider not in PROVIDERS or not isinstance(state, str) or not isinstance(nonce, str)
            or not FLOW_TOKEN.fullmatch(state) or not FLOW_TOKEN.fullmatch(nonce)):
        raise AuthError('Invalid sign-in request.')
    linking_hash = None if linking_token is None else hashlib.sha256(linking_token.encode()).hexdigest()
    now = _now()
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    with _db() as connection:
        connection.execute('DELETE FROM oauth_flows WHERE expires_at <= ?', (now,))
        if linking_hash and not connection.execute('SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?',
                                                  (linking_hash, now)).fetchone():
            raise AuthError('Sign in again before connecting a provider.')
        connection.execute('INSERT INTO oauth_flows VALUES (?, ?, ?, ?, ?)',
            (hashlib.sha256(state.encode()).hexdigest(), provider, nonce, expires, linking_hash))


def consume_oauth_flow(provider, state, nonce):
    if not isinstance(state, str) or not isinstance(nonce, str) or not FLOW_TOKEN.fullmatch(state) or not FLOW_TOKEN.fullmatch(nonce):
        raise AuthError('Sign-in session expired. Please try again.')
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    now = _now()
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT * FROM oauth_flows WHERE state_hash = ?', (state_hash,)).fetchone()
        if (not row or row['provider'] != provider or row['expires_at'] <= now
                or not hmac.compare_digest(row['nonce'], nonce)):
            raise AuthError('Sign-in session expired. Please try again.')
        if row['linking_session']:
            session = connection.execute('SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?',
                                         (row['linking_session'], now)).fetchone()
            if not session:
                raise AuthError('Sign in again before connecting a provider.')
        connection.execute('DELETE FROM oauth_flows WHERE state_hash = ?', (state_hash,))
    return {'nonce': row['nonce'], 'linking_session': row['linking_session']}


def issue_session(user_id):
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()
    with _db() as connection:
        connection.execute('DELETE FROM sessions WHERE expires_at <= ?', (_now(),))
        connection.execute('INSERT INTO sessions VALUES (?, ?, ?)', (
            hashlib.sha256(token.encode()).hexdigest(), user_id, expires))
    return token


def user_from_session(token):
    if not isinstance(token, str) or not FLOW_TOKEN.fullmatch(token):
        return None
    with _db() as connection:
        row = connection.execute('''SELECT users.id, users.email, sessions.expires_at
            FROM sessions JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ?''', (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    return None if not row or row['expires_at'] <= _now() else {'id': row['id'], 'email': row['email']}


def end_session(token):
    if token:
        with _db() as connection:
            connection.execute('DELETE FROM sessions WHERE token_hash = ?', (
                hashlib.sha256(token.encode()).hexdigest(),))


def prediction_snapshot(game_id):
    with _db() as connection:
        row = connection.execute(
            'SELECT * FROM prediction_snapshots WHERE game_id = ?',
            (int(game_id),)).fetchone()
    return dict(row) if row else None


def record_reference(game_id, prediction, probability, protocol):
    if not math.isfinite(probability) or not 0 < probability < 1 or not prediction.get('start_time_utc'):
        raise AuthError('Reference prediction requires a probability and scheduled start.')
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        if not _before_start(prediction):
            return False
        connection.execute('INSERT OR IGNORE INTO reference_protocols VALUES (?,?,?)',
                           (str(protocol), float(probability), _now()))
        probability = connection.execute('SELECT home_probability FROM reference_protocols WHERE protocol = ?',
                                         (str(protocol),)).fetchone()[0]
        cursor = connection.execute('''INSERT OR IGNORE INTO reference_predictions VALUES (?,?,?,?,?)''',
            (int(game_id), str(protocol), float(probability), _now(), prediction['start_time_utc']))
        return cursor.rowcount == 1


def record_pregame_inputs(game_id, source, payload):
    """Archive only information actually observed before start; never infer confirmations."""
    if source not in ('landing', 'boxscore', 'roster') or int(payload.get('id', 0)) != int(game_id):
        raise AuthError('Pregame input source or game identity is invalid.')
    start = payload.get('startTimeUTC')
    if (not start or payload.get('gameState') not in ('FUT', 'PRE')
            or payload.get('gameScheduleState', 'OK') != 'OK'):
        return False
    if source == 'roster':
        # Each successful observation matters even when the lineup has not changed.
        payload = {**payload, 'observedAt': _now()}
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        if not _before_start({'start_time_utc': start}):
            return False
        cursor = connection.execute('INSERT OR IGNORE INTO pregame_inputs VALUES (?,?,?,?,?,?)',
            (int(game_id), source, hashlib.sha256(raw.encode()).hexdigest(), _now(), start, raw))
        return cursor.rowcount == 1


def pregame_evidence(game, now=None):
    """Only a fresh, matching, genuinely pregame report can be called confirmed."""
    now = now or datetime.now(timezone.utc)
    unavailable = {'status': 'unavailable', 'used_by_model': False}
    with _db() as connection:
        row = connection.execute('SELECT * FROM pregame_inputs WHERE game_id=? AND source=? '
            'ORDER BY captured_at DESC,rowid DESC LIMIT 1', (int(game['game_id']), 'roster')).fetchone()
    if not row:
        return unavailable
    captured = datetime.fromisoformat(row['captured_at'])
    start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
    if (captured.tzinfo is None or start.tzinfo is None or not captured < start
            or not 0 <= (now-captured).total_seconds() <= 300):
        return {**unavailable, 'reason': 'No fresh report observed before the verified start.'}
    if hashlib.sha256(row['payload'].encode()).hexdigest() != row['payload_sha256']:
        raise AuthError('Stored pregame evidence failed its checksum.')
    payload = json.loads(row['payload'])
    if (payload.get('home'), payload.get('away'), payload.get('game_date')) != (
            str(game['home']), str(game['away']), game['game_date']):
        return {**unavailable, 'reason': 'Roster fixture identity changed.'}
    if datetime.fromisoformat(row['start_time_utc'].replace('Z', '+00:00')) != start:
        return {**unavailable, 'reason': 'Fixture start changed after roster collection.'}
    if not isinstance(payload.get('html'), str):
        return {**unavailable, 'reason': 'The latest official roster check did not supply a usable report.'}
    from nhl_pregame import parse_roster
    evidence = parse_roster(payload['html'], game)
    return {**evidence, 'captured_at': row['captured_at'], 'payload_sha256': row['payload_sha256'],
            'used_by_model': False}


def _before_start(prediction):
    start = prediction.get('start_time_utc')
    if start is None:
        return True  # shortcut: legacy callers omit start times; require them when those callers migrate.
    try:
        start = datetime.fromisoformat(start.replace('Z', '+00:00'))
    except (AttributeError, TypeError, ValueError) as error:
        raise AuthError('Invalid prediction start time.') from error
    if start.tzinfo is None:
        raise AuthError('Prediction start time must include its timezone.')
    return datetime.now(timezone.utc) < start


def record_prediction(game_id, prediction, captured_state):
    """Freeze the first prediction seen for a game so history cannot be rewritten."""
    model_sha256 = prediction.get('model_sha256')
    if model_sha256 is not None and (not isinstance(model_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', model_sha256)):
        raise AuthError('Invalid prediction model checksum.')
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        if captured_state == 'FUT' and not _before_start(prediction):
            captured_state = 'AFTER_START'
        connection.execute('''INSERT OR IGNORE INTO prediction_snapshots
            (game_id, game_date, away, home, away_name, home_name, predicted_winner,
             predicted_winner_name, home_probability, captured_at, captured_state, model_sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', (
                int(game_id), prediction['game_date'], prediction['away'], prediction['home'],
                prediction['away_name'], prediction['home_name'], prediction['winner'],
                prediction['winner_name'], float(prediction['home_probability']), _now(),
                str(captured_state), model_sha256,
            ))
    return prediction_snapshot(game_id)


def refresh_pending_prediction(game_id, prediction):
    """Replace an unplayed future pick after the latest daily model retrain."""
    record_prediction(game_id, prediction, 'FUT')
    with _db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        if not _before_start(prediction):
            return prediction_snapshot(game_id)
        connection.execute('''UPDATE prediction_snapshots SET
            game_date = ?, away = ?, home = ?, away_name = ?, home_name = ?,
            predicted_winner = ?, predicted_winner_name = ?, home_probability = ?,
            captured_at = ?, captured_state = 'FUT', model_sha256 = ?
            WHERE game_id = ? AND captured_state = 'FUT' AND actual_winner IS NULL''', (
                prediction['game_date'], prediction['away'], prediction['home'],
                prediction['away_name'], prediction['home_name'], prediction['winner'],
                prediction['winner_name'], float(prediction['home_probability']), _now(), prediction.get('model_sha256'),
                int(game_id),
            ))
    return prediction_snapshot(game_id)


def finalize_prediction(game_id, actual_winner):
    with _db() as connection:
        row = connection.execute(
            'SELECT predicted_winner, captured_state, home, away FROM prediction_snapshots WHERE game_id = ?',
            (int(game_id),)).fetchone()
        if not row:
            return None
        correct = (None if row['captured_state'] != 'FUT'
                   else int(row['predicted_winner'] == actual_winner))
        connection.execute('''UPDATE prediction_snapshots
            SET actual_winner = ?, correct = ? WHERE game_id = ?''',
            (actual_winner, correct, int(game_id)))
        if actual_winner in (row['home'], row['away']):
            connection.execute('UPDATE live_estimates SET home_win = ? WHERE game_id = ?',
                               (int(actual_winner == row['home']), int(game_id)))
    return prediction_snapshot(game_id)


def record_live_estimate(game_id, game_date, state, period, seconds_remaining,
                         home_score, away_score, probability, model_sha256):
    """Freeze the first observed trained estimate in each five-minute match bucket."""
    now = datetime.now(timezone.utc)
    if state not in ('LIVE', 'CRIT') or game_date not in (
            now.date().isoformat(), (now - timedelta(days=1)).date().isoformat()):
        return False  # never reconstruct estimates from old/final games
    values = (game_id, period, seconds_remaining, home_score, away_score)
    if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
        raise AuthError('Invalid live evaluation state.')
    if not (0 < game_id < 10000000000 and 1 <= period <= 10 and 0 <= seconds_remaining <= 1200
            and 0 <= home_score <= 50 and 0 <= away_score <= 50):
        raise AuthError('Invalid live evaluation state.')
    if (not isinstance(probability, (int, float)) or isinstance(probability, bool)
            or not math.isfinite(probability) or not 0 <= probability <= 1
            or not isinstance(model_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', model_sha256)):
        raise AuthError('Invalid live evaluation estimate.')
    elapsed = (period - 1) * 1200 + 1200 - seconds_remaining
    if (period <= 3 and elapsed >= 3600) or (period > 3 and home_score != away_score):
        return False  # exclude result-revealing regulation-end/sudden-death states
    with _db() as connection:
        existing = connection.execute('SELECT actual_winner FROM prediction_snapshots WHERE game_id = ?', (game_id,)).fetchone()
        if existing is None or existing['actual_winner'] is not None:
            return False  # no detached records or stale live responses after final reconciliation
        cursor = connection.execute('''INSERT OR IGNORE INTO live_estimates
            (game_id, bucket, game_date, period, seconds_remaining, home_score, away_score,
             home_probability, model_sha256, captured_at) VALUES (?,?,?,?,?,?,?,?,?,?)''',
            (game_id, elapsed // 300, game_date, period, seconds_remaining, home_score,
             away_score, float(probability), model_sha256, now.isoformat()))
        return cursor.rowcount == 1


def prediction_history(limit=100):
    with _db() as connection:
        query = 'SELECT * FROM prediction_snapshots ORDER BY game_date DESC, game_id DESC'
        rows = (connection.execute(query).fetchall() if limit is None else
                connection.execute(query + ' LIMIT ?', (max(1, int(limit)),)).fetchall())
    return [dict(row) for row in rows]


CONFIDENT_PROBABILITY = 0.6


def wilson_interval(successes, trials, z=1.96):
    """95% Wilson score interval for a hit rate; honest on small samples."""
    if not trials:
        return None, None
    rate = successes / trials
    centre = (rate + z * z / (2 * trials)) / (1 + z * z / trials)
    half = z * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials)) / (1 + z * z / trials)
    return max(0.0, centre - half), min(1.0, centre + half)


def reliability_summary(settled, window_days=7):
    """Live accuracy per week with a 95% band, plus what a calibrated model and simple baselines would score.

    ``settled`` are honestly scored pregame rows (correct in 0/1). "Expected" is the
    mean probability the model gave its own pick: if the probabilities are honest,
    accuracy should wander around that line. "Home team" is the always-pick-home baseline.
    """
    rows = [row for row in settled if row['home_probability'] is not None]
    if not rows:
        return {'windows': [], 'bins': [], 'overall': None}
    start = datetime.fromisoformat(PERFORMANCE_START_DATE).date()

    def stats(group):
        hits = sum(row['correct'] for row in group)
        low, high = wilson_interval(hits, len(group))
        return {
            'scored': len(group), 'success_points': hits, 'accuracy': hits / len(group),
            'low': low, 'high': high,
            'expected': sum(max(row['home_probability'], 1 - row['home_probability']) for row in group) / len(group),
            'home_baseline': sum(row['actual_winner'] == row['home'] for row in group) / len(group),
        }

    windows = {}
    for row in rows:
        offset = (datetime.fromisoformat(row['game_date']).date() - start).days // window_days
        windows.setdefault(offset, []).append(row)
    weekly = []
    for offset in sorted(windows):
        first = start + timedelta(days=offset * window_days)
        weekly.append({'start': first.isoformat(),
                       'end': (first + timedelta(days=window_days - 1)).isoformat(),
                       **stats(windows[offset])})
    bins = []
    for low, high in ((.5, .55), (.55, .6), (.6, .65), (.65, 1.01)):
        group = [row for row in rows if low <= max(row['home_probability'], 1 - row['home_probability']) < high]
        if group:
            bins.append({'from': low, 'to': min(high, 1.0), **stats(group)})
    return {'window_days': window_days, 'windows': weekly, 'bins': bins, 'overall': stats(rows)}


def _game_start_times():
    """Puck-drop time per game from the saved pregame inputs (read only; display grouping by local date)."""
    starts = {}
    try:
        with _db() as connection:
            for table in ('reference_predictions', 'pregame_inputs'):
                for row in connection.execute(
                        f'SELECT game_id, MIN(start_time_utc) FROM {table} GROUP BY game_id').fetchall():
                    if row[1]:
                        starts.setdefault(int(row[0]), str(row[1]))
    except Exception:  # missing table or backend difference: the page falls back to the NHL date
        return {}
    return starts


def prediction_scoreboard(limit=None, through_date=None, model_sha256=None):
    """Count one success or failure point for each honestly scored pregame pick."""
    rows = [row for row in prediction_history(limit)
            if row['game_date'] >= PERFORMANCE_START_DATE and not row['excluded_from_performance']]
    if through_date:
        rows = [row for row in rows if row['game_date'] <= str(through_date)]
    if model_sha256 is not None:
        rows = [row for row in rows if row['model_sha256'] == model_sha256]
    days, games = {}, []
    starts = _game_start_times() if rows else {}
    for row in rows:
        day = days.setdefault(row['game_date'], {
            'date': row['game_date'], 'success_points': 0, 'failure_points': 0,
            'pending': 0, 'not_scored': 0,
        })
        if row['actual_winner'] and row['captured_state'] != 'FUT':
            field = 'not_scored'
        elif row['correct'] == 1:
            field = 'success_points'
        elif row['correct'] == 0:
            field = 'failure_points'
        elif row['actual_winner']:
            field = 'not_scored'
        else:
            field = 'pending'
        day[field] += 1
        # Display only (India dates, 21 Dec): one line per game so the page can regroup the same counts by the
        # viewer's own date of puck drop. Stored rows, keys and results are unchanged.
        games.append({'date': row['game_date'], 'start_time_utc': starts.get(row['game_id']), 'result': field})
    for day in days.values():
        scored = day['success_points'] + day['failure_points']
        day['scored'] = scored
        day['accuracy'] = None if not scored else day['success_points'] / scored
    ordered = sorted(days.values(), key=lambda day: day['date'], reverse=True)
    success = sum(day['success_points'] for day in ordered)
    failure = sum(day['failure_points'] for day in ordered)
    # Confident picks: the frozen pregame probability for the picked team was at least 60%.
    # Same settled rows as the totals above; the threshold was fixed before inspecting live results.
    confident = [row for row in rows if row['correct'] in (0, 1) and row['captured_state'] == 'FUT'
                 and row['home_probability'] is not None
                 and max(row['home_probability'], 1 - row['home_probability']) >= CONFIDENT_PROBABILITY]
    confident_success = sum(row['correct'] for row in confident)
    settled = [row for row in rows if row['correct'] in (0, 1) and row['captured_state'] == 'FUT']
    return {
        'reliability': reliability_summary(settled),
        'days': ordered,
        'games': games,
        'total': {
            'success_points': success, 'failure_points': failure,
            'scored': success + failure,
            'pending': sum(day['pending'] for day in ordered),
            'accuracy': None if success + failure == 0 else success / (success + failure),
        },
        'confident': {
            'threshold': CONFIDENT_PROBABILITY, 'success_points': confident_success,
            'failure_points': len(confident) - confident_success, 'scored': len(confident),
            'accuracy': None if not confident else confident_success / len(confident),
            # Share of all settled pregame picks that were confident (honest coverage next to accuracy).
            'settled': len(settled), 'coverage': None if not settled else len(confident) / len(settled),
        },
    }


def provider_settings(provider, base_url=''):
    prefix = provider.upper()
    default_redirect = f"{base_url.rstrip('/')}/api/auth/{provider}/callback" if base_url else ''
    return {
        'client_id': os.getenv(f'{prefix}_CLIENT_ID', ''),
        'client_secret': os.getenv(f'{prefix}_CLIENT_SECRET', ''),
        'redirect_uri': os.getenv(f'{prefix}_REDIRECT_URI', default_redirect),
    }


def provider_status(base_url):
    return {name: bool(base_url) and all(provider_settings(name, base_url).values()) and
        provider_settings(name, base_url)['redirect_uri'] == f'{base_url.rstrip("/")}/api/auth/{name}/callback' and (
        name != 'apple' or (urlparse(provider_settings(name, base_url)['redirect_uri']).scheme == 'https'
                            and urlparse(provider_settings(name, base_url)['redirect_uri']).hostname
                            not in ('localhost', '127.0.0.1'))) for name in PROVIDERS}


def authorization_url(provider, base_url, state, nonce):
    config = provider_settings(provider, base_url)
    if not all(config.values()):
        raise AuthError(f'{provider.title()} sign-in needs server credentials.')
    if not provider_status(base_url)[provider]:
        raise AuthError('Sign-in needs the registered website callback; Apple also requires a public HTTPS website.')
    params = {
        'client_id': config['client_id'], 'redirect_uri': config['redirect_uri'],
        'response_type': 'code', 'state': state, 'nonce': nonce,
        'scope': 'openid email profile' if provider == 'google' else 'name email',
    }
    if provider == 'google':
        params['prompt'] = 'select_account'
    else:
        params['response_mode'] = 'form_post'
    return f"{PROVIDERS[provider]['authorize']}?{urlencode(params)}", config


def _identity_url(url):
    parsed = urlparse(url)
    if (parsed.scheme != 'https' or parsed.hostname not in IDENTITY_HOSTS or parsed.username
            or parsed.password or parsed.port not in (None, 443)):
        raise AuthError('Refusing an unexpected identity-provider address.')


class IdentityRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _identity_url(newurl)
        if urlparse(newurl).hostname != urlparse(req.full_url).hostname:
            raise AuthError('Refusing a cross-host identity-provider redirect.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request_json(url, data=None, headers=None):
    _identity_url(url)
    body = urlencode(data).encode() if data is not None else None
    request = Request(url, data=body, headers=headers or {})
    try:
        with build_opener(IdentityRedirect()).open(request, timeout=12) as response:
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise AuthError('The identity provider returned an oversized response.')
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise AuthError('The identity provider returned an invalid response.')
            return payload
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise AuthError('The identity provider could not complete sign-in.') from exc


def _jwt_json(part):
    try:
        payload = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        if not isinstance(payload, dict):
            raise ValueError('Invalid token payload')
        return payload
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise AuthError('The identity provider returned an invalid identity token.') from exc


def _verified_apple_profile(token, client_id, nonce):
    """Verify Apple's RS256 signature and required OpenID Connect claims."""
    parts = str(token).split('.')
    if len(parts) != 3:
        raise AuthError('Apple returned an invalid identity token.')
    header, profile = _jwt_json(parts[0]), _jwt_json(parts[1])
    keys = _request_json(APPLE_KEYS_URL).get('keys', [])
    key = next((item for item in keys
                if item.get('kid') == header.get('kid') and item.get('alg') == 'RS256'), None)
    if header.get('alg') != 'RS256' or not key:
        raise AuthError('Apple identity token signing key is invalid.')
    try:
        modulus = int.from_bytes(base64.urlsafe_b64decode(key['n'] + '=' * (-len(key['n']) % 4)), 'big')
        exponent = int.from_bytes(base64.urlsafe_b64decode(key['e'] + '=' * (-len(key['e']) % 4)), 'big')
        signature = base64.urlsafe_b64decode(parts[2] + '=' * (-len(parts[2]) % 4))
    except (KeyError, binascii.Error, ValueError) as exc:
        raise AuthError('Apple identity token signing key is invalid.') from exc
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size or int.from_bytes(signature, 'big') >= modulus:
        raise AuthError('Apple identity token signature is invalid.')
    decoded = pow(int.from_bytes(signature, 'big'), exponent, modulus).to_bytes(size, 'big')
    digest_info = bytes.fromhex('3031300d060960864801650304020105000420') + hashlib.sha256(
        f'{parts[0]}.{parts[1]}'.encode()).digest()
    padding = size - len(digest_info) - 3
    expected = b'\x00\x01' + b'\xff' * padding + b'\x00' + digest_info
    audience = profile.get('aud')
    valid_audience = client_id in audience if isinstance(audience, list) else audience == client_id
    try:
        expires = int(profile.get('exp', 0))
    except (TypeError, ValueError) as exc:
        raise AuthError('Apple identity token expiry is invalid.') from exc
    if (padding < 8 or not hmac.compare_digest(decoded, expected)
            or profile.get('iss') != 'https://appleid.apple.com' or not valid_audience
            or expires <= int(time.time())
            or not hmac.compare_digest(str(profile.get('nonce', '')), str(nonce))):
        raise AuthError('Apple identity token claims are invalid.')
    return profile


def verified_profile(provider, code, nonce, base_url):
    config = provider_settings(provider, base_url)
    tokens = _request_json(PROVIDERS[provider]['token'], {
        'client_id': config['client_id'], 'client_secret': config['client_secret'],
        'code': code, 'grant_type': 'authorization_code',
        'redirect_uri': config['redirect_uri'],
    })
    if provider == 'google':
        token = tokens.get('access_token')
        if not isinstance(token, str) or not 1 <= len(token) <= 8192 or any(character.isspace() for character in token):
            raise AuthError('Google did not return a valid access token.')
        profile = _request_json(PROVIDERS[provider]['userinfo'], headers={
            'Authorization': f'Bearer {token}'})
    else:
        profile = _verified_apple_profile(tokens.get('id_token'), config['client_id'], nonce)
    if profile.get('email_verified') not in (True, 'true') or not profile.get('email'):
        raise AuthError(f'{provider.title()} did not return a verified email address.')
    subject = profile.get('sub')
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
        raise AuthError(f'{provider.title()} did not return a valid account identifier.')
    return {'email': profile['email'], 'subject': subject}
