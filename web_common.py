"""Request plumbing shared by the full app (app.py) and the slim hosted web server (deploy/render_web.py).

Moved verbatim out of app.AppHandler so both servers use one copy of the security headers, host/origin checks,
rate limits, sign-in, sign-up, password recovery, email verification, OAuth and admin account routes.
Only the standard library, auth.py and admin.py are imported here: no pandas or model code, so the
hosted web server stays small. app.AppHandler adds the prediction routes through the _app_get/_predict hooks.
"""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from urllib.parse import parse_qs, quote, urlparse

import auth

PROJECT_DIR = Path(__file__).resolve().parent
WEB_DIR = PROJECT_DIR / 'web'
MAX_REQUEST_BYTES = 8 * 1024
MAX_RATE_BUCKETS = 100000
SESSION_COOKIE = 'ie_session'
OAUTH_COOKIE = 'ie_oauth'

SERVER_OPTIONS = {'host': '127.0.0.1', 'port': 8000, 'threads': 8,
    'trusted_proxy': '127.0.0.1', 'trusted_proxy_headers': {'x-forwarded-for'},
    'max_request_body_size': 8192, 'channel_timeout': 30,
    'connection_limit': 1024, 'asyncore_use_poll': sys.platform != 'darwin'}

# Page paths -> (key, title, heading, description); moved from app.py so the slim web server knows them too.
PAGE_ROUTES = {
    '/goal-prediction': ('goal-prediction', 'Goal prediction', 'Live goal & point predictions', 'Integer final-score predictions for actual fixtures, updated with the live game.'),
    '/goal-performance': ('goal-performance', 'Goal performance', 'Goal prediction performance', 'Exact-score results for pregame and genuinely observed live forecasts.'),
    '/': ('dashboard', 'Dashboard', 'Today on the ice', 'Today’s picks, live games and how the picks are doing.'),
    '/live': ('live', 'Live Scores', 'Live scores & results', 'Scores, periods, goals and results—without prediction picks.'),
    '/predictions': ('predictions', 'Match Predictions', 'Match predictions', 'Today’s pregame picks and changing in-game estimates, in one place.'),
    '/my-team': ('my-team', 'Will My Team Win?', 'Will my team win?', 'Build your own matchup and explore your favourite team’s chances.'),
    '/schedule': ('schedule', 'Match Schedule', 'Match schedule', 'Past and upcoming games by date.'),
    '/performance': ('performance', 'Performance', 'Prediction performance', f'Performance since {auth.PERFORMANCE_START_DATE}, when the model changed.'),
    '/archive': ('archive', 'Season Archive', 'Season archive', 'Every played game, score and result, newest first.'),
    '/teams': ('teams', 'Team Records', 'Team records', 'Standings, recent form and previous game results.'),
    '/guide': ('guide', 'Hockey Guide', 'Hockey guide', 'The NHL, its rules and how to read IceEdge, in two minutes.'),
    '/account': ('account', 'Account', 'Account', 'Your sign-in details.'),
}

FEED_UNAVAILABLE_MESSAGE = ('Live NHL data is temporarily unavailable from the official NHL feed. '
                            'Saved predictions are unchanged and the app retries automatically.')


def friendly_feed_error(error):
    """Replace raw provider download errors (URLs, HTTP codes) with a clear in-app message."""
    text = str(error)
    if text.startswith(('Could not download ', 'NHL API returned', 'Unexpected NHL API', 'NHL API response exceeded')):
        logging.getLogger(__name__).warning('NHL feed unavailable: %s', text)
        return FEED_UNAVAILABLE_MESSAGE
    if text.startswith(('Invalid isoformat string', 'month must be in', 'day is out of range', 'year ')):
        return 'Choose a valid date (YYYY-MM-DD).'
    return text


def hosted_options(environ=None):
    """Container settings: listen on $PORT on all interfaces, trust one platform proxy hop for client IPs.

    Only used when ICEEDGE_HOST is set (the Dockerfile sets 0.0.0.0); localhost keeps SERVER_OPTIONS unchanged.
    """
    environ = os.environ if environ is None else environ
    host = environ.get('ICEEDGE_HOST', '').strip()
    if not host:
        return dict(SERVER_OPTIONS)
    port = int(environ.get('PORT') or 7860)
    if not 1024 <= port <= 65535:
        raise ValueError('PORT must be between 1024 and 65535.')
    options = {**SERVER_OPTIONS, 'host': host, 'port': port}
    if environ.get('ICEEDGE_TRUST_PLATFORM_PROXY', '1') == '1':
        # HF Spaces / Render put exactly one proxy in front; it sets X-Forwarded-For/-Proto.
        options.update(trusted_proxy='*', trusted_proxy_count=1,
                       trusted_proxy_headers={'x-forwarded-for', 'x-forwarded-proto'})
    return options


class AccountServerMixin:
    """Rate limits and the account-mail queue (moved from app.LocalServer)."""

    def init_accounts(self):
        self._mail_slots = threading.BoundedSemaphore(8)
        self._mail_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='account-mail')
        self._request_times = defaultdict(deque)
        self._rate_lock = threading.Lock()
        self._last_rate_cleanup = -60.0

    def queue_recovery(self, email, base_url):
        if not self._mail_slots.acquire(blocking=False):
            return False
        def deliver():
            try:
                auth.send_password_recovery(email, base_url)
            except Exception as exc:
                logging.getLogger(__name__).error('Account recovery delivery failed (%s)', type(exc).__name__)
            finally:
                self._mail_slots.release()
        try:
            self._mail_pool.submit(deliver)
        except RuntimeError:
            self._mail_slots.release()
            return False
        return True

    def max_rate_buckets(self):
        return MAX_RATE_BUCKETS

    def rate_limited(self, address, limit=120, window=60):
        now = time.monotonic()
        with self._rate_lock:
            if now - self._last_rate_cleanup >= 60:
                self._request_times = defaultdict(deque, {key: values for key, values in self._request_times.items()
                    if values and now - values[-1] <= 600})
                self._last_rate_cleanup = now
            if address not in self._request_times and len(self._request_times) >= self.max_rate_buckets():
                return True
            attempts = self._request_times[address]
            while attempts and now - attempts[0] > window:
                attempts.popleft()
            if len(attempts) >= limit:
                return True
            attempts.append(now)
            return False


class WSGIAdapter:
    """Turn one WSGI request into a handler call (mixed in before a CommonHandler subclass)."""

    def __init__(self, environ, service):
        self.server = service
        self.command = environ['REQUEST_METHOD']
        self.path = quote(environ.get('SCRIPT_NAME', '') + environ.get('PATH_INFO', '/'))
        if environ.get('QUERY_STRING'):
            self.path += '?' + environ['QUERY_STRING']
        self.client_address = (environ.get('REMOTE_ADDR', '127.0.0.1'), 0)
        self.headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                self.headers[key[5:].replace('_', '-')] = value
        for key in ('CONTENT_TYPE', 'CONTENT_LENGTH'):
            if environ.get(key):
                self.headers[key.replace('_', '-')] = environ[key]
        self.rfile = environ['wsgi.input']
        self.response_headers = []
        method = getattr(self, f'do_{self.command}', self._method_not_allowed)
        method()

    def send_header(self, name, value):
        self.response_headers.append((name, value))

    def _send_bytes(self, status, body, content_type, headers=None, cache='no-store'):
        self.status = f'{status} {HTTPStatus(status).phrase}'
        self.body = body
        self._security_headers(content_type, cache)
        self.response_headers.extend(headers or [])
        self.send_header('Content-Length', str(len(body)))


def wsgi_application(service, handler_class):
    def application(environ, start_response):
        response = handler_class(environ, service)
        start_response(response.status, response.response_headers)
        return [response.body]
    return application


class CommonHandler(BaseHTTPRequestHandler):
    server_version = 'IceEdge'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def version_string(self):
        return self.server_version

    def _security_headers(self, content_type, cache='no-store'):
        self.send_header('Content-Type', content_type)
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "img-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Cache-Control', cache)

    def _allowed_host(self):
        host = self.headers.get('Host', '').lower()
        return bool(host) and host in {f'127.0.0.1:{self.server.server_port}',
                        f'localhost:{self.server.server_port}',
                        urlparse(os.getenv('ICEEDGE_PUBLIC_ORIGIN', '')).netloc.lower()}

    def _send_bytes(self, status, body, content_type, headers=None, cache='no-store'):
        self.send_response(status)
        self._security_headers(content_type, cache)
        for name, value in headers or []:
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status, payload, headers=None):
        body = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode('utf-8')
        self._send_bytes(status, body, 'application/json; charset=utf-8', headers)

    def _not_found(self, path=None):
        """Browsers get a styled 404 page; /api/ callers and scripts keep the JSON error (audit 21 Dec)."""
        path = urlparse(self.path).path if path is None else path
        accept = self.headers.get('Accept', '') if self.headers else ''
        if not path.startswith('/api/') and 'text/html' in accept:
            self._send_bytes(404, (WEB_DIR / 'not-found.html').read_bytes(), 'text/html; charset=utf-8')
        else:
            self._json(404, {'error': 'Not found.'})

    def _asset(self, filename, content_type):
        self._send_bytes(200, (WEB_DIR / filename).read_bytes(), content_type)

    def _video(self, filename='ice-motion.mp4'):
        body = (WEB_DIR / filename).read_bytes()
        size = len(body)
        headers = [('Accept-Ranges', 'bytes')]
        requested = self.headers.get('Range')
        if not requested:
            self._send_bytes(200, body, 'video/mp4', headers)
            return
        try:
            if not requested.startswith('bytes=') or ',' in requested:
                raise ValueError('Unsupported range')
            left, right = requested[6:].split('-')
            if left:
                start, end = int(left), min(int(right) if right else size - 1, size - 1)
            else:
                length = int(right)
                if length <= 0:
                    raise ValueError('Invalid suffix')
                start, end = max(0, size - length), size - 1
            if start < 0 or start >= size or end < start:
                raise ValueError('Invalid range')
        except ValueError:
            self._send_bytes(416, b'', 'video/mp4', headers + [('Content-Range', f'bytes */{size}')])
            return
        self._send_bytes(206, body[start:end + 1], 'video/mp4',
                         headers + [('Content-Range', f'bytes {start}-{end}/{size}')])

    def _redirect(self, location, cookies=()):
        headers = [('Location', location)] + [('Set-Cookie', cookie) for cookie in cookies]
        self._send_bytes(303, b'', 'text/plain; charset=utf-8', headers)

    def _cookies(self):
        cookie = SimpleCookie()
        cookie.load(self.headers.get('Cookie', ''))
        return {key: value.value for key, value in cookie.items()}

    def _user(self):
        if not getattr(self, '_auth_checked', False):
            self._request_user = auth.user_from_session(self._cookies().get(SESSION_COOKIE))
            self._auth_checked = True
        return self._request_user

    def _base_url(self):
        # Requests to this Mac's own address (localhost) keep working beside the private Tailscale address.
        host = self.headers.get('Host', '').lower()
        if host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'):
            return f'http://{host}'
        return os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/') or f"http://{self.headers.get('Host')}"

    def _sport_return(self):
        # Kept for the sign-in flows: the old other-sport return cookie is still cleared, and sign-in opens home.
        return '/'

    @staticmethod
    def _session_cookie(token, secure=False, remember=True):
        # remember=False -> browser-session cookie (ends when the browser closes).
        lifetime = f'Max-Age={30 * 86400}; ' if remember else ''
        return (f'{SESSION_COOKIE}={token}; Path=/; {lifetime}HttpOnly; '
                f'SameSite=Strict{"; Secure" if secure else ""}')

    @staticmethod
    def _clear_cookie(name):
        return f'{name}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict'

    def _read_json(self):
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Content-Type must be application/json.')
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('Invalid request size.') from None
        if length <= 0 or length > MAX_REQUEST_BYTES:
            raise ValueError('Invalid request size.')
        try:
            return json.loads(self.rfile.read(length))
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Never echo Python parser internals to visitors (deep QA 4).
            raise ValueError('Send a valid JSON request.') from None

    def _request_allowed(self):
        self._auth_checked = False
        if not self._allowed_host():
            self._json(421, {'error': 'Invalid host.'})
            return False
        origin = self.headers.get('Origin')
        if (self.command == 'POST' and urlparse(self.path).path != '/api/auth/apple/callback'
                and self.headers.get('Sec-Fetch-Site') == 'cross-site'):
            self._json(403, {'error': 'Invalid request origin.'})
            return False
        if (self.command == 'POST' and urlparse(self.path).path != '/api/auth/apple/callback'
                and origin and origin != self._base_url()):
            self._json(403, {'error': 'Invalid request origin.'})
            return False
        if urlparse(self.path).path.startswith('/api/'):
            user = self._user()
            address = 'user:' + user['id'] if user else self.client_address[0]
            if self.server.rate_limited(address):
                self._json(429, {'error': 'Too many requests. Try again in one minute.'})
                return False
        return True


    # --- hooks the concrete server overrides -------------------------------------------------------
    def _app_get(self, parsed):
        """Serve app-specific GET routes; return False when the path is not one of them."""
        return False

    def _active_teams(self):
        return []

    def _admin_summary(self):
        raise ValueError('Admin summary unavailable.')

    def _predict(self):
        self._json(404, {'error': 'Not found.'})

    def do_GET(self):
        if not self._request_allowed():
            return
        parsed = urlparse(self.path)
        try:
            if not self._app_get(parsed) and not self._common_get(parsed):
                self._not_found(parsed.path)
        except (RuntimeError, ValueError) as exc:
            self._json(400, {'error': friendly_feed_error(exc)})

    def _common_get(self, parsed):
        if parsed.path == '/health':
            self._json(200, {'status': 'ok'})
        elif parsed.path in ('/login', '/signup'):
            # /signup serves the same page; login.js opens the card in sign-up mode.
            # Preserve provider/linking errors even for an already signed-in customer.
            query = parse_qs(parsed.query)
            destination = '/verify-email' if query.get('next') == ['/verify-email'] else '/'
            if self._user() and 'error' not in query:
                self._redirect(destination)
            else:
                self._asset('login.html', 'text/html; charset=utf-8')
        elif parsed.path == '/verify-email':
            self._asset('verify-email.html', 'text/html; charset=utf-8')
        elif parsed.path == '/verify-email.js':
            self._asset('verify-email.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/reset-password':
            self._asset('reset-password.html', 'text/html; charset=utf-8')
        elif parsed.path == '/reset-password.js':
            self._asset('reset-password.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/api/account':
            user = self._user()
            if not user:
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            self._json(200, {**user, **auth.email_verification_status(user['id']),
                'verification_available': auth.mail_settings(self._base_url()) is not None})
        elif parsed.path in ('/sports.css', '/sport-ui.js'):
            self._asset(parsed.path[1:], 'text/css; charset=utf-8' if parsed.path.endswith('.css') else 'text/javascript; charset=utf-8')
        elif parsed.path == '/backtest.js':
            self._asset('backtest.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/fixed-goals.js':
            self._asset('fixed-goals.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/goal-app.js':
            self._asset('goal-app.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/app.css':
            self._asset('app.css', 'text/css; charset=utf-8')
        elif parsed.path == '/graphite.css':
            self._asset('graphite.css', 'text/css; charset=utf-8')
        elif parsed.path == '/theme.js':
            self._asset('theme.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/team-colors.js':
            self._asset('team-colors.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/ibm-plex-sans.woff2':
            self._send_bytes(200, (WEB_DIR / 'ibm-plex-sans.woff2').read_bytes(), 'font/woff2', cache='public, max-age=604800')
        elif parsed.path == '/app.js':
            self._asset('app.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/login.js':
            self._asset('login.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/shot.js':
            self._asset('shot.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/shot-login.css':
            self._asset('shot-login.css', 'text/css; charset=utf-8')
        elif parsed.path == '/motion.js':
            self._asset('motion.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/shot-arena.jpg':
            self._asset('shot-arena.jpg', 'image/jpeg')
        elif parsed.path == '/shot-stick.png':
            self._asset('shot-stick.png', 'image/png')
        elif parsed.path == '/arena-realistic.png':
            self._asset('arena-realistic.png', 'image/png')
        elif parsed.path == '/arena-player.png':
            self._asset('arena-player.png', 'image/png')
        elif parsed.path == '/arena.js':
            self._asset('arena.js', 'text/javascript; charset=utf-8')
        elif parsed.path == '/ice-poster.png':
            self._asset('ice-poster.png', 'image/png')
        elif parsed.path == '/ice-motion.mp4':
            self._video()
        elif parsed.path == '/ice-goal.mp4':
            self._video('ice-goal.mp4')
        elif parsed.path == '/ice-goal-poster.png':
            self._asset('ice-goal-poster.png', 'image/png')
        elif parsed.path == '/iceedge-cinematic.mp4':
            self._video('iceedge-cinematic.mp4')
        elif parsed.path == '/iceedge-cinematic-poster.png':
            self._asset('iceedge-cinematic-poster.png', 'image/png')
        elif parsed.path == '/iceedge-mark.svg':
            self._asset('iceedge-mark.svg', 'image/svg+xml')
        elif parsed.path.startswith('/logos/') and parsed.path in {f"/logos/{team['abbreviation']}.svg"
                             for team in self._active_teams()}:
            self._asset('logos/' + parsed.path.rsplit('/', 1)[-1], 'image/svg+xml')
        elif parsed.path == '/api/auth/providers':
            self._json(200, auth.provider_status(self._base_url()))
        elif parsed.path in ('/api/auth/google', '/api/auth/apple'):
            provider = parsed.path.rsplit('/', 1)[-1]
            query = parse_qs(parsed.query, keep_blank_values=True)
            if query and query != {'link': ['1']}:
                raise ValueError('Invalid sign-in options.')
            linking_token = self._cookies().get(SESSION_COOKIE) if query else None
            if query and not self._user():
                self._json(401, {'error': 'Sign in before connecting a provider.'})
                return True
            state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            try:
                location, config = auth.authorization_url(
                    provider, self._base_url(), state, nonce)
                auth.create_oauth_flow(provider, state, nonce, linking_token)
            except auth.AuthError as exc:
                self._redirect(f'/login?error={quote(str(exc))}')
                return True
            secure = config['redirect_uri'].startswith('https://')
            same_site = 'None' if provider == 'apple' else 'Lax'
            cookie = (f'{OAUTH_COOKIE}={provider}.{state}.{nonce}; Path=/; Max-Age=600; '
                      f'HttpOnly; SameSite={same_site}{"; Secure" if secure else ""}')
            self._redirect(location, (cookie,))
        elif parsed.path == '/api/auth/google/callback':
            query = parse_qs(parsed.query)
            self._oauth_callback('google', query)
        elif parsed.path in ('/admin', '/admin.js', '/api/admin/summary', '/api/admin/users'):
            import admin
            user = self._user()
            if parsed.path == '/admin' and not user:
                self._redirect('/login')
            elif not admin.is_admin(user):  # same answer as an unknown page: do not reveal the admin area
                self._json(404, {'error': 'Not found.'})
            elif parsed.path == '/admin':
                self._asset('admin.html', 'text/html; charset=utf-8')
            elif parsed.path == '/admin.js':
                self._asset('admin.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/api/admin/users':
                self._json(200, {'me': user['id'], 'users': admin.list_users()})
            else:
                self._json(200, self._admin_summary())
        else:
            return False
        return True

    def do_POST(self):
        if not self._request_allowed():
            return
        path = urlparse(self.path).path
        if path == '/api/auth/apple/callback':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if (not 0 < length <= MAX_REQUEST_BYTES or
                        self.headers.get_content_type() != 'application/x-www-form-urlencoded'):
                    raise ValueError('Invalid sign-in response.')
                form = parse_qs(self.rfile.read(length).decode('utf-8'))
                self._oauth_callback('apple', form)
            except (ValueError, UnicodeDecodeError):
                self._redirect('/login?error=Invalid%20sign-in%20response.')
            return
        if path in ('/api/auth/signup', '/api/auth/login'):
            try:
                payload = self._read_json()
                if (not isinstance(payload, dict) or set(payload) - {'remember'} != {'email', 'password'}
                        or not isinstance(payload.get('remember', True), bool)):
                    raise ValueError('Email and password are required.')
                if (self.server.rate_limited('auth-ip:' + self.client_address[0], 10, 60)
                        or self.server.rate_limited('auth-email:' + hashlib.sha256(
                            str(payload['email']).strip().lower().encode()).hexdigest(), 10, 300)):
                    self._json(429, {'error': 'Too many sign-in attempts. Try again later.'})
                    return
                user = (auth.create_user if path.endswith('signup') else auth.verify_user)(
                    payload['email'], payload['password'])
                token = auth.issue_session(user['id'])
                self._json(200, {**user, 'redirect': self._sport_return()}, [('Set-Cookie', self._session_cookie(
                    token, self._base_url().startswith('https://'), payload.get('remember', True))),
                    ('Set-Cookie', self._clear_cookie('ie_sport_return'))])
            except (auth.AuthError, json.JSONDecodeError, TypeError, ValueError) as exc:
                self._json(400 if path.endswith('signup') else 401, {'error': str(exc)})
            return
        if path in ('/api/auth/recovery/request', '/api/auth/recovery/confirm'):
            try:
                payload = self._read_json()
                required = {'email'} if path.endswith('request') else {'token', 'password'}
                if not isinstance(payload, dict) or set(payload) != required:
                    raise ValueError('Invalid password recovery request.')
                if self.server.rate_limited('recovery-ip:' + self.client_address[0], 10, 60):
                    self._json(429, {'error': 'Too many recovery attempts. Try again later.'})
                    return
                if path.endswith('request'):
                    email = auth.recovery_email(payload['email'])
                    if self.server.rate_limited('recovery-email:' + hashlib.sha256(email.encode()).hexdigest(), 3, 300):
                        self._json(429, {'error': 'Too many recovery attempts. Try again later.'})
                        return
                    if auth.mail_settings(self._base_url()) is None:
                        self._json(503, {'error': 'Email delivery is not configured yet. Your account is unchanged.'})
                    elif not self.server.queue_recovery(email, self._base_url()):
                        self._json(429, {'error': 'Recovery is busy. Try again later.'})
                    else:
                        self._json(202, {'message': 'If an account uses this email, a reset link will be sent. Check your inbox or spam folder.'})
                else:
                    self._json(200, auth.reset_password(payload['token'], payload['password']))
            except (auth.AuthError, TypeError, ValueError) as exc:
                self._json(400, {'error': str(exc)})
            return
        if path == '/api/auth/logout':
            auth.end_session(self._cookies().get(SESSION_COOKIE))
            self._json(200, {'status': 'signed out'}, [
                ('Set-Cookie', self._clear_cookie(SESSION_COOKIE)), ('Set-Cookie', self._clear_cookie('ie_sport_return'))])
            return
        user = self._user()
        if not user:
            self._json(401, {'error': 'Sign in to continue.'})
            return
        if path in ('/api/admin/delete-user', '/api/admin/sign-out-user'):
            import admin
            if not admin.is_admin(user):
                self._json(404, {'error': 'Not found.'})
                return
            try:
                payload = self._read_json()
                if not isinstance(payload, dict) or set(payload) != {'user_id'}:
                    raise ValueError('Invalid admin request.')
                action = admin.delete_user if path.endswith('delete-user') else admin.sign_out_user
                self._json(200, action(user, payload['user_id']))
            except (TypeError, ValueError) as exc:
                self._json(400, {'error': str(exc)})
            return
        if path in ('/api/auth/verification/request', '/api/auth/verification/confirm'):
            try:
                payload = self._read_json()
                required = set() if path.endswith('request') else {'token'}
                if not isinstance(payload, dict) or set(payload) != required:
                    raise ValueError('Invalid verification request.')
                if (self.server.rate_limited('verify-ip:' + self.client_address[0], 10, 60)
                        or self.server.rate_limited('verify-user:' + user['id'], 5, 300)):
                    self._json(429, {'error': 'Too many verification attempts. Try again later.'})
                    return
                if path.endswith('request'):
                    if self.server.rate_limited('verify-resend:' + user['id'], 1, 60):
                        self._json(429, {'error': 'Wait one minute before requesting another verification email.'})
                        return
                    if auth.mail_settings(self._base_url()) is None:
                        self._json(503, {'error': 'Email delivery is not configured yet. Your account is unchanged.'})
                        return
                    self._json(202, auth.send_email_verification(user, self._base_url()))
                else:
                    self._json(200, auth.confirm_email_verification(user['id'], payload['token']))
            except (auth.AuthError, TypeError, ValueError) as exc:
                self._json(400, {'error': str(exc)})
            return
        if path != '/api/predict':
            self._json(404, {'error': 'Not found.'})
            return
        self._predict()

    def _oauth_callback(self, provider, params):
        if any(len(params.get(key, [])) != 1 for key in ('state',)) or any(
                len(params.get(key, [])) > 1 for key in ('code', 'error')):
            self._redirect('/login?error=Invalid%20sign-in%20response.', (self._clear_cookie(OAUTH_COOKIE),))
            return
        state = (params.get('state') or [''])[0]
        code = (params.get('code') or [''])[0]
        error = (params.get('error') or [''])[0]
        try:
            saved_provider, saved_state, nonce = self._cookies().get(OAUTH_COOKIE, '').split('.', 2)
        except ValueError:
            saved_provider = saved_state = nonce = ''
        if (saved_provider != provider or not auth.FLOW_TOKEN.fullmatch(state)
                or not auth.FLOW_TOKEN.fullmatch(saved_state) or not hmac.compare_digest(saved_state, state)):
            self._redirect('/login?error=Sign-in%20session%20expired.', (self._clear_cookie(OAUTH_COOKIE),))
            return
        try:
            flow = auth.consume_oauth_flow(provider, state, nonce)
            if error or not code or len(code) > MAX_REQUEST_BYTES:
                raise auth.AuthError('Sign-in was cancelled or returned an invalid response.')
            profile = auth.verified_profile(provider, code, flow['nonce'], self._base_url())
            user = auth.verified_social_user(provider, profile, flow['linking_session'])
            token = auth.issue_session(user['id'])
        except auth.AuthError as exc:
            self._redirect(f'/login?error={quote(str(exc))}', (self._clear_cookie(OAUTH_COOKIE),))
            return
        self._redirect(self._sport_return(), (self._session_cookie(token, self._base_url().startswith('https://')),
                             self._clear_cookie(OAUTH_COOKIE), self._clear_cookie('ie_sport_return')))

    def do_OPTIONS(self):
        self._method_not_allowed()

    def do_HEAD(self):
        self._method_not_allowed()

    def do_PUT(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def do_TRACE(self):
        self._method_not_allowed()

    def _method_not_allowed(self):
        if self._request_allowed():
            self._json(405, {'error': 'Method not allowed.'})

    def log_message(self, _format_string, *_args):
        return

