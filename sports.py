"""Sport-specific feeds, chronological model comparisons and a separate prediction ledger."""

import argparse
import joblib
import uuid
from sklearn.base import clone
from model_selection import fitting_data, predicted
from sports_validation import select_sport_models, promotion_decision, prediction_metrics, VALIDATION_VERSION
import table_tennis
from collections import defaultdict, deque
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import gzip
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import numpy as np
from update_data import atomic_json

ROOT = Path(__file__).resolve().parent / 'data' / 'sports'
FEATURE_VERSION = 'sport_context_v4'
# Versions whose history includes non-target games (their state uses every eligible match).
MODERN_VERSIONS = ('sport_context_v3', 'sport_context_v4')
# Competitions where v4 beat the production model on the held-out window (higher-or-equal accuracy AND
# lower log loss) in docs/sports_model_study_2026_12.json. Everyone else keeps offering v3 candidates.
# The normal validation-only promotion gate in train() still decides each retrain.
# Only competitions with a clear held-out gain (CI above zero) in docs/MODEL_STUDY_2026-12.md.
V4_COMPETITIONS = {('tennis', 'wta'), ('volleyball', 'womens-college-volleyball')}
DATA_VERSION = 'played_phase_v1'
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


BASELINE_MIN_PICKS = 30


def baseline_check(sport, records, summary):
    """Honest comparison of settled live picks with simple rules (2026-12-11 deep QA).

    'Always pick the home side' is used for team sports (tennis 'home' is just the first-listed player), and the
    frozen Elo favourite where it was captured before play. A league is flagged only after BASELINE_MIN_PICKS
    settled picks; the flag never changes a probability, it labels the forecast so people can weigh it.
    """
    scored = [(pick, result) for pick, result in records if result in ('home', 'away', 'draw')]
    n = len(scored)
    rules = []
    if sport not in ('tennis', 'table-tennis') and n:
        rules.append({'name': 'Always pick the home side', 'scored': n,
                      'accuracy': sum(result == 'home' for _, result in scored) / n,
                      'model_accuracy': summary['accuracy']})
    elo = [(pick, result) for pick, result in scored if isinstance(pick.get('baselines', {}).get('elo'), dict) and pick['baselines']['elo']]
    if elo:
        rules.append({'name': 'Pick the Elo favourite', 'scored': len(elo),
                      'accuracy': sum(max(p['baselines']['elo'], key=p['baselines']['elo'].get) == r for p, r in elo) / len(elo),
                      'model_accuracy': sum(p['winner'] == r for p, r in elo) / len(elo)})
    behind = [rule for rule in rules if rule['scored'] >= BASELINE_MIN_PICKS and rule['model_accuracy'] < rule['accuracy']]
    if n < BASELINE_MIN_PICKS:
        verdict, message = 'too_few', f'Only {n} settled picks: too few to compare this league with simple rules yet.'
    elif behind:
        worst = max(behind, key=lambda rule: rule['accuracy'] - rule['model_accuracy'])
        verdict = 'below_baseline'
        message = (f"Below a simple rule in this league: the model got {worst['model_accuracy']:.1%} of {worst['scored']} settled picks, "
                   f"while '{worst['name']}' got {worst['accuracy']:.1%}. Treat these forecasts as low-confidence.")
    else:
        verdict, message = 'ok', 'At or above the simple rules on settled picks so far.'
    return {'verdict': verdict, 'message': message, 'rules': rules, 'min_picks': BASELINE_MIN_PICKS}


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
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in
            {'site.api.espn.com', 'api.tabletennisapi.com', 'a.espncdn.com', table_tennis.HOST}
            or parsed.port not in (None, 443) or parsed.username or parsed.password):
        raise ValueError('Unsupported sports provider URL.')
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'IceEdge/2.0',
                      **({'Accept-Encoding': 'br, gzip'} if parsed.hostname == table_tennis.HOST else {}), **(headers or {})})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(48 * 1024 * 1024 + 1)
            kind = response.headers.get_content_type()
            encoding = response.headers.get('Content-Encoding', '').lower()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError('The sports provider is unavailable or does not permit this request.') from exc
    if len(raw) > 48 * 1024 * 1024:
        raise RuntimeError('Sports response is too large; request a shorter date range.')
    if parsed.hostname == 'a.espncdn.com':
        if kind not in ('image/png', 'image/jpeg', 'image/webp') or len(raw) > 1024 * 1024:
            raise RuntimeError('Unsupported team image.')
        return raw, kind
    if parsed.hostname == table_tennis.HOST:
        raw = table_tennis.decode(raw, encoding)
        if kind not in ('application/json', 'text/json', 'application/octet-stream'):
            raise RuntimeError('WTT returned an unexpected content type.')
        try:
            payload = json.loads(raw.decode('utf-8-sig'))
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError('WTT returned invalid JSON.') from exc
        if not isinstance(payload, (dict, list)):
            raise RuntimeError('WTT returned an invalid response.')
        return payload
    if kind != 'application/json':
        raise RuntimeError('Sports provider returned an unexpected content type.')
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError('Sports provider returned invalid JSON.') from exc
    if not isinstance(payload, dict):
        raise RuntimeError('Sports provider returned an invalid response.')
    return payload


def participant(item):
    source = item.get('team') or item.get('athlete') or {}
    identity = str(item.get('id', ''))
    name = source.get('displayName')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}', identity) or not isinstance(name, str) or not 1 <= len(name) <= 150:
        raise ValueError('Sports participant has an invalid identity.')
    logo = source.get('logo') or (source.get('headshot') or {}).get('href') or (source.get('flag') or {}).get('href')
    if logo and not (urlsplit(logo).scheme == 'https' and urlsplit(logo).hostname == 'a.espncdn.com'):
        logo = None
    return {'id': identity, 'name': name, 'abbreviation': source.get('abbreviation') or source.get('shortName') or name,
            'logo': logo}


def source_link(event, match):
    for item in [*match.get('links', []), *event.get('links', [])]:
        url = item.get('href', '')
        parsed = urlsplit(url)
        if parsed.scheme == 'https' and parsed.hostname in ('www.espn.com', 'www.espn.in', 'www.espn.co.uk') and not parsed.username and not parsed.password:
            return url
    return None


def placeholder(identity, name=None):
    """ESPN fills undecided draw slots with negative ids named TBD/TBA; they are not real players."""
    return str(identity).startswith('-') or str(name if name is not None else 'x').strip().upper() in ('TBD', 'TBA', '')


def placeholder_pick(prediction):
    return any(placeholder(prediction.get(side), prediction.get(side + '_name')) for side in ('home', 'away'))


def pick_matches_fixture(prediction, game, captured_day):
    return not placeholder_pick(prediction) and captured_day == game['game_date'] and all(
        prediction.get(side, game[side]) == game[side] for side in ('home', 'away'))


def result_policy(game, sport):
    game = dict(game)
    if sport == 'tennis' and game.get('surface', 'unknown') not in ('hard', 'clay', 'grass'):
        verified = TENNIS_SURFACES.get((game.get('game_type'), game.get('venue')))
        # shortcut: only verified 2025–26 major identities, extend after checking each tournament/year.
        if verified and '2025-01-01' <= game.get('game_date', '') <= '2026-12-31':
            game['surface'], game['surface_source'] = verified
    detail = str(game.get('status_detail', '')).lower()
    reason = None
    # World Rugby's 2019 cancellation records identify no-play administrative draws.
    if sport == 'rugby' and str(game.get('game_id')) in {'292921', '292922', '292924'}:
        reason = 'Cancelled 2019 World Cup fixture; no match was played.'
        game['state'] = 'CANCELLED'
    elif any(word in detail for word in ('cancel', 'walkover', 'walk over', 'w/o', 'abandon', 'withdraw')):
        reason = 'No played result: ' + game.get('status_detail', '')
        if 'cancel' in detail or 'abandon' in detail:
            game['state'] = 'CANCELLED'
    elif any(placeholder(game.get(side), game.get(side + '_name')) for side in ('home', 'away') if game.get(side) is not None):
        reason = 'Players not decided yet (TBD placeholder); no forecast is made or scored.'
    elif sport == 'basketball' and game.get('season_phase') == 'preseason':
        reason = 'Preseason is outside the regular-season/playoff prediction model.'
    if reason:
        game.update(model_eligible=False, exclusion_reason=reason)
    if sport in ('tennis', 'table-tennis', 'basketball', 'volleyball') and game.get('winner') == 'draw':
        game.update(winner=None, model_eligible=False)
    game['result_type'] = ('no_play' if reason and 'Preseason' not in reason else
                           'retired' if 'retir' in detail else 'played' if game.get('state') == 'OFF' else 'pending')
    if game.get('state') == 'OFF' and game.get('winner') is None:
        game.update(model_eligible=False, exclusion_reason=game.get('exclusion_reason', 'Completed result has no verified winner.'),
                    result_type='no_play' if game['result_type'] == 'no_play' else 'unverified')
    return game


GRAND_SLAMS = ('Australian Open', 'Roland Garros', 'Wimbledon', 'US Open')


def tennis_best_of(game, competition):
    """Match format for tennis when the provider gives no explicit bestOf.

    Rule: ATP Grand Slam main draws are best-of-five; other ATP and all WTA tour matches are
    best-of-three. Next Gen Finals (short sets) stay unknown. A completed match keeps the rule only
    when its result confirms it (winner took 2 sets for best-of-3, 3 for best-of-5); retirements,
    walkovers and contradictions stay unknown rather than guessed."""
    name = str(game.get('game_type') or '')
    if 'Next Gen' in name:
        return None
    rule = 5 if competition == 'atp' and any(slam in name for slam in GRAND_SLAMS) else 3
    if game.get('state') == 'OFF':
        if game.get('status_detail') != 'Final':
            return None
        if max(game.get('home_score', 0), game.get('away_score', 0)) != (rule + 1) // 2:
            return None
    return rule


def normalize(payload, sport, competition, feed=None):
    selection(sport, competition)
    feed = feed or competition
    if feed not in feeds(sport, competition):
        raise ValueError('Unsupported provider league for this competition.')
    leagues = payload.get('leagues')
    if not isinstance(leagues, list) or not any(isinstance(item, dict) and item.get('slug') == feed for item in leagues):
        raise ValueError('Sports provider returned a different competition.')
    events = payload.get('events')
    if not isinstance(events, list):
        raise ValueError('Sports provider omitted the match list.')
    games = {}
    for event in events:
        groups = event.get('groupings')
        if sport == 'tennis' and groups:
            group = 'mens-singles' if competition == 'atp' else 'womens-singles'
            matches = [match for entry in groups if entry.get('grouping', {}).get('slug') == group
                       for match in entry.get('competitions', [])]
        else:
            matches = event.get('competitions', [])
        for match in matches:
            competitors = match.get('competitors', [])
            if len(competitors) != 2 or any(item.get('type') not in ('team', 'athlete') for item in competitors):
                continue
            sides = {item.get('homeAway'): item for item in competitors}
            if set(sides) != {'home', 'away'}:
                continue
            if sum(item.get('winner') is True for item in competitors) > 1:
                raise ValueError('Sports provider declared multiple winners for one match.')
            status = match.get('status') or event.get('status', {})
            state_type = status.get('type', {})
            state_name = str(state_type.get('name', ''))
            state = 'OFF' if state_type.get('completed') else 'LIVE' if state_type.get('state') == 'in' else 'FUT'
            if any(word in state_name for word in ('CANCEL', 'POSTPON', 'SUSPEND', 'ABANDON', 'DELAY')):
                state = 'DELAYED'
            start = match.get('date') or event.get('date')
            moment = datetime.fromisoformat(str(start).replace('Z', '+00:00'))
            if moment.tzinfo is None:
                raise ValueError('Match start time must include its timezone.')
            game = {'game_id': str(match['id']), 'start_time_utc': moment.astimezone(timezone.utc).isoformat(),
                    'game_date': moment.astimezone(timezone.utc).date().isoformat(), 'state': state,
                    'season': int(event.get('season', {}).get('year', moment.year)),
                    'season_phase': str(event.get('season', {}).get('slug') or
                                        {1: 'preseason', 2: 'regular-season', 3: 'postseason'}.get(event.get('season', {}).get('type'), 'unknown')),
                    'game_type': event.get('name') if sport == 'tennis' else dict(SPORTS[sport]['competitions'])[competition],
                    'venue': (match.get('venue') or {}).get('fullName', ''),
                    'clock': status.get('displayClock', ''), 'period': status.get('period', 0),
                    'status_detail': state_type.get('shortDetail') or state_type.get('description', ''),
                    'neutral': bool(match.get('neutralSite')) or SPORTS[sport]['noun'] == 'player',
                    'model_eligible': True, 'winner': None, 'source_url': source_link(event, match),
                    'source_api_url': f'https://site.api.espn.com/apis/site/v2/sports/{SPORTS[sport]["feed"]}/{feed}/scoreboard?dates={moment.strftime("%Y%m%d")}',
                    'provider_league': feed,
                    'time_confirmed': match.get('timeValid') is not False}
            surface = str(match.get('surface') or event.get('surface') or '').lower()
            game['surface'] = surface if surface in ('hard', 'clay', 'grass') else 'unknown'
            if sport == 'tennis':
                # ESPN regulation.periods is 5 even for best-of-three; it is not a verified format.
                best_of = match.get('bestOf')
                game['best_of'] = best_of if type(best_of) is int and best_of in (3, 5) else None
            for side, item in sides.items():
                person = participant(item)
                game[side] = person['id']
                game[side + '_name'] = person['name']
                game[side + '_participant'] = person
                if sport == 'tennis':
                    value = sum(bool(entry.get('winner')) for entry in item.get('linescores', []))
                else:
                    value = item.get('score')
                if value is None and state == 'OFF':
                    raise ValueError('A completed match is missing its score.')
                score = float(value or 0)
                if not math.isfinite(score) or score < 0 or score > 500 or score != int(score):
                    raise ValueError('Invalid sports score.')
                game[side + '_score'] = int(score)
                if item.get('winner') is True:
                    game['winner'] = side
            if sport == 'tennis' and game.get('best_of') is None:
                game['best_of'] = tennis_best_of(game, competition)
                game['best_of_source'] = 'tournament_rule' if game['best_of'] else None
            if sport == 'football':
                # Reaching extra time or penalties proves the 90-minute result was a draw.
                after_draw = (game['period'] > 2 or any(item.get('shootoutScore') for item in competitors)
                              or 'PENALT' in state_name or game['status_detail'].upper() in ('AET', 'FT-PENS', 'FT-PEN'))
                if state == 'OFF' and after_draw:
                    game['winner'] = 'draw'
            if state == 'OFF' and game['winner'] is None and not (sport == 'tennis' and 'retir' in game['status_detail'].lower()):
                game['winner'] = ('draw' if game['home_score'] == game['away_score'] else
                                  'home' if game['home_score'] > game['away_score'] else 'away')
            if sport in ('tennis', 'table-tennis', 'basketball', 'volleyball') and game['winner'] == 'draw':
                game['winner'], game['model_eligible'] = None, False
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', game['game_id']) or game['home'] == game['away']:
                raise ValueError('Invalid match identity.')
            games[game['game_id']] = result_policy(game, sport)
    return sorted(games.values(), key=lambda game: (game['start_time_utc'], game['game_id']))


def decision_winner(values, sport):
    if sport == 'football' and abs(values.get('home', 0) - values.get('away', 0)) <= 0.08 + 1e-12 and values.get('draw', 0) >= 0.26:
        return 'draw'
    return max(values, key=values.get)


def feature_rows(games, sport, feature_version=FEATURE_VERSION):
    if feature_version not in ('legacy_v1', 'utc_day_form_v2') + MODERN_VERSIONS:
        raise ValueError('Unsupported sports feature version.')
    ratings, forms, margins, previous = {}, defaultdict(lambda: deque(maxlen=10)), defaultdict(lambda: deque(maxlen=10)), {}
    scored, conceded = defaultdict(lambda: deque(maxlen=10)), defaultdict(lambda: deque(maxlen=10))
    played, counts, surface_ratings = defaultdict(lambda: deque(maxlen=20)), defaultdict(int), {}
    modern = feature_version in MODERN_VERSIONS
    # v4 (Dec 2026 study): margin Elo, decayed margin form, last-20 win share, surface-blended Elo.
    v4 = feature_version == 'sport_context_v4'
    mov_elo, margin_ewm, last20, blend_surface = {}, defaultdict(float), defaultdict(lambda: deque(maxlen=20)), {}
    half_life = {'tennis': 180, 'basketball': 180, 'volleyball': 180, 'rugby': 730}.get(sport, 365)
    def rating(identity, day):
        value = ratings.get(identity, 1500)
        if modern and identity in previous:
            value = 1500 + (value - 1500) * .5 ** (max(0, (day - previous[identity]).total_seconds()) / (86400 * half_life))
        return value
    rows, labels, dates = [], [], []
    def features(game):
        home, away = game['home'], game['away']
        day = datetime.fromisoformat(game['start_time_utc'])
        mean = lambda values: sum(values) / len(values) if values else 0
        rest = lambda identity: min(14, max(0, (day - previous[identity]).total_seconds() / 86400)) if identity in previous else 7
        result = [(rating(home, day) - rating(away, day)) / 400,
                mean(forms[home]) - mean(forms[away]), mean(margins[home]) - mean(margins[away]),
                rest(home) - rest(away), float(not game['neutral'])]
        if modern:
            recent = lambda identity: sum(0 < (day - when).total_seconds() <= 7 * 86400 for when in played[identity])
            surface = game.get('surface', 'unknown')
            surface_diff = ((surface_ratings.get((home, surface), 1500) - surface_ratings.get((away, surface), 1500)) / 400
                            if surface != 'unknown' else 0.)
            result += [mean(scored[home]) - mean(scored[away]), mean(conceded[home]) - mean(conceded[away]),
                       recent(home) - recent(away), math.log1p(counts[home]) - math.log1p(counts[away]), surface_diff]
        if v4:
            share = lambda identity: mean(last20[identity]) if last20[identity] else .5
            margin_diff = (mov_elo.get(home, 1500) - mov_elo.get(away, 1500)) / 400
            surface = game.get('surface', 'unknown')
            blend = lambda identity: .5 * mov_elo.get(identity, 1500) + .5 * blend_surface.get((identity, surface), mov_elo.get(identity, 1500))
            result += [margin_diff, margin_ewm[home] - margin_ewm[away], share(home) - share(away),
                       (blend(home) - blend(away)) / 400 if surface != 'unknown' else margin_diff]
        return result
    from itertools import groupby
    ordered = sorted(games, key=lambda game: (game['start_time_utc'], game['game_id']))
    # Serving excludes today's results; historical evaluation must use the same cutoff.
    for _, group in groupby(ordered, key=lambda game: game['start_time_utc'][:10] if feature_version != 'legacy_v1' else game['start_time_utc']):
        batch = [game for game in group if game['state'] == 'OFF' and game.get('model_eligible', True)
                 and (modern or game.get('_model_target', True))]
        for game in batch:
            if game.get('_model_target', True):
                rows.append(features(game)); labels.append(game['winner']); dates.append(game['start_time_utc'])
        for game in batch:
            home, away = game['home'], game['away']
            actual = 1 if game['winner'] == 'home' else 0 if game['winner'] == 'away' else .5
            day = datetime.fromisoformat(game['start_time_utc'])
            rh, ra = rating(home, day), rating(away, day)
            expected = 1 / (1 + 10 ** (-(rh - ra + (0 if game['neutral'] else 35)) / 400))
            weight = .5 if modern and game.get('result_type') == 'retired' else 1.
            change = 20 * weight * (actual - expected)
            ratings[home], ratings[away] = rh + change, ra - change
            margin = game['home_score'] - game['away_score']
            forms[home].append(actual); forms[away].append(1 - actual)
            margins[home].append(margin); margins[away].append(-margin)
            for side, opponent in ((home, away), (away, home)):
                scored[side].append(game['home_score'] if side == home else game['away_score'])
                conceded[side].append(game['away_score'] if side == home else game['home_score'])
                played[side].append(day); counts[side] += 1
            surface = game.get('surface', 'unknown')
            if modern and surface != 'unknown':
                sh, sa = surface_ratings.get((home, surface), 1500), surface_ratings.get((away, surface), 1500)
                delta = 20 * weight * (actual - 1 / (1 + 10 ** (-(sh - sa) / 400)))
                surface_ratings[(home, surface)], surface_ratings[(away, surface)] = sh + delta, sa - delta
            if v4:
                mh, ma = mov_elo.get(home, 1500), mov_elo.get(away, 1500)
                expected_mov = 1 / (1 + 10 ** (-(mh - ma + (0 if game['neutral'] else 35)) / 400))
                k = 24 if sport == 'tennis' else 20 * (1 + math.log1p(abs(margin)) / 2)
                mov_elo[home], mov_elo[away] = mh + k * (actual - expected_mov), ma - k * (actual - expected_mov)
                if surface != 'unknown':
                    bh, ba = blend_surface.get((home, surface), mh), blend_surface.get((away, surface), ma)
                    delta = 24 * (actual - 1 / (1 + 10 ** (-(bh - ba) / 400)))
                    blend_surface[(home, surface)], blend_surface[(away, surface)] = bh + delta, ba - delta
                margin_ewm[home] = .85 * margin_ewm[home] + .15 * margin
                margin_ewm[away] = .85 * margin_ewm[away] - .15 * margin
                last20[home].append(actual); last20[away].append(1 - actual)
            previous[home] = previous[away] = day
    return rows, labels, dates, features


def train(games, sport, incumbent=None, incumbent_estimator=None, competition=None):
    # Current-day games are excluded until a subsequent day, including partially completed boards.
    games = [game for game in games if game['game_date'] < datetime.now(timezone.utc).date().isoformat()]
    version = FEATURE_VERSION if competition is None or (sport, competition) in V4_COMPETITIONS else 'sport_context_v3'
    X, y, dates, _ = feature_rows(games, sport, version)
    if len(X) < 120 or len(set(y)) < 2:
        raise RuntimeError('At least 120 completed historical matches with multiple outcomes are needed to train this competition.')
    X, y = np.asarray(X), np.asarray(y)
    if not np.isfinite(X).all():
        raise ValueError('Training features must be finite.')
    symmetric = SPORTS[sport]['noun'] == 'player'
    incumbent_x = np.asarray(feature_rows(games, sport, incumbent.get('feature_version', 'legacy_v1'))[0]) if incumbent else None
    if incumbent_x is not None and len(incumbent_x) != len(X):
        raise RuntimeError('Incumbent and candidate evaluation cohorts differ.')
    selected, comparison = select_sport_models(X, y, dates, symmetric=symmetric,
                                              incumbent=incumbent_estimator, incumbent_x=incumbent_x,
                                              outcomes=('away', 'draw', 'home') if sport in ('football', 'rugby') else ('away', 'home'))
    feature_names = ['Time-decayed Elo difference', 'Recent form difference', 'Scoring margin difference', 'Rest difference', 'Home advantage',
                     'Recent scoring difference', 'Recent conceded difference', 'Seven-day workload difference', 'Experience difference', 'Verified surface Elo difference',
                     'Margin Elo difference', 'Decayed margin form difference', 'Last-20 win share difference', 'Surface-blended Elo difference']
    feature_names = feature_names[:X.shape[1]]
    if (incumbent_estimator is not None and (
            comparison['incumbent_validation_log_loss'] < comparison['selected_validation_log_loss'] or
            comparison['incumbent_validation_accuracy'] > comparison['selected_validation_accuracy'])):
        comparison['feature_trial'] = {'accepted': False, 'selected_members': comparison['selected_members'],
                                       'validation_log_loss': comparison['selected_validation_log_loss'],
                                       'reason': 'Candidate reduced winner accuracy or increased probability error against the refitted incumbent.'}
        selected = clone(incumbent_estimator)
        X = incumbent_x
        version, feature_names = incumbent.get('feature_version', 'legacy_v1'), incumbent['features']
        comparison['selected_members'] = incumbent['comparison']['selected_members']
        comparison['selected_validation_log_loss'] = comparison['incumbent_validation_log_loss']
        comparison['selected_validation_accuracy'] = comparison['incumbent_validation_accuracy']
        comparison['selected_test'] = comparison['incumbent_test']
        comparison['class_test'] = comparison['incumbent_class_test']
        comparison['calibration'] = incumbent.get('comparison', {}).get('calibration', {'accepted': False, 'temperature': 1.})
    report = {**comparison['selected_test'], 'training_games': comparison['training_games'],
              'validation_games': comparison['validation_games'], 'test_games': comparison['test_games'],
              'validation_start': comparison['validation_start'], 'test_start': comparison['test_start'],
              'test_accuracy': comparison['selected_test']['accuracy'],
              'test_log_loss': comparison['selected_test']['log_loss'],
              'baseline_accuracy': comparison['baseline_test']['accuracy'], 'note': comparison['note']}
    full_x, full_y = fitting_data(X, y, symmetric)
    selected.fit(full_x, full_y)
    result = {'sport': sport, 'name': ' + '.join(comparison['selected_members']),
              'classes': list(selected.classes_), 'kind': 'selected_sklearn',
              'trained_games': len(X), 'trained_through': dates[-1], 'report': report,
              'target': '90-minute result' if sport == 'football' else 'match winner',
              'features': feature_names,
              'strength_through': max(game['start_time_utc'] for game in games if version in MODERN_VERSIONS or game.get('_model_target', True)),
              'data_version': DATA_VERSION,
              'validation_version': VALIDATION_VERSION,
              'feature_coverage': {'target_matches': len(X),
                  'verified_surface_matches': sum(game.get('surface', 'unknown') != 'unknown' for game in games if game.get('_model_target', True) and game.get('model_eligible', True)),
                  'known_phase_matches': sum(game.get('season_phase', 'unknown') != 'unknown' for game in games if game.get('_model_target', True) and game.get('model_eligible', True))},
              'class_prior': {key: float((sum(y == key) + 1) / (len(y) + len(selected.classes_))) for key in selected.classes_},
              'comparison': comparison, 'symmetric': symmetric, 'feature_version': version}
    return result, selected


def probabilities(bundle, values):
    x = (np.asarray(values) - bundle['mean']) / bundle['scale']
    logits = np.asarray(bundle['coefficients']) @ x + bundle['intercept']
    if len(bundle['classes']) == 2:
        p = 1 / (1 + np.exp(-np.clip(logits[0], -40, 40)))
        output = [1 - p, p]
    else:
        output = np.exp(logits - max(logits)); output /= output.sum()
    if not np.isfinite(output).all():
        raise RuntimeError('The sports model returned an invalid prediction.')
    return dict(zip(bundle['classes'], map(float, output)))


def _settled(game):
    """A completed, eligible result with a known winner (draws allowed)."""
    return game.get('model_eligible', True) and game.get('winner') in ('home', 'away', 'draw') and game.get('state', 'OFF') == 'OFF'


def _result_for(game, team):
    if game['winner'] == 'draw':
        return 'D'
    return 'W' if game[game['winner']] == team else 'L'


def _line(game, team):
    side = 'home' if game['home'] == team else 'away'
    other = 'away' if side == 'home' else 'home'
    return {'game_date': game['game_date'], 'opponent': game[other + '_name'], 'venue': side,
            'score': f"{game[side + '_score']}-{game[other + '_score']}", 'result': _result_for(game, team)}


def matchup_summary(history, home, away, before, limit=5):
    """Form guide + head-to-head using only results strictly before `before` (no leakage of the match itself)."""
    past = sorted((game for game in history if _settled(game) and game['game_date'] < before),
                  key=lambda game: game['game_date'], reverse=True)

    def form(team):
        lines = [_line(game, team) for game in past if team in (game['home'], game['away'])][:limit]
        return {'team': team, 'last': lines, 'wins': sum(line['result'] == 'W' for line in lines),
                'draws': sum(line['result'] == 'D' for line in lines), 'losses': sum(line['result'] == 'L' for line in lines)}

    meetings = [game for game in past if {game['home'], game['away']} == {home, away}]
    h2h = [_line(game, home) for game in meetings[:limit]]
    return {'before': before, 'home': form(home), 'away': form(away), 'head_to_head': h2h,
            'head_to_head_total': {'meetings': len(meetings),
                                   'home_wins': sum(_result_for(game, home) == 'W' for game in meetings),
                                   'away_wins': sum(_result_for(game, away) == 'W' for game in meetings),
                                   'draws': sum(game['winner'] == 'draw' for game in meetings)},
            'note': 'Collected results only, strictly before the match date.'}


def standings_table(history, sport, season):
    """Table computed from collected results (not an official league table)."""
    rows = {}
    for game in history:
        if game.get('season') != season or not _settled(game):
            continue
        for side, other in (('home', 'away'), ('away', 'home')):
            row = rows.setdefault(game[side], {'id': game[side], 'name': game[side + '_name'], 'played': 0, 'wins': 0,
                                               'draws': 0, 'losses': 0, 'scored': 0, 'conceded': 0, 'form': []})
            result = _result_for(game, game[side])
            row['played'] += 1
            row[{'W': 'wins', 'D': 'draws', 'L': 'losses'}[result]] += 1
            row['scored'] += game[side + '_score'] or 0
            row['conceded'] += game[other + '_score'] or 0
            row['form'].append((game['game_date'], result))
    table = []
    for row in rows.values():
        row['form'] = [result for _, result in sorted(row['form'])[-5:]]
        row['difference'] = row['scored'] - row['conceded']
        row['points'] = (row['wins'] * 3 + row['draws'] if sport == 'football' else row['wins'] * 4 + row['draws'] * 2) if sport in ('football', 'rugby') else None
        row['win_rate'] = row['wins'] / row['played'] if row['played'] else None
        table.append(row)
    key = (lambda row: (-row['points'], -row['difference'], -row['scored'], row['name'])) if sport in ('football', 'rugby') \
        else (lambda row: (-row['win_rate'], -row['wins'], -row['difference'], row['name']))
    table.sort(key=key)
    for rank, row in enumerate(table, 1):
        row['rank'] = rank
    return {'season': season, 'rows': table, 'points_rule': {'football': '3 win / 1 draw', 'rugby': '4 win / 2 draw (no bonus points)'}.get(sport, 'win rate'),
            'note': 'Computed from collected results; not an official league table (no bonus points, groups or tiebreakers).'}


SUMMARY_SPORTS = ('football', 'basketball', 'volleyball', 'rugby')


def _label(value):
    return str(value).strip()[:80] if isinstance(value, (str, int, float)) and str(value).strip() else None


def match_lineups(payload, limit_stats=10, sport=None):
    """[new] Lineups, injuries and team stats from ESPN's public match summary. Pure function (tested offline)."""
    if not isinstance(payload, dict) or ('code' in payload and 'header' not in payload and 'boxscore' not in payload):
        raise ValueError('Sports provider returned an invalid match summary.')
    teams = {}

    def team_entry(team):
        key = str((team or {}).get('id') or '')
        if key and key not in teams:
            teams[key] = {'id': key, 'name': _label(team.get('displayName')) or 'Team', 'side': None, 'formation': None,
                          'starters': [], 'bench': 0, 'injuries': None, 'stats': {}}
        return teams.get(key)

    for roster in payload.get('rosters') or []:
        entry = team_entry(roster.get('team'))
        if not entry:
            continue
        entry['side'] = roster.get('homeAway') if roster.get('homeAway') in ('home', 'away') else None
        entry['formation'] = _label(roster.get('formation'))
        for player in roster.get('roster') or []:
            athlete = player.get('athlete') or {}
            position = player.get('position') or athlete.get('position') or {}
            line = {'name': _label(athlete.get('displayName')) or 'Player', 'jersey': _label(player.get('jersey')),
                    'position': _label(position.get('abbreviation')) or (_label(position.get('name')) or '').title() or None}
            # ESPN rugby rosters never set `starter`; by the laws of the game shirts 1-15 start, 16+ are replacements.
            rugby_starter = sport == 'rugby' and str(player.get('jersey') or '').isdigit() and 1 <= int(player['jersey']) <= 15
            if player.get('starter') or rugby_starter:
                entry['starters'].append(line)
            else:
                entry['bench'] += 1
    for block in payload.get('injuries') or []:
        entry = team_entry(block.get('team'))
        if not entry:
            continue
        entry['injuries'] = [{'name': _label((item.get('athlete') or {}).get('displayName')) or 'Player',
                              'status': _label(item.get('status')) or 'Unknown',
                              'position': _label(((item.get('athlete') or {}).get('position') or {}).get('abbreviation'))}
                             for item in (block.get('injuries') or [])[:10]]
    for block in (payload.get('boxscore') or {}).get('teams') or []:
        entry = team_entry(block.get('team'))
        if not entry:
            continue
        if entry['side'] is None and block.get('homeAway') in ('home', 'away'):
            entry['side'] = block['homeAway']
        for stat in block.get('statistics') or []:
            label, value = _label(stat.get('label')), _label(stat.get('displayValue'))
            if label and value is not None:
                entry['stats'][label] = value
    competitors = (((payload.get('header') or {}).get('competitions') or [{}])[0].get('competitors') or [])
    for item in competitors:
        entry = teams.get(str((item.get('team') or {}).get('id') or item.get('id') or ''))
        if entry and entry['side'] is None and item.get('homeAway') in ('home', 'away'):
            entry['side'] = item['homeAway']
    ordered = sorted(teams.values(), key=lambda team: {'away': 0, 'home': 1}.get(team['side'], 2))[:2]
    shared = [label for label in (ordered[0]['stats'] if ordered else {}) if len(ordered) == 2 and label in ordered[1]['stats']]
    stats = [{'label': label, 'away': ordered[0]['stats'][label], 'home': ordered[1]['stats'][label]} for label in shared[:limit_stats]]
    for team in ordered:
        team.pop('stats')
    return {'teams': ordered, 'team_stats': stats,
            'has_lineups': any(team['starters'] for team in ordered),
            'has_injuries': any(team['injuries'] is not None for team in ordered),
            'source': 'ESPN public match summary',
            'note': 'Lineups appear once the source publishes them (usually about an hour before kick-off). Injury lists are only provided for some leagues.'}


class SportsHub:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self._cache, self._locks = {}, defaultdict(threading.Lock)
        self._fitted_cache = {}
        self._profile_cache = {}
        self._calendars, self._current_cache, self._current_attempts = {}, {}, {}
        self._current_running = set()
        self._discovery_slots = threading.Semaphore(2)
        self._training = set()
        self._training_errors = {}
        self._training_lock = threading.Lock()
        self._attempts = {}
        self._training_slots = threading.Semaphore(2)
        self._capture_status = {}

    def current(self, sport):
        config, first = selection(sport)
        if sport == 'nhl':
            raise ValueError('NHL keeps its existing default.')
        fallback = {'competition': first, 'competition_name': dict(config['competitions'])[first],
                    'state': 'unavailable', 'message': 'No connected competition feed is available.', 'checking': False}
        if not config.get('feed'):
            if config.get('history_feed'):
                fallback['message'] = 'Official WTT historical results are connected. Automatic live competition selection is unavailable.'
            return fallback
        now = time.monotonic()
        with self._training_lock:
            saved = self._current_cache.get(sport)
            if saved and now - saved[0] < 60:
                return {**saved[1], 'checking': False}
            if sport not in self._current_running and now - self._current_attempts.get(sport, -60) >= 60:
                self._current_running.add(sport)
                self._current_attempts[sport] = now
                def run():
                    try:
                        with self._discovery_slots:
                            result = self.discover_current(sport)
                        with self._training_lock:
                            self._current_cache[sport] = time.monotonic(), result
                    except (RuntimeError, ValueError, OSError, KeyError, TypeError):
                        with self._training_lock:
                            self._current_cache[sport] = time.monotonic(), {**(saved[1] if saved else fallback),
                                'state': 'unavailable', 'message': 'Current competition could not be verified. Showing the last selection.'}
                    finally:
                        with self._training_lock:
                            self._current_running.discard(sport)
                threading.Thread(target=run, name=f'current-{sport}', daemon=True).start()
            result = saved[1] if saved else {**fallback, 'message': 'Finding the current competition…'}
            return {**result, 'checking': sport in self._current_running}

    def discover_current(self, sport, now=None):
        config, first = selection(sport)
        if sport == 'nhl' or not config.get('feed'):
            raise ValueError('Automatic discovery requires a connected new sport.')
        now = now or datetime.now(timezone.utc)
        today = now.date().isoformat()
        names = dict(config['competitions'])
        order = {comp: i for i, (comp, _) in enumerate(config['competitions'])}
        def fetch(item):
            comp, day = item
            try:
                games, stale = self.board(sport, comp, day)
                return comp, [] if stale else games
            except (RuntimeError, ValueError):
                return comp, []
        with ThreadPoolExecutor(max_workers=4) as pool:
            boards = list(pool.map(fetch, [(comp, day) for day in ((now.date() - timedelta(days=1)).isoformat(), today) for comp in names]))
            live, future, completed = [], [], []
            def collect(items):
                for comp, games in items:
                    for game in games:
                        moment = datetime.fromisoformat(game['start_time_utc'])
                        entry = (moment, order[comp], comp, game)
                        if game['state'] == 'LIVE' and moment <= now: live.append(entry)
                        elif game['state'] == 'FUT' and moment > now: future.append(entry)
                        elif game['state'] == 'OFF': completed.append(entry)
            collect(boards)
            if not live and not future:
                # Calendar dates nominate fixtures; only an actual future match can select a competition.
                # shortcut: verify three advertised dates plus tomorrow; expand if calendars frequently list unconfirmed fixtures.
                candidates = []
                for comp in names:
                    days = self._calendars.get((sport, comp), [])
                    upcoming = sorted({day for day in days if today < day <= (now.date() + timedelta(days=365)).isoformat()})
                    candidates.extend((comp, day) for day in sorted(set(upcoming[:3] + [(now.date() + timedelta(days=1)).isoformat()])))
                collect(pool.map(fetch, sorted(set(candidates), key=lambda item: (item[1], order[item[0]]))))
        if live or future:
            chosen = min(live or future, key=lambda entry: entry[:3])
            moment, _, comp, game = chosen
            state = 'live' if live else 'upcoming'
            message = ('Playing now · ' if live else 'Next fixture · ') + names[comp]
            if not live:
                message += ' · ' + moment.strftime('%d %b %H:%M UTC')
            if sport == 'tennis' and game.get('game_type'):
                message += ' · ' + game['game_type']
            return {'competition': comp, 'competition_name': names[comp], 'state': state,
                    'message': message, 'start_time_utc': moment.isoformat(),
                    'checked_at': now.isoformat()}
        if completed:
            comp = max(completed, key=lambda entry: (entry[0], -entry[1]))[2]
        else:
            latest = [(games[-1]['game_date'], -order[comp], comp) for comp in names
                      if (games := self.history(sport, comp))]
            comp = max(latest)[2] if latest else first
        return {'competition': comp, 'competition_name': names[comp], 'state': 'recent',
                'message': 'No active or upcoming fixture verified. Showing recent results · ' + names[comp],
                'checked_at': now.isoformat()}

    def prepare(self, sport, competition, update_history=False):
        config, competition = selection(sport, competition)
        current = self.model(sport, competition)
        if os.getenv('ICEEDGE_AUTO_LEARN', '1') == '0' or not (config.get('feed') or config.get('history_feed')) or (
                not update_history and current and current.get('data_version') == DATA_VERSION and current.get('validation_version') == VALIDATION_VERSION
                and current.get('comparison', {}).get('validation_folds')):
            return
        key = sport, competition
        with self._training_lock:
            if key in self._training or time.monotonic() - self._attempts.get(key, -3600) < 3600:
                return
            self._training.add(key)
            self._attempts[key] = time.monotonic()
        def run():
            try:
                with self._training_slots:
                    history = self.history(sport, competition)
                    if current and history and not update_history:
                        self.fit(sport, competition)
                        return
                    today = datetime.now(timezone.utc).date()
                    year = today.year - (14 if sport == 'rugby' else 10 if competition in ('fifa.world', 'fifa.cwc', 'uefa.euro') else 2)
                    start = min(history[-1]['game_date'], (today - timedelta(days=2)).isoformat()) if history else f'{year}-01-01'
                    self.refresh(sport, competition, start, (today - timedelta(days=1)).isoformat())
                self._training_errors.pop(key, None)
            except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
                self._training_errors[key] = str(exc)[:200]
                self._attempts[key] = time.monotonic() - 3540
            finally:
                with self._training_lock:
                    self._training.discard(key)
        threading.Thread(target=run, name=f'prepare-{sport}-{competition}', daemon=True).start()

    def daily_cycle(self, stop):
        """Capture independently of training, including tomorrow's early fixtures."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            while not stop.is_set():
                started = time.monotonic()
                tasks = [pool.submit(self.capture_competition, sport, competition, stop)
                         for sport, config in SPORTS.items() if config.get('feed') or config.get('history_feed')
                         for competition, _ in config['competitions']]
                for task in tasks:
                    try:
                        task.result()
                    except Exception:
                        logging.getLogger(__name__).exception('Sports capture failed; retrying next cycle')
                stop.wait(max(0, 30 - (time.monotonic() - started)))

    def capture_competition(self, sport, competition, stop=None):
        if sport == 'table-tennis':
            self.prepare(sport, competition, update_history=True)
            return
        today = datetime.now(timezone.utc).date()
        days = [today.isoformat(), (today + timedelta(days=1)).isoformat()]
        with self.ledger() as connection:
            days += [row[0] for row in connection.execute('SELECT DISTINCT game_date FROM picks WHERE sport=? AND competition=? AND result IS NULL AND game_date<? ORDER BY game_date DESC', (sport, competition, today.isoformat()))]
            days += [row[0] for row in connection.execute('''SELECT DISTINCT f.game_date FROM fixtures f
                JOIN live_observations o ON f.sport=o.sport AND f.competition=o.competition AND f.game_id=o.game_id
                WHERE f.sport=? AND f.competition=? AND o.result IS NULL AND f.game_date<?''', (sport, competition, today.isoformat()))]
        days = list(dict.fromkeys(days))
        for day in days:
            if stop is not None and stop.is_set():
                return
            try:
                self.estimates(sport, competition, day)
                self._capture_status[(sport, competition, day)] = {'error': None, 'checked_at': datetime.now(timezone.utc).isoformat()}
            except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
                self._capture_status[(sport, competition, day)] = {'error': str(exc)[:220], 'checked_at': datetime.now(timezone.utc).isoformat()}
                logging.getLogger(__name__).warning('%s / %s / %s capture: %s', sport, competition, day, exc)
        self.prepare(sport, competition, update_history=True)

    def directory(self, sport, competition):
        selection(sport, competition)
        return self.root / sport / competition

    def history(self, sport, competition):
        path = self.directory(sport, competition) / 'history.json'
        games = json.loads(path.read_text()) if path.is_file() else []
        if sport == 'tennis':
            for game in games:
                if game.get('best_of') is None:
                    game['best_of'] = tennis_best_of(game, competition)
        return [result_policy(game, sport) for game in games]

    def model(self, sport, competition):
        directory = self.directory(sport, competition)
        manifest = directory / 'active.json'
        release = json.loads(manifest.read_text())['release'] if manifest.is_file() else None
        if release is not None and not re.fullmatch(r'[a-f0-9]{32}', release):
            raise RuntimeError('Invalid sports model release.')
        path = directory / 'releases' / release / 'model.json' if release else directory / 'model.json'
        if not path.is_file():
            return None
        bundle = json.loads(path.read_text())
        version = bundle.pop('version', None)
        if version != hashlib.sha256(json.dumps(bundle, sort_keys=True).encode()).hexdigest() or bundle.get('sport') != sport:
            raise RuntimeError('The sports model failed its integrity check.')
        bundle['version'] = version
        bundle['_release'] = release
        return bundle

    def board(self, sport, competition, day):
        config, competition = selection(sport, competition)
        day = validate_day(day)
        if sport == 'table-tennis':
            raise RuntimeError('Official WTT historical results are connected, but a live/upcoming match schedule has not been verified.')
        key = sport, competition, day
        with self._locks[(sport, competition)]:
            old = self._cache.get(key)
            if old and time.monotonic() - old[0] < 30:
                return old[1], False
            try:
                target = date.fromisoformat(day)
                collected = {}
                calendars = []
                for feed_day in (target - timedelta(days=1), target):
                    for code in feeds(sport, competition):
                        params = urlencode({'dates': feed_day.strftime('%Y%m%d'), 'limit': 1000})
                        try:
                            payload = download(f'https://site.api.espn.com/apis/site/v2/sports/{config["feed"]}/{code}/scoreboard?{params}')
                            normalized = normalize(payload, sport, competition, code)
                        except (RuntimeError, ValueError):
                            if code == competition:
                                raise
                            continue  # an optional extra league must not break the main competition
                        if feed_day == target:
                            league = next(item for item in payload['leagues'] if item.get('slug') == code)
                            calendar = league.get('calendar', [])
                            calendars.extend(item[:10] for item in calendar
                                if isinstance(item, str) and re.fullmatch(r'20\d{2}-\d{2}-\d{2}T.*', item)
                                and league.get('calendarIsWhitelist') is True)
                        collected.update({game['game_id']: game for game in normalized if game['game_date'] == day})
                self._calendars[(sport, competition)] = sorted(set(calendars))
                games = sorted(collected.values(), key=lambda game: game['start_time_utc'])
                self._cache[key] = time.monotonic(), games
                # Keep at most a bounded recent set of requested match days in memory.
                if len(self._cache) > 256:
                    self._cache.pop(min(self._cache, key=lambda item: self._cache[item][0]), None)
                return games, False
            except (RuntimeError, ValueError, KeyError, TypeError):
                if old and time.monotonic() - old[0] < 300:
                    return old[1], True
                raise RuntimeError('Match data is temporarily unavailable for this competition. Try another date or competition.') from None

    def refresh(self, sport, competition, start, end):
        config, competition = selection(sport, competition)
        if sport == 'table-tennis':
            games, coverage = table_tennis.collect(download, self.root / 'table-tennis' / 'provider', competition, start, end)
            directory = self.directory(sport, competition)
            previous_games = self.history(sport, competition)
            old = {game['game_id']: game for game in previous_games}
            old.update({game['game_id']: result_policy(game, sport) for game in games})
            games = sorted(old.values(), key=lambda game: (game['start_time_utc'], game['game_id']))
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if games != previous_games:
                atomic_json(games, directory / 'history.json')
            atomic_json(coverage, directory / 'coverage.json')
            current = self.model(sport, competition)
            if current and current.get('data_version') == DATA_VERSION and current.get('validation_version') == VALIDATION_VERSION and games == previous_games:
                return current['report']
            return self.fit(sport, competition, games)['report']
        start, end = date.fromisoformat(validate_day(start)), date.fromisoformat(validate_day(end))
        end = min(end, datetime.now(timezone.utc).date() - timedelta(days=1))
        existing_games = self.history(sport, competition)
        old = {game['game_id']: game for game in existing_games}
        coverage_path = self.directory(sport, competition) / 'coverage.json'
        prior_coverage = json.loads(coverage_path.read_text()) if coverage_path.is_file() else {}
        unavailable_periods = list(prior_coverage.get('unavailable_periods', []))
        verified_days = set(prior_coverage.get('verified_days', []))
        def fetch_range(first, last):
            dates = first.strftime('%Y%m%d') if sport == 'tennis' else str(first.year)
            params = urlencode({'dates': dates, 'limit': 1000})
            try:
                payload = download(f'https://site.api.espn.com/apis/site/v2/sports/{config["feed"]}/{competition}/scoreboard?{params}')
            except RuntimeError as exc:
                if isinstance(exc.__cause__, HTTPError) and exc.__cause__.code in (400, 404):
                    unavailable_periods.append([first.isoformat(), last.isoformat()])
                    return []
                raise
            events = payload.get('events', [])
            if sport == 'tennis' and len(events) >= 1000:
                if first == last:
                    raise RuntimeError('Provider truncated this day; history was not replaced.')
                middle = first + (last - first) // 2
                return fetch_range(first, middle) + fetch_range(middle + timedelta(days=1), last)
            games = normalize(payload, sport, competition)
            if sport == 'tennis':
                verified_days.add(first.isoformat())
                unavailable_periods[:] = [period for period in unavailable_periods
                                         if not (period[0] == period[1] == first.isoformat())]
            else:
                unavailable_periods[:] = [period for period in unavailable_periods
                                         if not (first.isoformat() <= period[0] <= period[1] <= last.isoformat())]
            if sport != 'tennis' and len(events) >= 1000:
                # A capped response can omit matches anywhere in the requested year.
                cursor = first
                while cursor <= last:
                    params = urlencode({'dates': cursor.strftime('%Y%m%d'), 'limit': 1000})
                    day_payload = download(f'https://site.api.espn.com/apis/site/v2/sports/{config["feed"]}/{competition}/scoreboard?{params}')
                    if len(day_payload.get('events', [])) >= 1000:
                        raise RuntimeError('The provider capped a single match day; keeping the previous model.')
                    games.extend(normalize(day_payload, sport, competition))
                    cursor += timedelta(days=1)
            for code in feeds(sport, competition)[1:]:
                params = urlencode({'dates': dates, 'limit': 1000})
                try:
                    extra = download(f'https://site.api.espn.com/apis/site/v2/sports/{config["feed"]}/{code}/scoreboard?{params}')
                except RuntimeError as exc:
                    if isinstance(exc.__cause__, HTTPError) and exc.__cause__.code in (400, 404):
                        continue  # the extra league did not exist in this period
                    raise
                if len(extra.get('events', [])) >= 1000:
                    raise RuntimeError('The provider capped an additional league; keeping the previous model.')
                games.extend(normalize(extra, sport, competition, code))
            return games
        first = start
        while first <= end:
            # ESPN's tennis date ranges omit active tournaments; daily snapshots overlap and need ID deduplication.
            last = first if sport == 'tennis' else min(end, date(first.year, 12, 31))
            for game in fetch_range(first, last):
                if game['state'] in ('OFF', 'CANCELLED') and game['game_date'] <= end.isoformat():
                    old[game['game_id']] = game
            first = last + timedelta(days=1)
        with self.ledger() as connection:
            observed = connection.execute('SELECT fixture FROM fixtures WHERE sport=? AND competition=? AND game_date<=?',
                                          (sport, competition, end.isoformat())).fetchall()
        for row in observed:
            game = result_policy(json.loads(row['fixture']), sport)
            if game['state'] == 'OFF':
                old.setdefault(game['game_id'], game)
        games = sorted(old.values(), key=lambda game: (game['start_time_utc'], game['game_id']))
        current = self.model(sport, competition)
        if (games == existing_games and current and current.get('data_version') == DATA_VERSION and current.get('validation_version') == VALIDATION_VERSION
                and current.get('comparison', {}).get('validation_folds')
                and current.get('context_signature') == self.context_signature(sport, competition)):
            return current['report']
        directory = self.directory(sport, competition)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_json(games, directory / 'history.json')
        atomic_json({'requested_start': start.isoformat(), 'requested_end': end.isoformat(),
                     'unavailable_periods': sorted(set(map(tuple, unavailable_periods))),
                     'verified_days': sorted(verified_days), 'data_version': DATA_VERSION,
                     'note': 'Requested periods without a provider response are not assumed to be complete.'}, directory / 'coverage.json')
        try:
            return self.fit(sport, competition, games)['report']
        except RuntimeError as exc:
            return {'completed_games': len(games), 'model_available': False, 'reason': str(exc)}

    def context_competitions(self, sport, competition):
        if sport == 'rugby':
            return [code for code, _ in SPORTS[sport]['competitions'] if code != competition]
        if sport == 'football':
            clubs = {'eng.1', 'fifa.cwc', 'uefa.champions', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'uefa.europa', 'uefa.europa.conf'}
            return [code for code, _ in SPORTS[sport]['competitions'] if code != competition and (code in clubs) == (competition in clubs)]
        return []

    def context_signature(self, sport, competition):
        files = [self.directory(sport, code) / 'history.json' for code in self.context_competitions(sport, competition)]
        return hashlib.sha256(b''.join(path.read_bytes() for path in files if path.is_file())).hexdigest()

    def training_history(self, sport, competition, games):
        combined = {game['game_id']: dict(game, _model_target=True) for game in games}
        signature = hashlib.sha256()
        for code in self.context_competitions(sport, competition):
            path = self.directory(sport, code) / 'history.json'
            if not path.is_file():
                continue
            raw = path.read_bytes()
            signature.update(raw)
            for raw_game in json.loads(raw):
                game = result_policy(raw_game, sport)
                combined.setdefault(game['game_id'], dict(game, _model_target=False))
        return sorted(combined.values(), key=lambda game: (game['start_time_utc'], game['game_id'])), signature.hexdigest()

    def fit(self, sport, competition, games=None):
        directory = self.directory(sport, competition)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (directory / 'training.lock').open('a') as lock:
            os.chmod(lock.name, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._fit(sport, competition, games)

    def _fit(self, sport, competition, games=None):
        directory = self.directory(sport, competition)
        games = self.history(sport, competition) if games is None else games
        if (directory / 'history.json').is_file():
            latest = {game['game_id']: game for game in games}
            latest.update({game['game_id']: game for game in self.history(sport, competition)})
            games = list(latest.values())
        games, context_signature = self.training_history(sport, competition, games)
        games = [game for game in games if game['game_date'] < datetime.now(timezone.utc).date().isoformat()]
        incumbent = self.model(sport, competition)
        incumbent_estimator = None
        if incumbent and incumbent.get('kind') == 'selected_sklearn':
            artifact = directory / 'releases' / incumbent['_release'] / 'model.joblib'
            if hashlib.sha256(artifact.read_bytes()).hexdigest() != incumbent['artifact_sha256']:
                raise RuntimeError('Incumbent model failed its integrity check; refusing promotion.')
            incumbent_estimator = joblib.load(artifact)
        bundle, fitted = train(games, sport, incumbent, incumbent_estimator, competition)
        probe = feature_rows(games, sport, bundle['feature_version'])[0][-16:]
        predicted(fitted, probe, bundle['symmetric'])
        bundle['promotion'] = promotion_decision(bundle, incumbent)
        bundle['context_signature'] = context_signature
        coverage = directory / 'coverage.json'
        if coverage.is_file():
            bundle['coverage'] = json.loads(coverage.read_text())
        release = uuid.uuid4().hex
        output = directory / 'releases' / release
        output.mkdir(parents=True, mode=0o700)
        artifact = output / 'model.joblib'
        joblib.dump(fitted, artifact)
        artifact.chmod(0o600)
        bundle['artifact_sha256'] = hashlib.sha256(artifact.read_bytes()).hexdigest()
        encoded = gzip.compress(json.dumps(games, sort_keys=True, separators=(',', ':')).encode(), mtime=0)
        (output / 'input-history.json.gz').write_bytes(encoded)
        (output / 'input-history.json.gz').chmod(0o600)
        bundle['input_history_sha256'] = hashlib.sha256(encoded).hexdigest()
        bundle['version'] = hashlib.sha256(json.dumps(bundle, sort_keys=True).encode()).hexdigest()
        atomic_json({'model_version': bundle['version'], 'sha256': bundle['input_history_sha256']}, output / 'input-history.json')
        atomic_json(bundle, output / 'model.json')
        atomic_json({'candidate': release, 'previous_release': incumbent.get('_release') if incumbent else None,
                     **bundle['promotion'], 'checked_at': datetime.now(timezone.utc).isoformat()}, directory / 'promotion.json')
        if bundle['promotion']['accepted']:
            atomic_json({'release': release, 'previous_release': incumbent.get('_release') if incumbent else None}, directory / 'active.json')
        return bundle

    def input_history(self, sport, competition, bundle):
        if bundle.get('_release'):
            directory = self.directory(sport, competition) / 'releases' / bundle['_release']
            path = directory / 'input-history.json.gz'
            if path.is_file():
                encoded = path.read_bytes()
                metadata = json.loads((directory / 'input-history.json').read_text())
                expected = bundle.get('input_history_sha256') or metadata['sha256']
                if (hashlib.sha256(encoded).hexdigest() != expected or
                        metadata.get('model_version') not in (None, bundle['version'])):
                    raise RuntimeError('The model input history failed its integrity check.')
                return json.loads(gzip.decompress(encoded))
            if bundle.get('input_history_sha256'):
                raise RuntimeError('The model input history is missing.')
        return self.history(sport, competition)

    def predict(self, sport, competition, home, away, day, neutral=False, *, fixture=None):
        day = validate_day(day)
        if day < datetime.now(timezone.utc).date().isoformat():
            raise ValueError('New forecasts are available only for today and future dates.')
        if home == away:
            raise ValueError('Choose two different participants.')
        bundle = self.model(sport, competition)
        if bundle is None:
            raise RuntimeError('Predictions are unavailable until this competition has enough verified historical data and a trained model.')
        key = sport, competition, bundle['version']
        with self._locks[(sport, competition)]:
            profile = self._profile_cache.get(key)
            if profile is None:
                history = self.input_history(sport, competition, bundle)
                prior = [game for game in history if game['game_date'] < day
                         and game['start_time_utc'] <= bundle.get('strength_through', bundle['trained_through'])
                         and (bundle.get('feature_version') in MODERN_VERSIONS or game.get('_model_target', True))]
                known = {game[side]: game[side + '_participant'] for game in prior if game.get('model_eligible', True) for side in ('home', 'away')}
                counts = defaultdict(int)
                for game in prior:
                    if game.get('model_eligible', True):
                        for side in ('home', 'away'): counts[game[side]] += 1
                _, _, _, features = feature_rows(prior, sport, bundle.get('feature_version', 'legacy_v1'))
                classes = ('away', 'draw', 'home') if sport in ('football', 'rugby') else ('away', 'home')
                outcomes = [game['winner'] for game in prior if game.get('model_eligible', True) and game.get('_model_target', True)]
                prior_probabilities = {side: (outcomes.count(side) + 1) / (len(outcomes) + len(classes)) for side in classes}
                if SPORTS[sport]['noun'] == 'player':
                    prior_probabilities = {'away': .5, 'home': .5}
                profile = known, counts, features, prior_probabilities
                self._profile_cache[key] = profile
                if len(self._profile_cache) > 32:
                    self._profile_cache.pop(next(iter(self._profile_cache)))
        known, counts, features, prior_probabilities = profile
        known = dict(known)
        if fixture is not None:
            if fixture['home'] != home or fixture['away'] != away or fixture['game_date'] != day:
                raise ValueError('Forecast participants must match the verified fixture.')
            if not fixture.get('model_eligible', True):
                raise RuntimeError(fixture.get('exclusion_reason', 'This fixture is outside the model evaluation policy.'))
            known.update({fixture[side]: fixture[side + '_participant'] for side in ('home', 'away')})
        if home not in known or away not in known:
            raise ValueError('Both participants need historical records in this competition.')
        matchup = {'home': home, 'away': away, 'start_time_utc': fixture['start_time_utc'] if fixture else day + 'T12:00:00+00:00',
                   'neutral': neutral or SPORTS[sport]['noun'] == 'player', 'surface': fixture.get('surface', 'unknown') if fixture else 'unknown'}
        input_values = features(matchup)
        if bundle.get('kind') == 'selected_sklearn':
            release = bundle['_release']
            if not re.fullmatch(r'[a-f0-9]{32}', release):
                raise RuntimeError('Invalid sports model release.')
            key = sport, competition, bundle['version']
            with self._locks[(sport, competition)]:
                fitted = self._fitted_cache.get(key)
                if fitted is None:
                    artifact = self.directory(sport, competition) / 'releases' / release / 'model.joblib'
                    if hashlib.sha256(artifact.read_bytes()).hexdigest() != bundle['artifact_sha256']:
                        raise RuntimeError('The sports model failed its integrity check.')
                    fitted = joblib.load(artifact)  # Locally trained, private and checksum-verified only.
                    self._fitted_cache[key] = fitted
                    if len(self._fitted_cache) > 8:
                        self._fitted_cache.pop(next(iter(self._fitted_cache)))
            row = np.asarray([input_values])
            values = dict(zip(fitted.classes_, map(float, predicted(fitted, row, bundle['symmetric'])[0])))
        else:
            values = probabilities(bundle, input_values)
        winner = decision_winner(values, sport)
        draw_prior = prior_probabilities.get('draw', 0)
        elo_home = 1 / (1 + 10 ** (-max(-20, min(20, input_values[0] + .0875 * input_values[4]))))
        elo_probabilities = {'home': (1 - draw_prior) * elo_home, 'away': (1 - draw_prior) * (1 - elo_home)}
        if draw_prior:
            elo_probabilities['draw'] = draw_prior
        return {'home': home, 'away': away, 'home_name': known[home]['name'], 'away_name': known[away]['name'],
                'home_probability': values.get('home', 0), 'away_probability': values.get('away', 0),
                'draw_probability': values.get('draw', 0), 'winner': winner,
                'winner_name': 'Draw' if winner == 'draw' else known[matchup[winner]]['name'],
                'model_version': bundle['version'], 'target': bundle['target'],
                'model_name': bundle['name'], 'trained_through': bundle['trained_through'],
                'input_features': dict(zip(bundle['features'], input_values)), 'feature_version': bundle.get('feature_version', 'legacy_v1'),
                'season_phase': fixture.get('season_phase', 'unknown') if fixture else 'manual',
                'surface': matchup['surface'], 'strength_through': bundle.get('strength_through', bundle['trained_through']),
                'baselines': {'prior': prior_probabilities, 'elo': elo_probabilities},
                'participant_history': {'home': counts[home], 'away': counts[away]},
                'limited_history': min(counts[home], counts[away]) < 3}

    @contextmanager
    def ledger(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.root / 'predictions.sqlite3', timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute('''CREATE TABLE IF NOT EXISTS picks (
            sport TEXT, competition TEXT, game_id TEXT, game_date TEXT,
            prediction TEXT, result TEXT, captured_at TEXT,
            PRIMARY KEY (sport, competition, game_id))''')
        connection.execute('''CREATE TABLE IF NOT EXISTS fixtures (
            sport TEXT, competition TEXT, game_id TEXT, game_date TEXT,
            fixture TEXT NOT NULL, capture_error TEXT, checked_at TEXT NOT NULL,
            PRIMARY KEY (sport, competition, game_id))''')
        connection.execute('''CREATE TABLE IF NOT EXISTS live_observations (
            sport TEXT, competition TEXT, game_id TEXT, bucket TEXT, observed_at TEXT,
            snapshot TEXT NOT NULL, result TEXT,
            PRIMARY KEY (sport, competition, game_id, bucket))''')
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def estimates(self, sport, competition, day):
        games, stale = self.board(sport, competition, day)
        games = [result_policy(game, sport) for game in games]
        now = datetime.now(timezone.utc)
        for game in games:
            error = None
            args = sport, competition, game['game_id']
            with self.ledger() as connection:
                row = connection.execute('SELECT prediction, result, game_date FROM picks WHERE sport=? AND competition=? AND game_id=?', args).fetchone()
            if (row and placeholder_pick(json.loads(row['prediction'])) and game.get('model_eligible', True)
                    and game['state'] == 'FUT' and datetime.fromisoformat(game['start_time_utc']) > now):
                # A pick frozen while a draw slot was TBD says nothing about the real match; replace it before play.
                with self.ledger() as connection:
                    connection.execute('DELETE FROM picks WHERE sport=? AND competition=? AND game_id=?', args)
                row = None
            if not row:
                if not game.get('model_eligible', True):
                    error = game.get('exclusion_reason', 'This match is excluded from model evaluation.')
                elif stale:
                    error = 'Schedule feed is delayed; waiting for a fresh fixture before freezing a pick.'
                elif game['state'] != 'FUT' or datetime.fromisoformat(game['start_time_utc']) <= now:
                    error = 'No pregame prediction was captured before the match started.' if game['state'] in ('LIVE', 'OFF') else 'Waiting for a confirmed future start time.'
                elif not game.get('time_confirmed', True):
                    error = 'The source has not confirmed this match start time yet.'
                else:
                    try:
                        prediction = self.predict(sport, competition, game['home'], game['away'], day, game['neutral'], fixture=game)
                        with self.ledger() as connection:
                            connection.execute('BEGIN IMMEDIATE')
                            captured_at = datetime.now(timezone.utc)
                            if datetime.fromisoformat(game['start_time_utc']) <= captured_at:
                                error = 'The match started before forecast generation finished; excluded from pregame scoring.'
                            else:
                                connection.execute('INSERT OR IGNORE INTO picks VALUES (?,?,?,?,?,?,?)',
                                    (*args, game['game_date'], json.dumps(prediction), None, captured_at.isoformat()))
                    except (ValueError, RuntimeError, OSError) as exc:
                        error = str(exc)[:220]
            with self.ledger() as connection:
                row = connection.execute('SELECT prediction, result, game_date FROM picks WHERE sport=? AND competition=? AND game_id=?', args).fetchone()
                if row:
                    error = None
                    game['pregame'] = json.loads(row['prediction'])
                    matches = pick_matches_fixture(game['pregame'], game, row['game_date'])
                    result = row['result']
                    if not stale and result != 'excluded' and (game['state'] in ('OFF', 'CANCELLED') or not matches):
                        settled = game['winner'] if game.get('model_eligible', True) and matches else 'excluded'
                        if settled != result:
                            connection.execute('UPDATE picks SET result=? WHERE sport=? AND competition=? AND game_id=?', (settled, *args))
                        result = settled
                    game['pregame_result'] = ('not_scored' if result == 'excluded' or not game.get('model_eligible', True) or not matches else 'pending' if result is None else
                                              'true' if result == game['pregame']['winner'] else 'false')
                else:
                    game['pregame_result'] = 'not_scored'
                game['prediction_error'] = error
                if not stale and game['state'] == 'LIVE' and datetime.fromisoformat(game['start_time_utc']) <= now:
                    snapshot = {key: game.get(key) for key in ('game_id', 'game_date', 'start_time_utc', 'home', 'away',
                        'home_score', 'away_score', 'period', 'clock', 'neutral', 'season_phase', 'status_detail', 'source_api_url')}
                    snapshot['pregame'] = game.get('pregame')
                    connection.execute('INSERT OR IGNORE INTO live_observations VALUES (?,?,?,?,?,?,?)',
                        (*args, now.strftime('%Y-%m-%dT%H:%M'), now.isoformat(), json.dumps(snapshot), None))
                if not stale and game['state'] in ('OFF', 'CANCELLED'):
                    final = game['winner'] if game.get('model_eligible', True) else 'excluded'
                    connection.execute('UPDATE live_observations SET result=? WHERE sport=? AND competition=? AND game_id=?', (final, *args))
                connection.execute('''INSERT INTO fixtures VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(sport,competition,game_id) DO UPDATE SET game_date=excluded.game_date,
                    fixture=excluded.fixture, capture_error=excluded.capture_error, checked_at=excluded.checked_at''',
                    (*args, game['game_date'], json.dumps(game), error, datetime.now(timezone.utc).isoformat()))
        return games, stale

    def recorded_predictions(self, sport, competition, games):
        with self.ledger() as connection:
            rows = connection.execute('SELECT game_id, game_date, prediction, result FROM picks WHERE sport=? AND competition=?', (sport, competition)).fetchall()
        picks = {row['game_id']: row for row in rows}
        records = []
        for game in games:
            row = picks.get(game['game_id'])
            prediction = json.loads(row['prediction']) if row else None
            result = ('not_scored' if not row or row['result'] == 'excluded' or not game.get('model_eligible', True) or not pick_matches_fixture(prediction, game, row['game_date']) else
                      'pending' if row['result'] is None else 'true' if row['result'] == prediction['winner'] else 'false')
            records.append({**game, 'pregame': prediction, 'pregame_result': result})
        return records

    def scores(self, sport, competition):
        with self.ledger() as connection:
            rows = connection.execute('''SELECT p.game_date, p.prediction, p.result, f.fixture FROM picks p
                LEFT JOIN fixtures f ON p.sport=f.sport AND p.competition=f.competition AND p.game_id=f.game_id
                WHERE p.sport=? AND p.competition=? ORDER BY p.game_date DESC''', (sport, competition)).fetchall()
        days, versions, phases, records = {}, defaultdict(list), defaultdict(list), []
        excluded = placeholders = 0
        for row in rows:
            game = result_policy(json.loads(row['fixture']), sport) if row['fixture'] else None
            pick = json.loads(row['prediction'])
            if placeholder_pick(pick):
                placeholders += 1
            if row['result'] == 'excluded' or placeholder_pick(pick) or game and (not game.get('model_eligible', True) or not pick_matches_fixture(pick, game, row['game_date'])):
                excluded += 1
                continue
            day = days.setdefault(row['game_date'], {'date': row['game_date'], 'success_points': 0, 'failure_points': 0, 'pending': 0})
            key = 'pending' if row['result'] is None else 'success_points' if pick['winner'] == row['result'] else 'failure_points'
            day[key] += 1
            record = pick, row['result']
            records.append(record)
            versions[pick.get('model_version', 'unrecorded')].append(record)
            phases[pick.get('season_phase', (game or {}).get('season_phase', 'unrecorded'))].append(record)
        for day in days.values():
            count = day['success_points'] + day['failure_points']
            day['accuracy'] = day['success_points'] / count if count else None
        # Confident picks: frozen pregame probability of the picked outcome >= 60% (same threshold as NHL).
        confident = [(pick, result) for pick, result in records if result is not None
                     and (pick.get(pick['winner'] + '_probability') or 0) >= 0.6]
        confident_correct = sum(pick['winner'] == result for pick, result in confident)
        summary = prediction_metrics(records)
        return {'days': list(days.values()), 'summary': summary, 'excluded': excluded,
                'baseline_check': baseline_check(sport, records, summary),
                'excluded_placeholder': placeholders,
                'confident': {'threshold': 0.6, 'scored': len(confident), 'correct': confident_correct,
                              'accuracy': confident_correct / len(confident) if confident else None},
                'versions': [{'model_version': key, **prediction_metrics(values)} for key, values in versions.items()],
                'phases': [{'phase': key, **prediction_metrics(values)} for key, values in phases.items()],
                'note': 'All eligible frozen pregame picks are included. Baseline comparisons use only records with baselines captured before play; older records are not reconstructed.'}

    def coverage(self, sport, competition, day):
        with self.ledger() as connection:
            rows = connection.execute('''SELECT f.fixture, f.capture_error, p.game_id AS predicted, p.game_date AS pick_date, p.result, p.prediction
                FROM fixtures f LEFT JOIN picks p ON f.sport=p.sport AND f.competition=p.competition AND f.game_id=p.game_id
                WHERE f.sport=? AND f.competition=? AND f.game_date=?''', (sport, competition, day)).fetchall()
        missing, excluded = [], []
        eligible = 0
        for row in rows:
            game = result_policy(json.loads(row['fixture']), sport)
            if not game.get('model_eligible', True):
                excluded.append({'game_id': game['game_id'], 'reason': game.get('exclusion_reason', 'Excluded result.')})
                continue
            eligible += 1
            if row['predicted'] is None or row['result'] == 'excluded' or not pick_matches_fixture(json.loads(row['prediction']), game, row['pick_date']):
                missing.append({key: game.get(key) for key in ('game_id', 'home_name', 'away_name', 'start_time_utc', 'state', 'source_url')}
                               | {'reason': ('The original pick is excluded after a fixture change or result review.'
                                             if row['predicted'] is not None else row['capture_error'])})
        return {'date': day, 'observed': len(rows), 'scheduled': eligible, 'predicted': eligible - len(missing),
                'missing': missing, 'excluded': excluded, **self._capture_status.get((sport, competition, day), {})}

    def status(self, sport, competition):
        config, competition = selection(sport, competition)
        history, model = self.history(sport, competition), self.model(sport, competition)
        people = {game[side]: game[side + '_participant'] for game in history if game.get('model_eligible', True) for side in ('home', 'away')}
        years = sorted({game['season'] for game in history}, reverse=True)
        promotion_path = self.directory(sport, competition) / 'promotion.json'
        promotion = json.loads(promotion_path.read_text()) if promotion_path.is_file() else None
        with self.ledger() as connection:
            live = connection.execute('''SELECT COUNT(*), COUNT(DISTINCT game_id),
                COUNT(DISTINCT CASE WHEN result IS NOT NULL AND result!='excluded' THEN game_id END)
                FROM live_observations WHERE sport=? AND competition=?''', (sport, competition)).fetchone()
        return {'sport': sport, 'name': config['name'], 'competition': competition,
                'competition_name': dict(config['competitions'])[competition],
                'participants': sorted(people.values(), key=lambda item: item['name']),
                'seasons': years, 'completed_games': len(history), 'model': model,
                'source': 'ESPN public scoreboard' if config.get('feed') else 'Official WTT archived results · live schedule unavailable',
                'history_connected': bool(config.get('feed') or config.get('history_feed')),
                'connected': bool(config.get('feed')), 'prediction_mode': 'pregame', 'in_game_model_available': False,
                'data_policy': DATA_VERSION, 'excluded_history': len(history) - sum(game.get('model_eligible', True) for game in history),
                'promotion': promotion,
                'live_collection': {'snapshots': live[0], 'games': live[1], 'completed_games': live[2],
                                    'model_active': False, 'note': 'Genuinely observed game states only; future evaluation is required before activating an in-game model.'},
                'capture_status': [{'date': key[2], **value} for key, value in list(self._capture_status.items()) if key[:2] == (sport, competition)],
                'data_cutoff': history[-1]['game_date'] if history else None,
                'training': (sport, competition) in self._training,
                'training_error': self._training_errors.get((sport, competition))}

    def summary(self, sport, competition, event):
        """[new] Lineups / injuries / team stats for one match, cached briefly in memory."""
        if sport not in SUMMARY_SPORTS:
            raise ValueError('Lineups are not available for this sport.')
        if not re.fullmatch(r'\d{1,12}', str(event)):
            raise ValueError('Choose a valid match id.')
        cache = self.__dict__.setdefault('_summary_cache', {})
        key = (sport, competition, event)
        hit = cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        error = None
        for code in feeds(sport, competition):
            try:
                result = match_lineups(download(f'https://site.api.espn.com/apis/site/v2/sports/{SPORTS[sport]["feed"]}/{code}/summary?event={event}'), sport=sport)
                break
            except (RuntimeError, ValueError) as exc:
                error = exc
        else:
            raise RuntimeError('Lineups are unavailable from the public source right now.') from error
        if len(cache) > 300:
            cache.clear()
        cache[key] = (time.monotonic() + 120, result)
        return result

    def request(self, sport, competition, action, query):
        selection(sport, competition)
        allowed = {'status': set(), 'model': set(), 'predictions': set(), 'coverage': {'date'},
                   'schedule': {'date'}, 'live': {'date'}, 'estimates': {'date'},
                   'archive': {'season'}, 'history': {'team'}, 'badge': {'id'},
                   'matchup': {'home', 'away', 'before'}, 'standings': {'season'}, 'summary': {'event'}}
        if action not in allowed or set(query) != allowed[action] or any(len(values) != 1 for values in query.values()):
            raise ValueError('Invalid sports request parameters.')
        if action in ('status', 'model'):
            return self.status(sport, competition)
        if action == 'predictions':
            return self.scores(sport, competition)
        if action == 'coverage':
            return self.coverage(sport, competition, validate_day(query['date'][0]))
        if action in ('schedule', 'live', 'estimates'):
            day = validate_day(query['date'][0])
            games, stale = (self.estimates(sport, competition, day) if action == 'estimates'
                            else self.board(sport, competition, day))
            return {'games': games, 'feed_stale': stale, 'polled_at': datetime.now(timezone.utc).isoformat(),
                    'refresh_seconds': 30,
                    **({'coverage': self.coverage(sport, competition, day)} if action == 'estimates' else {})}
        if action == 'summary':
            return self.summary(sport, competition, query['event'][0])
        history = self.history(sport, competition)
        if action == 'matchup':
            home, away = query['home'][0], query['away'][0]
            if not all(re.fullmatch(r'[A-Za-z0-9_-]{1,50}', value) for value in (home, away)) or home == away:
                raise ValueError('Choose two different valid participants.')
            return matchup_summary(history, home, away, validate_day(query['before'][0]))
        if action == 'standings':
            season = query['season'][0]
            if not re.fullmatch(r'20\d{2}', season):
                raise ValueError('Choose a four-digit season year.')
            return standings_table(history, sport, int(season))
        if action == 'archive':
            season = query['season'][0]
            if not re.fullmatch(r'20\d{2}', season):
                raise ValueError('Choose a four-digit archive year.')
            return {'games': self.recorded_predictions(sport, competition, [game for game in history if game['season'] == int(season)]), 'season': int(season)}
        if action == 'history':
            team = query['team'][0]
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}', team):
                raise ValueError('Choose a valid participant.')
            return {'games': self.recorded_predictions(sport, competition, [game for game in history if team in (game['home'], game['away'])]), 'team': team}
        identity = query['id'][0]
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}', identity):
            raise ValueError('Invalid participant image.')
        key = 'badge', sport, competition, identity
        with self._locks[(sport, competition)]:
            old = self._cache.get(key)
            if old and time.monotonic() - old[0] < 86400:
                return old[1]
            people = {game[side]: game[side + '_participant'] for game in history if game.get('model_eligible', True) for side in ('home', 'away')}
            for cache_key, entry in list(self._cache.items()):
                if cache_key[:2] == (sport, competition):
                    people.update({game[side]: game[side + '_participant'] for game in entry[1] for side in ('home', 'away')})
            logo = people.get(identity, {}).get('logo')
            if not logo:
                raise ValueError('No verified participant image is available.')
            image = download(logo)
            self._cache[key] = time.monotonic(), image
            if len(self._cache) > 256:
                self._cache.pop(min(self._cache, key=lambda item: self._cache[item][0]), None)
            return image


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['refresh'])
    parser.add_argument('--sport', required=True, choices=[key for key in SPORTS if key != 'nhl'])
    parser.add_argument('--competition')
    parser.add_argument('--start', default=f'{date.today().year - 2}-01-01')
    parser.add_argument('--end', default=(date.today() - timedelta(days=1)).isoformat())
    args = parser.parse_args()
    _, competition = selection(args.sport, args.competition)
    print(json.dumps(SportsHub().refresh(args.sport, competition, args.start, args.end), indent=2))
