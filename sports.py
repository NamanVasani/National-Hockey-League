"""NHL-only sport registry and small shared helpers.

IceEdge used to cover football, basketball, tennis, volleyball, rugby and table tennis as well. Those sports were
removed on 2026-12-16 (NHL-only clean-up). The full multi-sport code is kept in the git tag
`archive/multi-sport-2026-12-16`, the branch `archive/multi-sport` and in ~/Desktop/PROJECT/IceEdge-other-sports-archive.

This module keeps the names the NHL code still imports (the pinned `goal_prediction.py` reads `SPORTS`, `SportsHub`,
`selection` and `validate_day`; `nhl_game_centre.py` uses `download` for ESPN injury reports).
"""
from datetime import date, timedelta
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

SPORTS = {
    'nhl': {'name': 'NHL', 'noun': 'team', 'surface': 'ice', 'tagline': 'Your edge on the ice.',
            'story': 'The rink comes alive.', 'action': 'A player. A puck. One clean shot.',
            'competitions': [('nhl', 'NHL')]},
}

# Sports that were once on the site. Old links that name them are sent to the NHL home page.
RETIRED_SPORTS = ('football', 'basketball', 'tennis', 'volleyball', 'rugby', 'table-tennis')


def selection(sport='nhl', competition=None):
    if sport not in SPORTS:
        raise ValueError('Choose a supported sport.')
    config = SPORTS[sport]
    competition = competition or config['competitions'][0][0]
    if competition not in dict(config['competitions']):
        raise ValueError('Choose a competition belonging to this sport.')
    return config, competition


def validate_day(value):
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        raise ValueError('Choose a valid date (YYYY-MM-DD).') from None
    if not date(2000, 1, 1) <= day <= date.today() + timedelta(days=365):
        raise ValueError('Choose a date from 2000 through the next 365 days.')
    return day.isoformat()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Sports providers must not redirect requests.')


def download(url, headers=None):
    """Fetch JSON from ESPN's public API (NHL injury reports) without following redirects."""
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname != 'site.api.espn.com'
            or parsed.port not in (None, 443) or parsed.username or parsed.password):
        raise ValueError('Unsupported sports provider URL.')
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'IceEdge/2.0', **(headers or {})})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(48 * 1024 * 1024 + 1)
            kind = response.headers.get_content_type()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError('The sports provider is unavailable or does not permit this request.') from exc
    if len(raw) > 48 * 1024 * 1024:
        raise RuntimeError('Sports response is too large; request a shorter date range.')
    if kind != 'application/json':
        raise RuntimeError('Sports provider returned an unexpected content type.')
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError('Sports provider returned invalid JSON.') from exc
    if not isinstance(payload, dict):
        raise RuntimeError('Sports provider returned an invalid response.')
    return payload


class SportsHub:
    """Placeholder hub. The NHL reads its own history and fixtures, so no other-sport feed is connected."""

    def history(self, sport, competition):
        raise ValueError('Only the NHL is supported.')

    def board(self, sport, competition, day):
        raise ValueError('Only the NHL is supported.')
