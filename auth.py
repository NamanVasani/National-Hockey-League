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


DB_PATH = Path(os.getenv('ICEEDGE_DB', Path(__file__).resolve().parent / 'data' / 'iceedge.sqlite3'))
EMAIL = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+\Z')
SESSION_DAYS = 30
DB_SCHEMA_VERSION = 1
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
                    connection.execute(f'PRAGMA user_version = {DB_SCHEMA_VERSION}')
                    connection.commit()
        with connection:
            yield connection
    finally:
        connection.close()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600_000).hex()


def create_user(email, password):
    if not isinstance(email, str) or not isinstance(password, str):
        raise AuthError('Email and password must be text.')
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise AuthError('Enter a valid email address.')
    if not 10 <= len(str(password)) <= 128:
        raise AuthError('Password must contain 10 to 128 characters.')
    user_id, salt = secrets.token_hex(16), secrets.token_hex(16)
    with _db() as connection:
        try:
            connection.execute('INSERT INTO users (id, email, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)', (
                user_id, email, salt, _hash_password(password, salt), _now()))
        except sqlite3.IntegrityError as exc:
            raise AuthError('An account with this email already exists.') from exc
    return {'id': user_id, 'email': email}


def verify_user(email, password):
    if not isinstance(email, str) or not isinstance(password, str) or not 10 <= len(password) <= 128:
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
        if settings['provider'] == 'resend':
            request = Request('https://api.resend.com/emails', method='POST',
                data=json.dumps({'from': settings['sender'], 'to': [user['email']],
                    'subject': str(message['Subject']), 'text': message.get_content()}).encode(),
                headers={'Authorization': 'Bearer ' + settings['key'], 'Content-Type': 'application/json',
                    'Idempotency-Key': 'verify-' + hashlib.sha256(token.encode()).hexdigest()})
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
                refused = mail.send_message(message, from_addr=settings['sender'], to_addrs=[user['email']])
                if refused:
                    raise OSError('Delivery rejected')
    except (OSError, ValueError) as exc:
        with _db() as connection:
            connection.execute('DELETE FROM email_verifications WHERE user_id = ? AND token_hash = ?',
                (user['id'], hashlib.sha256(token.encode()).hexdigest()))
        raise AuthError('Verification email could not be sent. Please try again later.') from exc
    return {'status': 'sent', 'message': 'Verification email accepted for delivery. Check your inbox or spam folder.'}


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


def record_prediction(game_id, prediction, captured_state):
    """Freeze the first prediction seen for a game so history cannot be rewritten."""
    model_sha256 = prediction.get('model_sha256')
    if model_sha256 is not None and (not isinstance(model_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', model_sha256)):
        raise AuthError('Invalid prediction model checksum.')
    with _db() as connection:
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


def prediction_scoreboard(limit=None, through_date=None):
    """Count one success or failure point for each honestly scored pregame pick."""
    rows = [row for row in prediction_history(limit)
            if row['game_date'] >= PERFORMANCE_START_DATE and not row['excluded_from_performance']]
    if through_date:
        rows = [row for row in rows if row['game_date'] <= str(through_date)]
    days = {}
    for row in rows:
        day = days.setdefault(row['game_date'], {
            'date': row['game_date'], 'success_points': 0, 'failure_points': 0,
            'pending': 0, 'not_scored': 0,
        })
        if row['actual_winner'] and row['captured_state'] != 'FUT':
            day['not_scored'] += 1
        elif row['correct'] == 1:
            day['success_points'] += 1
        elif row['correct'] == 0:
            day['failure_points'] += 1
        elif row['actual_winner']:
            day['not_scored'] += 1
        else:
            day['pending'] += 1
    for day in days.values():
        scored = day['success_points'] + day['failure_points']
        day['scored'] = scored
        day['accuracy'] = None if not scored else day['success_points'] / scored
    ordered = sorted(days.values(), key=lambda day: day['date'], reverse=True)
    success = sum(day['success_points'] for day in ordered)
    failure = sum(day['failure_points'] for day in ordered)
    return {
        'days': ordered,
        'total': {
            'success_points': success, 'failure_points': failure,
            'scored': success + failure,
            'pending': sum(day['pending'] for day in ordered),
            'accuracy': None if success + failure == 0 else success / (success + failure),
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
