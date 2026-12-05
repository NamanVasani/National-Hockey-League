"""Supported sports, competitions and input checks (no network, no models).

NHL is the main, fully validated product. Every other sport is a beta extension.
"""

from datetime import date, timedelta

# NHL is the headline product; the rest are labelled beta in the UI.
BETA_SPORTS = frozenset({'football', 'basketball', 'tennis', 'volleyball'})

TENNIS_SURFACES = {
    ('Australian Open', 'Melbourne, Australia'): ('hard', 'https://ausopen.com/visit/tournament-info/venue'),
    ('Roland Garros', 'Paris, France'): ('clay', 'https://stade.rolandgarros.com/en/stadium'),
    ('Wimbledon', 'London, Great Britain'): ('grass', 'https://www.wimbledon.com/en_GB/about/grass_courts'),
    ('US Open', 'New York, USA'): ('hard', 'https://www.usopen.org/pdf/2020-US-Open-Player-Handbook.pdf'),
}
SPORTS = {
    'nhl': {'name': 'NHL', 'noun': 'team', 'surface': 'ice', 'tagline': 'Your edge on the ice.',
            'story': 'The rink comes alive.', 'action': 'A player. A puck. One clean shot.',
            'competitions': [('nhl', 'NHL')]},
    'football': {'name': 'Football', 'noun': 'team', 'surface': 'pitch', 'tagline': 'Read the beautiful game.',
                 'story': 'The pitch comes alive.', 'action': 'One touch. One chance. The finish.', 'feed': 'soccer',
                 'competitions': [('eng.1', 'Premier League'), ('fifa.world', 'FIFA World Cup'),
                    ('fifa.cwc', 'FIFA Club World Cup'), ('uefa.champions', 'Champions League'),
                    ('esp.1', 'La Liga'), ('ger.1', 'Bundesliga'), ('ita.1', 'Serie A'),
                    ('fra.1', 'Ligue 1'), ('uefa.europa', 'Europa League'),
                    ('uefa.europa.conf', 'Conference League'), ('uefa.euro', 'UEFA EURO'), ('uefa.euroq', 'European Qualifiers'),
                    ('fifa.worldq.uefa', 'World Cup · Europe Qualifiers'),
                    ('fifa.worldq.conmebol', 'World Cup · South America Qualifiers'),
                    ('fifa.worldq.afc', 'World Cup · Asia Qualifiers'), ('uefa.nations', 'Nations League'),
                    ('conmebol.america', 'Copa América'), ('fifa.friendly', 'International Friendlies')]},
    'basketball': {'name': 'Basketball', 'noun': 'team', 'surface': 'hardwood', 'tagline': 'Own the next possession.',
                   'story': 'The court comes alive.', 'action': 'The drive. The rise. Nothing but net.', 'feed': 'basketball',
                   'competitions': [('nba', 'NBA'), ('wnba', 'WNBA')]},
    'tennis': {'name': 'Tennis', 'noun': 'player', 'surface': 'court', 'tagline': 'Every point changes the match.',
               'story': 'The rally comes alive.', 'action': 'The serve. The return. Down the line.', 'feed': 'tennis',
               'competitions': [('atp', 'ATP · Men’s Singles'), ('wta', 'WTA · Women’s Singles')]},
    'volleyball': {'name': 'Volleyball', 'noun': 'team', 'surface': 'court', 'tagline': 'Rise above the net.',
                   'story': 'The rally comes alive.', 'action': 'The receive. The set. The spike.', 'feed': 'volleyball',
                   'competitions': [('womens-college-volleyball', 'NCAA · Women'),
                                    ('mens-college-volleyball', 'NCAA · Men')]},
}


# Retired from the website at the user's request (2026-11-19). Their history, models and saved picks stay on
# disk; moving an entry back into SPORTS re-enables it.
RETIRED_SPORTS = {
    'table-tennis': {'name': 'Table Tennis', 'noun': 'player', 'surface': 'table', 'tagline': 'Small table. Big moments.',
                     'story': 'The table comes alive.', 'action': 'The serve. The spin. The winning return.',
                     'history_feed': 'wtt_archives',
                     'competitions': [('MS', 'Men’s Singles'), ('WS', 'Women’s Singles')]},
    'rugby': {'name': 'Rugby', 'noun': 'team', 'surface': 'field', 'tagline': 'Read the field. Find the edge.',
              'story': 'The field comes alive.', 'action': 'The break. The chase. Across the line.', 'feed': 'rugby',
              'competitions': [('180659', 'Six Nations'), ('164205', 'Rugby World Cup'),
                               ('244293', 'The Rugby Championship'), ('289234', 'International Tests')]},
}


# Additional provider leagues merged into one competition. ESPN lists World Rugby's 2026 Nations
# Championship (July/November internationals) separately from its International Tests league.
EXTRA_FEEDS = {('rugby', '289234'): ('17567',)}


def feeds(sport, competition):
    return (competition, *EXTRA_FEEDS.get((sport, competition), ()))


def selection(sport='nhl', competition=None):
    if sport not in SPORTS:
        raise ValueError('Choose a supported sport.')
    config = SPORTS[sport]
    competition = competition or config['competitions'][0][0]
    if competition not in dict(config['competitions']):
        raise ValueError('Choose a competition belonging to this sport.')
    return config, competition


def validate_day(value):
    day = date.fromisoformat(str(value))
    if not date(2000, 1, 1) <= day <= date.today() + timedelta(days=365):
        raise ValueError('Choose a date from 2000 through the next 365 days.')
    return day.isoformat()

