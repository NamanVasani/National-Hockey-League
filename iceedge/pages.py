"""Page routes and safe post-login return destinations."""

import re
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse

import auth
from sports import SPORTS


PAGE_ROUTES = {
    '/goal-prediction': ('goal-prediction', 'Goal prediction', 'Live goal & point predictions', 'Integer final-score predictions for actual fixtures, updated with the live game.'),
    '/goal-performance': ('goal-performance', 'Goal performance', 'Goal prediction performance', 'Exact-score results for pregame and genuinely observed live forecasts.'),
    '/': ('dashboard', 'Dashboard', 'Your edge on the ice.', 'Choose where the game takes you.'),
    '/live': ('live', 'Live Scores', 'Live scores & results', 'Scores, periods, goals and results—without prediction picks.'),
    '/predictions': ('predictions', 'Match Predictions', 'Match predictions', 'Today’s pregame picks and changing in-game estimates, in one place.'),
    '/my-team': ('my-team', 'Will My Team Win?', 'Will my team win?', 'Build your own matchup and explore your favourite team’s chances.'),
    '/schedule': ('schedule', 'Match Schedule', 'Match schedule', 'Browse past and upcoming NHL fixtures by date. No winner predictions here.'),
    '/performance': ('performance', 'Performance', 'Prediction performance', f'Performance since {auth.PERFORMANCE_START_DATE}, when the model changed.'),
    '/archive': ('archive', 'Season Archive', 'Complete season archive', 'Pick a season. Every played game, team, score and result.'),
    '/model': ('model', 'Model & data', 'Behind the prediction', 'The model, its historical check, and the data behind this sport.'),
    '/teams': ('teams', 'Team Records', 'Your team, in focus', 'Standings, recent form and previous game results.'),
}


def sport_return_destination(value):
    if not isinstance(value, str) or len(value) > 1000 or '\\' in value or any(ord(c) < 32 for c in value):
        return None
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    query = parse_qs(parsed.query)
    if parsed.scheme or parsed.netloc or parsed.fragment or parsed.path not in PAGE_ROUTES:
        return None
    if set(query) - {'sport', 'competition', 'day', 'team', 'season'} or any(len(v) != 1 for v in query.values()):
        return None
    sport = query.get('sport', [None])[0]
    if sport not in SPORTS or sport == 'nhl':
        return None
    if 'competition' in query and query['competition'][0] not in ('auto', *dict(SPORTS[sport]['competitions'])):
        return None
    if 'team' in query and not re.fullmatch(r'[A-Za-z0-9_-]{1,50}', query['team'][0]):
        return None
    if 'season' in query and not re.fullmatch(r'20\d{2}', query['season'][0]):
        return None
    if 'day' in query:
        try:
            date.fromisoformat(query['day'][0])
        except ValueError:
            return None
    return parsed.path + '?' + urlencode({key: value[0] for key, value in query.items()})
