"""Hardened local-only web app for the NHL pregame prediction model."""

import argparse
import errno
from http.cookies import SimpleCookie
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shlex
import shutil
import tempfile
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
from zoneinfo import ZoneInfo

import joblib
import pandas as pd

import auth
import db_backend
from sports import SPORTS, SportsHub, selection
from goal_prediction import GoalPrediction, NHL_GOAL_PERFORMANCE_START
from score_service import ScoreService
from html import escape
from validate_models import write_prospective_report
from live_model import (trained_probability, completed_ids as live_completed_ids,
                        refresh_completed_games as refresh_live_model)
from NHL import (assemble_dataset, build_goalie_features, build_team_features, load_and_clean,
                 predict_matchup, train_and_evaluate, promotion_quality, recent_quality)
from update_data import (current_season, fetch_schedule, fetch_scores, fetch_standings,
                         fetch_team_schedule, fetch_season_games, validate_season,
                         update, atomic_csv, atomic_json, PREGAME_STATES)
from update_data import fetch_json, WEB_API_BASE


PROJECT_DIR = Path(__file__).resolve().parent
WEB_DIR = PROJECT_DIR / 'web'
SPORT_FILMS = ()  # video films removed (2026-11-24): every sport uses its live canvas animation
MAX_REQUEST_BYTES = 8 * 1024
MAX_FUTURE_DAYS = 365
SCHEDULE_CACHE_SECONDS = 60
LIVE_CACHE_SECONDS = 15
HISTORY_CACHE_SECONDS = 300
LEARNING_RETRY_SECONDS = 600
MAX_RATE_BUCKETS = 100000
BADGE_RATE_LIMIT = 1200
SESSION_COOKIE = 'ie_session'
OAUTH_COOKIE = 'ie_oauth'
FINAL_STATES = {'OFF', 'FINAL'}
NHL_TIMEZONE = ZoneInfo('America/New_York')


LEARNING_HISTORY = None  # default: PROJECT_DIR/data/operations/learning_history.jsonl (resolved at call time)
KEEP_RELEASES = 14


def record_learning(quality, learned, game_count, data_cutoff, path=None):
    """Append one plain record per retraining attempt (kept or rejected) for the site to show."""
    path = Path(path or LEARNING_HISTORY or PROJECT_DIR / 'data' / 'operations' / 'learning_history.jsonl')
    recent = quality.get('recent') or {}
    entry = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'accepted': bool(quality['accepted']),
             'new_games': len(learned), 'total_games': int(game_count), 'data_cutoff': data_cutoff,
             'recent_games': recent.get('games'), 'recent_checked': bool(recent.get('checked')),
             'recent_accuracy': (recent.get('measurements') or {}).get('candidate', {}).get('accuracy'),
             'recent_current_accuracy': (recent.get('measurements') or {}).get('incumbent', {}).get('accuracy'),
             'recent_always_home_accuracy': (recent.get('measurements') or {}).get('always_home', {}).get('accuracy'),
             'last_season_accuracy': (quality.get('measurements') or {}).get('candidate', {}).get('accuracy')}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry) + '\n')
    return entry


def learning_history(limit=30, path=None):
    path = Path(path or LEARNING_HISTORY or PROJECT_DIR / 'data' / 'operations' / 'learning_history.jsonl')
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8').splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows[::-1]


def prune_releases(parent, keep, limit=KEEP_RELEASES):
    """Delete old model releases beyond the newest `limit`, never the active or previous one."""
    keep = {Path(item).resolve() for item in keep}
    releases = sorted((item for item in Path(parent).iterdir() if item.is_dir() and item.name[:8].isdigit()),
                      key=lambda item: item.name, reverse=True)
    removed = []
    for item in releases[limit:]:
        if item.resolve() not in keep:
            shutil.rmtree(item, ignore_errors=True)
            removed.append(item.name)
    return removed


def current_game_day(now=None):
    """NHL fixture dates use Eastern time, not the viewer's or UTC calendar day."""
    return (now or datetime.now(timezone.utc)).astimezone(NHL_TIMEZONE).date()


def final_game_winner(game):
    """Never settle a pick from missing, tied or invalid official final scores."""
    if game.get('gameState') not in FINAL_STATES:
        return None
    away, home = game['awayTeam'], game['homeTeam']
    away_score, home_score = away.get('score'), home.get('score')
    if not (_plausible_score(away_score) and _plausible_score(home_score)) or away_score == home_score:
        return None
    # Official finals include the shootout-deciding goal, so a valid final is never tied.
    return home['abbrev'] if home_score > away_score else away['abbrev']


def _plausible_score(score):
    """A real final score: a plain int (bool is rejected) between 0 and 50."""
    return isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 50


def recorded_predictions(payload):
    """Join frozen picks onto results without recreating historical forecasts."""
    snapshots = {row['game_id']: row for row in auth.prediction_history(None)}
    games = []
    for game in payload['games']:
        snapshot = snapshots.get(game['game_id'])
        eligible = snapshot and snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance']
        result = ('not_scored' if not eligible else 'pending' if snapshot['correct'] is None else
                  'true' if snapshot['correct'] else 'false')
        games.append({**game, 'pregame': snapshot if snapshot and snapshot['captured_state'] == 'FUT' else None,
                      'pregame_result': result})
    return {**payload, 'games': games}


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


def render_page(path, sport='nhl', competition=None, automatic=False, current=None):
    config, competition = selection(sport, competition)
    key, title, heading, description = PAGE_ROUTES[path]
    html = (WEB_DIR / 'index.html').read_text(encoding='utf-8')
    fixed_goals = sport == 'nhl' and key in ('goal-prediction', 'goal-performance') and (PROJECT_DIR/'data/goals/fixed-pair.json').is_file()
    if fixed_goals:
        from nhl_fixed_pair import page_html
        html = re.sub(r'<!-- page:' + key + r' -->(.*?)<!-- /page -->',
                      lambda match: '<!-- page:' + key + ' -->' + page_html() + '<!-- /page -->', html, flags=re.S)
        heading, description = ('Goal predictions' if key == 'goal-prediction' else 'Goal prediction performance'), ''
    html = re.sub(r'<!-- page:([a-z-]+) -->(.*?)<!-- /page -->',
                  lambda match: match[2] if match[1] == key else '', html, flags=re.S)
    for placeholder, value in {'PAGE_KEY': key, 'PAGE_TITLE': title,
                               'PAGE_HEADING': heading, 'PAGE_DESCRIPTION': description,
                               'PERFORMANCE_START_DATE': auth.PERFORMANCE_START_DATE}.items():
        html = html.replace('{{' + placeholder + '}}', value)
    html = html.replace(f'href="{path}" data-nav',
                        f'href="{path}" data-nav class="active" aria-current="page"')
    options = ''.join(f'<a href="{path}?sport={key}" aria-checked="{str(key == sport).lower()}"><span>{escape(meta["name"])}</span><small>{"Selected" if key == sport else "Switch sport"}</small></a>' for key, meta in SPORTS.items())
    switch = f'<details class="sport-menu"><summary aria-label="Choose sport"><img src="/sport-icons/{sport}.svg" alt=""><strong>{escape(config["name"])}</strong><span aria-hidden="true">⌄</span></summary><div class="sport-options" aria-label="Sports">{options}</div></details>'
    choices = ''.join(f'<option value="{escape(code)}" {"selected" if code == competition and not automatic else ""}>{escape(label)}</option>' for code, label in config['competitions'])
    if sport != 'nhl':
        automatic_label = "Automatic · " + dict(config["competitions"])[competition] if automatic else "Current competition · automatic"
        choices = f'<option value="auto" {"selected" if automatic else ""}>{escape(automatic_label)}</option>' + choices
    note = f'<p id="current-competition-note" class="current-competition-note" role="status">{escape((current or {}).get("message", "Finding the current competition…"))}</p>' if automatic and sport != 'nhl' else ''
    selector = f'<label class="competition-control"><span>Competition</span><select id="competition-switch" aria-label="Choose competition">{choices}</select>{note}</label>' if sport != 'nhl' else ''
    html = html.replace('{{SPORT_SWITCH}}', switch).replace('{{COMPETITION_SWITCH}}', selector)
    html = html.replace('{{SPORT}}', sport).replace('{{COMPETITION}}', competition)
    html = html.replace('{{AUTO_COMPETITION_ATTRIBUTE}}', f' data-auto-competition="{str(automatic).lower()}"' if sport != 'nhl' else '')
    if sport == 'nhl':
        html = html.replace('/app.js?v=multisport-2', '/app.js?v=gamecentre-2')  # NHL game centre [new]
    if sport != 'nhl':
        html = html.replace('/app.js', '/sport-app.js').replace('/motion.js', '/sport-motion.js')
        html = html.replace('<div id="prediction-games"', '<div id="prediction-coverage" class="message" role="status" aria-live="polite"></div><div id="prediction-games"')
        html = html.replace('/sport-ui.js?v=2', '/sport-ui.js?v=7').replace('/sports.css?v=4', '/sports.css?v=9').replace('/sport-app.js?v=multisport-2', '/sport-app.js?v=multisport-7')
        html = html.replace('<div id="score-history"', '<div id="sport-performance-evidence" class="sport-performance-evidence" aria-live="polite"></div><div id="score-history"')
        html = html.replace('/sport-motion.js?v=multisport-1', '/sport-motion.js?v=human-v1')
        if sport == 'football':
            html = html.replace('/sport-motion.js?v=human-v1', '/football-motion.js?v=turf-human-3')
            html = html.replace('</head>', '<link rel="stylesheet" href="/football-story.css?v=1"></head>')
            html = html.replace('<div class="arena-progress"', '<div class="football-outro" aria-hidden="true"><img src="/sport-icons/football.svg" alt=""><strong>IceEdge</strong><span>Football</span><small>Read the moment</small></div><div class="arena-progress"')
        if (key == 'dashboard' and sport in SPORT_FILMS
                and all((WEB_DIR / 'sport-films' / f'{sport}.{suffix}').is_file() for suffix in ('mp4', 'jpg'))):
            film_version = (WEB_DIR / 'sport-films' / f'{sport}.mp4').stat().st_mtime_ns
            film = (f'<section class="sport-film-stage panel" aria-label="{escape(config["name"])} cinematic">'
                    f'<video id="sport-film" controls muted loop playsinline preload="metadata" '
                    f'poster="/sport-films/{sport}.jpg" aria-label="Six-second {escape(config["name"])} animation">'
                    f'<source src="/sport-films/{sport}.mp4?v={film_version}" type="video/mp4"></video>'
                    '<p class="sport-film-caption">AI-generated sports animation · not live match footage</p></section>')
            html = re.sub(r'<section class="arena-stage".*?</section>', film, html, count=1, flags=re.S)
            html = re.sub(r'/football-motion.js\?[^"\s]+|/sport-motion.js\?[^"\s]+', '/sport-video.js?v=1', html)
        # No animation on the football, basketball, tennis and volleyball dashboards (user request 2026-11-24):
        # drop the scene, its script, its stylesheet and the pause button. NHL keeps its animation.
        board = ('<section class="live-center panel" aria-labelledby="today-title">'
                 '<div class="section-head"><div><p class="section-kicker">Today at a glance</p><h2 id="today-title">Today’s games &amp; picks</h2></div>'
                 '<a class="module-inline-link" href="/goal-prediction">Score picks ↗</a></div>'
                 '<p class="archive-intro">Every game today with our predicted winner, win chance and the live score. Updates every 30 seconds.</p>'
                 '<label class="live-date-picker"><span>Game day</span><input id="live-date" type="date" aria-label="Dashboard game day"></label>'
                 '<div id="live-message" class="message" role="status" aria-live="polite"></div>'
                 '<div class="live-control"><span class="live-beacon"><i></i> Auto-updating</span><strong id="live-updated">Connecting…</strong></div>'
                 '<div id="prediction-games" class="live-games"></div></section>') if key == 'dashboard' else ''
        html = re.sub(r'<section class="arena-stage".*?</section>\s*', lambda _: board, html, count=1, flags=re.S)
        html = re.sub(r'<script src="/(?:sport|football)-motion\.js\?[^"]*" defer></script>\s*', '', html)
        html = html.replace('<link rel="stylesheet" href="/football-story.css?v=1">', '')
        html = re.sub(r'<button id="motion-toggle"[^>]*>[^<]*</button>\s*', '', html)
        html = html.replace('/iceedge-mark.svg', f'/sport-icons/{sport}.svg')
        replacements = {
            'Original animation · not a live match or prediction': 'Generic animated scene · not match footage or a prediction',
            'Your edge on the ice.': config['tagline'],
            'Live NHL intelligence': config['name'] + ' intelligence',
            '32 verified clubs': 'Competition participants',
            'Official league feed': 'Public score feed',
            'Live score + win probability': 'Live scores · pregame probabilities',
            'Find an NHL team': 'Find a ' + config['noun'],
            'Open Live Matches for the latest score and goal updates.': 'Open Live Scores for the latest match updates.',
            'NHL match center': config['name'] + ' match center',
            'NHL game center': config['name'] + ' match center', 'IceEdge NHL': 'IceEdge ' + config['name'],
            'Your hockey, all here': 'Your ' + config['name'].lower() + ', all here',
            'Global hockey intelligence': config['name'] + ' intelligence',
            'Connected to the ice': 'Connected to the game', 'From the ice': 'From the game',
            'Hockey fan': config['name'] + ' fan', 'Your secure hockey dashboard.': 'Your secure sports dashboard.',
            'The rink wakes</b>': config['surface'].capitalize() + ' in motion</b>',
            'The rink<br><em>comes alive.</em>': config['story'].replace(' comes ', '<br><em>comes ') + '</em>',
            'A player. A puck. One clean shot.': config['action'], 'The rink wakes': config['story'],
            'Live scores · automatic updates': 'Scores · fixtures · predictions',
            'NHL game day': 'Match day · UTC', 'upcoming NHL fixtures': 'upcoming ' + config['name'].lower() + ' fixtures',
            'Live NHL pregame win probabilities powered by official NHL data.': config['name'] + ' scores, fixtures and match probabilities.',
            'Hockey analytics': config['name'] + ' analytics', 'NHL pregame intelligence': config['name'] + ' match intelligence',
            'Full seasons · from 2025–26': 'Recorded competition history', 'Choose an NHL season': 'Choose an archive year',
            'All matches for the selected NHL season': 'All recorded matches for the selected competition year',
            'Official fixtures': 'Competition fixtures', 'Official feed': 'Match feed', 'Teams verified': 'Competition participants',
            'Goals on the board': 'Sets on the board' if sport in ('tennis', 'volleyball', 'table-tennis') else 'Points on the board' if sport in ('basketball', 'rugby') else 'Goals on the board',
            'Today’s pregame picks stay recorded. In-game estimates update as the match changes. Future-day picks are not shown early.': 'Pregame picks are frozen before play. Final results are scored only against recorded picks. Live prediction models are evaluated separately.',
            'Choose a season to see all matches played—preseason, regular season and playoffs. Every team, score and win or loss, with the newest game days first.': 'Choose a year to explore completed matches available in this competition’s collected history. Coverage follows the connected source.',
            'Team records & standings': 'Recorded team results',
            'Performance since ' + auth.PERFORMANCE_START_DATE + ', when the model changed.': 'Performance of predictions recorded before play in this competition.',
        }
        if sport == 'football':
            replacements['Original animation · not a live match or prediction'] = '3D animated scene · generic players · not a live match'
        if config['noun'] == 'player':
            replacements.update({'Will my team win?': 'Will my player win?', 'Will My Team Win?': 'Will My Player Win?',
                'Team records': 'Player records', 'team records': 'player records', 'Team Records': 'Player Records',
                'Your team, in focus': 'Your player, in focus', 'Your club, in focus': 'Your player, in focus',
                'Recent club form': 'Recent player form', 'Choose club': 'Choose player',
                'Away club': 'Player 1', 'Home club': 'Player 2', 'Find your team': 'Find your player',
                'Find an NHL team': 'Find a player', 'Recorded team results': 'Recorded player results',
                'favourite team': 'favourite player'})
        for old, new in replacements.items():
            html = html.replace(old, new)
        # No Dashboard page for football, basketball, tennis and volleyball (user request 2026-11-24): drop its menu
        # entry and send the logo links to Live scores. NHL is unchanged.
        html = re.sub(r'\s*<a href="/" data-nav[^>]*>.*?</a>', '', html, count=1, flags=re.S)
        html = html.replace('class="sidebar-brand" href="/"', 'class="sidebar-brand" href="/live"').replace('class="brand" href="/"', 'class="brand" href="/live"')
        html = re.sub(r'href="(/(?:live|predictions|my-team|schedule|performance|archive|teams|model|goal-prediction|goal-performance)?)"',
                      lambda match: f'href="{match[1]}?sport={sport}&amp;competition={"auto" if automatic else competition}"', html)
    if key in ('goal-prediction', 'goal-performance'):
        if key == 'goal-performance' and sport == 'nhl':
            html = html.replace('<option value="pregame">Before the match</option><option value="live">First live forecast</option>',
                '<option value="goal-count" selected>Archived whole-goal estimates</option>')
            html = html.replace('data-page="goal-performance"',
                f'data-page="goal-performance" data-goal-tracking-start="{NHL_GOAL_PERFORMANCE_START}"')
            html = html.replace('aria-label="Goal performance match day" required',
                f'aria-label="Goal performance match day" min="{NHL_GOAL_PERFORMANCE_START}" required')
            html = html.replace('Historical model check', 'Exact-score policy and archived results')
            html = html.replace('Exact-score results for pregame and genuinely observed live forecasts.',
                'Strict exact-score model status and preserved earlier goal-count results.')
        if sport == 'nhl':
            html = html.replace('Live goal & point predictions', 'Live goal predictions')
            html = html.replace('<p class="archive-intro">',
                '<section id="goal-trial" class="daily-score-wrap" aria-label="Experimental five-hour trial" aria-live="polite"></section><p class="archive-intro">', 1)
            html = html.replace('Your teams. One predicted final score. Follow live matches as the score changes.',
                'Exact-score forecasts require verified player inputs and a validated model.')
            html = html.replace('Integer final-score predictions for actual fixtures, updated with the live game.',
                'Verified player inputs, exact-score probability and expected goal error.')
        html = re.sub(r'<script src="/(?:app|sport-app)\.js[^"\s]*" defer></script>',
                      '<script src="/goal-app.js?v=19" defer></script>', html)
        html = html.replace('/sports.css?v=1', '/sports.css?v=7').replace('/sports.css?v=5', '/sports.css?v=7').replace('/sports.css?v=6', '/sports.css?v=7')
        html = html.replace('<span>Match day</span>', '<span>' + ('NHL game day · New York' if sport == 'nhl' else 'Match day · UTC') + '</span>')
    if fixed_goals:
        html = html.replace('/goal-app.js?v=19', '/fixed-goals.js?v=1')
        html = re.sub(r'<p class="page-intro">.*?</p>', '', html, flags=re.S)
    return html


def load_environment(path):
    """Load local server settings without executing shell expressions."""
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition('=')
        key = key.strip()
        if not separator or not key.replace('_', '').isalnum() or not key[0].isalpha():
            raise ValueError('Invalid environment setting.')
        parts = shlex.split(value, comments=True)
        if len(parts) > 1:
            raise ValueError(f'Quote values containing spaces for {key}.')
        os.environ.setdefault(key, parts[0] if parts else '')


def live_home_probability(pregame, home_score, away_score, period, seconds_in_period,
                          game_state, include_version=False):
    """Use the trained in-game model; retain the old adjustment only before setup."""
    if game_state in FINAL_STATES:
        value = 1.0 if home_score > away_score else 0.0
        return (value, None) if include_version else value
    if game_state == 'FUT':
        return (pregame, None) if include_version else pregame
    trained = (trained_probability(home_score, away_score, max(1, period), seconds_in_period, include_version=True)
               if include_version else trained_probability(home_score, away_score, max(1, period), seconds_in_period))
    if trained is not None:
        return trained
    regulation_elapsed = min(3600, max(0, (max(1, period) - 1) * 1200 + (1200 - seconds_in_period)))
    progress = regulation_elapsed / 3600
    score_weight = .65 + 3.8 * progress ** 3
    logit = math.log(max(.01, min(.99, pregame)) / (1 - max(.01, min(.99, pregame))))
    probability = 1 / (1 + math.exp(-(logit + (home_score - away_score) * score_weight)))
    value = max(.01, min(.99, probability))
    return (value, None) if include_version else value


def local_path(path, label):
    """Resolve a configured path and refuse anything outside this project."""
    resolved = Path(path).resolve()
    if resolved != PROJECT_DIR and PROJECT_DIR not in resolved.parents:
        raise ValueError(f'{label} must be inside the project directory.')
    return resolved


def verified_model_bundle(model_path):
    """Only deserialize the locally trained model when its saved digest matches."""
    model_path = local_path(model_path, 'Model path')
    digest_path = model_path.with_suffix(model_path.suffix + '.sha256')
    if not model_path.is_file() or not digest_path.is_file():
        raise RuntimeError('Model or model checksum is missing; run NHL.py to rebuild it.')
    expected = digest_path.read_text(encoding='ascii').strip().lower()
    if len(expected) != 64 or any(character not in '0123456789abcdef' for character in expected):
        raise RuntimeError('Model checksum file is invalid; run NHL.py to rebuild it.')
    actual = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise RuntimeError('Model integrity check failed; refusing to load the artifact.')
    bundle = joblib.load(model_path)
    required = {'model', 'scaler', 'feat_cols', 'model_name', 'test_metrics'}
    if not isinstance(bundle, dict) or not required.issubset(bundle):
        raise RuntimeError('Model bundle has an unexpected structure.')
    return bundle, actual


def parse_live_date(value):
    """Accept only an ISO calendar date within the web app's live-use window."""
    try:
        parsed = date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError('Use a real date in YYYY-MM-DD format.') from exc
    today = current_game_day()
    if parsed < today:
        raise ValueError('The live predictor accepts today or a future game date.')
    if parsed > today + timedelta(days=MAX_FUTURE_DAYS):
        raise ValueError('Game date must be within the next 365 days.')
    return parsed


def future_forecast_state(target_date, today_games, learned_game_ids, today=None):
    """Gate future forecasts until today's full result batch has been learned."""
    today = today or current_game_day()
    if target_date <= today or not today_games:
        return 'ready'
    if any(game['state'] not in FINAL_STATES for game in today_games):
        return 'waiting'
    return ('learning' if any(game['game_id'] not in learned_game_ids for game in today_games)
            else 'ready')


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


class Predictor:
    def __init__(self, data_dir, model_path):
        data_dir = local_path(data_dir, 'Data directory')
        model_path = local_path(model_path, 'Model path')
        bundle, self.model_sha256 = verified_model_bundle(model_path)
        game, teams, goalies, team_info = load_and_clean(data_dir)
        self.home_prior = float(teams.loc[teams['HoA'] == 'home', 'won'].mean())
        self.data_dir, self.model_path = data_dir, model_path
        self.game_ids = set(game['game_id'].astype(int))
        self.game_count = len(self.game_ids)
        self.teams = build_team_features(game, teams,
            feature_version=bundle.get('feature_version', 'legacy_v1'))
        self.goalies = build_goalie_features(game, goalies)
        self.team_info = team_info
        self.model = bundle['model']
        self.scaler = bundle['scaler']
        self.features = bundle['feat_cols']
        self.data_cutoff = game['date_time_GMT'].max().date()
        self.model_name = str(bundle['model_name'])
        self.metrics = {key: float(value) for key, value in bundle['test_metrics'].items()}
        if not all(math.isfinite(value) for value in self.metrics.values()):
            raise RuntimeError('Model metrics contain non-finite values.')

        metadata_path = data_dir / 'metadata.json'
        self.refreshed_at = None
        if metadata_path.is_file():
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            self.refreshed_at = metadata.get('refreshed_at')

        latest_season = self.teams['season'].max()
        self.latest_season = int(latest_season)
        active_ids = set(self.teams.loc[self.teams['season'] == latest_season, 'team_id'])
        active = team_info[team_info['team_id'].isin(active_ids)].copy()
        self.active_teams = sorted([
            {'abbreviation': str(row.abbreviation), 'name': str(row.teamName),
             'team_id': int(row.team_id)}
            for row in active.itertuples()
        ], key=lambda team: team['name'])
        if len(self.active_teams) != 32:
            raise RuntimeError(f'Expected 32 active NHL teams, found {len(self.active_teams)}.')
        abbreviations = [team['abbreviation'] for team in self.active_teams]
        if len(set(abbreviations)) != len(abbreviations):
            raise RuntimeError('Active NHL team abbreviations are not unique.')
        self.names = dict(zip(active['abbreviation'], active['teamName']))
        self.active_ids = {team['abbreviation']: team['team_id'] for team in self.active_teams}
        unique_info = team_info.drop_duplicates('team_id', keep='last')
        self.names_by_id = dict(zip(unique_info['team_id'].astype(int), unique_info['teamName']))
        self.abbreviations_by_id = dict(zip(
            unique_info['team_id'].astype(int), unique_info['abbreviation']))
        self._schedule_cache = {}
        self._live_cache = {}
        self._history_cache = {}
        self._archive_cache = {}
        self._scores_cache = {}
        self._fixture_cache = {}
        self._cache_lock = threading.Lock()
        self._feed_lock = defaultdict(threading.RLock)
        self._feed_retry = {}
        self._input_checked = {}
        self._input_failures = set()
        self._quality_checked = None
        self.data_quality_status = None

    def _shared_feed(self, name, key, lifetime, refresh):
        cache = getattr(self, name)
        retry_key = (name, key)
        now = time.monotonic()
        with self._cache_lock:
            cached = cache.get(key)
            if cached and now - cached[0] < lifetime:
                return cached[1]
            retry = self._feed_retry.get(retry_key)
            if retry and now < retry[0]:
                if cached and now - cached[0] <= max(lifetime, 60):
                    return cached[1]
                raise RuntimeError(retry[1])
        # A slow historical feed must not block a different date's live refresh.
        with self._cache_lock:
            feed_lock = self._feed_lock[retry_key]
        recent = cached and now - cached[0] <= max(lifetime, 60)
        if not feed_lock.acquire(blocking=not bool(recent)):
            return cached[1]
        try:
            now = time.monotonic()
            with self._cache_lock:
                cached = cache.get(key)
                if cached and now - cached[0] < lifetime:
                    return cached[1]
                retry = self._feed_retry.get(retry_key)
                if retry and now < retry[0]:
                    if cached and now - cached[0] <= max(lifetime, 60):
                        return cached[1]
                    raise RuntimeError(retry[1])
            try:
                value = refresh()
            except RuntimeError as error:
                with self._cache_lock:
                    if retry_key not in self._feed_retry and len(self._feed_retry) >= 128:
                        self._feed_retry.pop(next(iter(self._feed_retry)))
                    self._feed_retry[retry_key] = (time.monotonic() + LIVE_CACHE_SECONDS, str(error))
                if cached and time.monotonic() - cached[0] <= max(lifetime, 60):
                    return cached[1]
                raise
            with self._cache_lock:
                if key not in cache and len(cache) >= 128:
                    expired = next(iter(cache))
                    cache.pop(expired)
                    self._feed_retry.pop((name, expired), None)
                cache[key] = (time.monotonic(), value)
                self._feed_retry.pop(retry_key, None)
            return value
        finally:
            feed_lock.release()

    def predict(self, home, away, game_date):
        home, away = str(home).upper(), str(away).upper()
        active = {team['abbreviation'] for team in self.active_teams}
        if home not in active or away not in active:
            raise ValueError('Select two current NHL teams.')
        if home == away:
            raise ValueError('Home and away teams must be different.')
        scheduled = parse_live_date(game_date)
        result = predict_matchup(
            home, away, self.model, self.scaler, self.features, self.teams,
            self.goalies, self.team_info, pd.Timestamp(scheduled) + pd.Timedelta(hours=12),
            verbose=False)
        if result is None:
            raise ValueError('The selected matchup does not have enough history.')
        home_probability = float(result['home_win_probability'])
        if not math.isfinite(home_probability) or not 0 <= home_probability <= 1:
            raise RuntimeError('The model produced an invalid probability.')
        return {
            'home': home, 'away': away,
            'home_name': str(self.names[home]), 'away_name': str(self.names[away]),
            'home_probability': home_probability,
            'away_probability': 1 - home_probability,
            'winner': result['predicted_winner'],
            'winner_name': str(self.names[result['predicted_winner']]),
            'game_date': scheduled.isoformat(),
            'model_sha256': self.model_sha256,
        }

    @staticmethod
    def _pick_uses_older_model(game_id, prediction):
        """True when an unplayed saved pick came from an earlier model/data release.

        The in-memory "refresh after learning" flag is lost on a restart or when a
        capture attempt fails on a flaky network, which left some picks frozen with
        inputs that were missing the teams' latest games. Comparing the saved model
        checksum with the live one is stateless, so those picks still get re-made
        before puck drop. Settled or started games are never touched.
        """
        current = prediction.get('model_sha256')
        saved = auth.prediction_snapshot(game_id)
        return bool(current and saved and saved['captured_state'] == 'FUT'
                    and saved['actual_winner'] is None and saved['model_sha256'] != current)

    def scheduled_predictions(self, game_date, refresh_snapshots=False):
        scheduled = parse_live_date(game_date)
        cache_key = scheduled.isoformat()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._schedule_cache.get(cache_key)
            if cached and not refresh_snapshots and now - cached[0] < SCHEDULE_CACHE_SECONDS:
                return cached[1]
        predictions = []
        failed = False
        for game in fetch_schedule(scheduled):
            if pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC'):
                continue
            auth.record_reference(game['id'], {'start_time_utc': game['startTimeUTC']},
                                  self.home_prior, 'fixed_home_prior_v1')
            try:
                prediction = self.predict(
                    game['homeTeam']['abbrev'], game['awayTeam']['abbrev'], scheduled.isoformat())
            except (RuntimeError, ValueError):
                failed = True
                logging.getLogger(__name__).exception('Pregame prediction for %s will retry', game['id'])
                continue
            prediction.update({'game_id': int(game['id']),
                               'start_time_utc': str(game['startTimeUTC'])})
            # Inference can cross puck drop; never freeze or refresh a pick after start.
            if pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC'):
                continue
            if refresh_snapshots or self._pick_uses_older_model(game['id'], prediction):
                auth.refresh_pending_prediction(game['id'], prediction)
            else:
                auth.record_prediction(game['id'], prediction, 'FUT')
            predictions.append(prediction)
        with self._cache_lock:
            self._schedule_cache = {} if failed else {cache_key: (now, predictions)}
        return predictions

    def scoreboard(self, game_date):
        return self._shared_feed('_scores_cache', str(game_date), LIVE_CACHE_SECONDS,
                                 lambda: fetch_scores(game_date))

    def fixtures(self, game_date, live=False):
        """Official match details only: no forecasting, snapshot writes or learning gate."""
        scheduled = date.fromisoformat(str(game_date))
        today = current_game_day()
        if scheduled < date(2025, 7, 1) or scheduled > today + timedelta(days=MAX_FUTURE_DAYS):
            raise ValueError('Browse NHL fixtures from the 2025–26 season through the next year.')
        key = (scheduled.isoformat(), live)
        def refresh():
            source = (fetch_scores(scheduled, regular_season_only=False) if live else
                      fetch_schedule(scheduled, regular_season_only=False))
            games = []
            for game in source:
                if game['gameType'] not in (1, 2, 3):
                    continue
                away, home = game['awayTeam'], game['homeTeam']
                final = game['gameState'] in FINAL_STATES
                if final and final_game_winner(game) is None:
                    raise RuntimeError('Official final scores are temporarily incomplete. Retry shortly.')
                clock = game.get('clock') or {}
                goals = game.get('goals') or []
                goal = goals[-1] if goals else None
                schedule_confirmed = game.get('gameScheduleState', 'OK') == 'OK'
                def team_name(team):
                    place = (team.get('placeName') or {}).get('default', '')
                    common = (team.get('commonName') or team.get('name') or {}).get('default', '')
                    return ((place + ' ' + common).strip() if place else
                            self.names.get(team['abbrev']) or common or team['abbrev'])
                games.append({
                    'game_id': int(game['id']), 'game_date': game.get('gameDate', scheduled.isoformat()),
                    'game_type': {1: 'Preseason', 2: 'Regular season', 3: 'Playoffs'}[game['gameType']],
                    'state': 'OFF' if final else game['gameState'],
                    'time_confirmed': schedule_confirmed, 'model_eligible': schedule_confirmed,
                    'exclusion_reason': None if schedule_confirmed else 'Official schedule is postponed or unconfirmed.',
                    'away': away['abbrev'], 'home': home['abbrev'],
                    'away_name': team_name(away), 'home_name': team_name(home),
                    'away_score': int(away.get('score') or 0), 'home_score': int(home.get('score') or 0),
                    'start_time_utc': str(game['startTimeUTC']),
                    'season': int(game['season']) if game.get('season') is not None else current_season(scheduled),
                    'neutral': game.get('neutralSite') if isinstance(game.get('neutralSite'), bool) else None,
                    'period': int(game.get('period') or 0),
                    'period_type': (game.get('periodDescriptor') or {}).get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''),
                    'venue': (game.get('venue') or {}).get('default', ''),
                    'latest_goal': None if not goal else {
                        'team': goal.get('teamAbbrev'), 'scorer': (goal.get('name') or {}).get('default'),
                        'period': goal.get('period'), 'time': goal.get('timeInPeriod'),
                    },
                })
            return games
        return self._shared_feed('_fixture_cache', key, LIVE_CACHE_SECONDS if live else SCHEDULE_CACHE_SECONDS, refresh)

    def fixtures_with_freshness(self, game_date):
        games = self.fixtures(game_date, live=True)
        key = (str(game_date), True)
        with self._cache_lock:
            cached = self._fixture_cache.get(key)
            pending = (self._feed_lock[('_fixture_cache', key)]
                       if cached and time.monotonic()-cached[0] >= LIVE_CACHE_SECONDS else None)
        if pending is not None:
            # Capture checks must await an in-flight refresh, not its older UI fallback.
            with pending:
                pass
            games = self.fixtures(game_date, live=True)
        with self._cache_lock:
            cached = self._fixture_cache.get(key)
            stale = cached is None or time.monotonic() - cached[0] >= LIVE_CACHE_SECONDS
        return games, stale

    def live_predictions(self, game_date, forecasts_ready=True):
        scheduled = date.fromisoformat(str(game_date))
        today = current_game_day()
        if scheduled > today:
            raise ValueError('Use the schedule board for future predictions.')
        cache_key = (scheduled.isoformat(), forecasts_ready)
        def refresh():
            games = []
            source = self.scoreboard(scheduled)
            observed = getattr(self, '_scores_cache', {}).get(str(scheduled))
            source_fresh = observed is None or time.monotonic() - observed[0] < LIVE_CACHE_SECONDS
            for game in source:
                away, home = game['awayTeam'], game['homeTeam']
                state = ('OFF' if game['gameState'] in FINAL_STATES else
                         'FUT' if game['gameState'] in PREGAME_STATES else game['gameState'])
                if state == 'OFF' and final_game_winner(game) is None:
                    raise RuntimeError('Official final scores are temporarily incomplete. Retry shortly.')
                snapshot = auth.prediction_snapshot(game['id'])
                prediction_error = ''
                retryable = state == 'FUT' and pd.Timestamp(game['startTimeUTC']) > pd.Timestamp.now(tz='UTC')
                if not snapshot and forecasts_ready and retryable:
                    try:
                        prediction = self.predict(home['abbrev'], away['abbrev'], today.isoformat())
                        prediction['game_date'] = game['gameDate']
                        prediction['start_time_utc'] = game['startTimeUTC']
                        if pd.Timestamp(game['startTimeUTC']) > pd.Timestamp.now(tz='UTC'):
                            snapshot = auth.record_prediction(game['id'], prediction, 'FUT')
                        else:
                            retryable = False
                    except (RuntimeError, ValueError) as error:
                        prediction_error = str(error)
                        logging.getLogger(__name__).warning('Prediction %s unavailable: %s', game['id'], error)
                recorded = snapshot and snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance']
                if not recorded:
                    retryable = retryable and snapshot is None
                    if snapshot and state == 'OFF':
                        auth.finalize_prediction(game['id'], final_game_winner(game))
                    games.append({
                        'game_id': int(game['id']), 'game_date': str(game['gameDate']), 'state': state,
                        'start_time_utc': str(game['startTimeUTC']), 'home': home['abbrev'],
                        'away': away['abbrev'], 'home_name': self.names[home['abbrev']],
                        'away_name': self.names[away['abbrev']],
                        'away_score': int(away.get('score') or 0), 'home_score': int(home.get('score') or 0),
                        'forecasts_ready': False, 'pregame_recorded': False,
                        'prediction_retryable': bool(retryable),
                        'prediction_error': prediction_error or ('Pregame forecast is being prepared; automatic retry is active.'
                            if retryable else 'No pregame prediction was recorded before start. Official results are retained for learning.'),
                        'pregame_result': 'pending' if retryable else 'not_scored',
                    })
                    continue
                prediction = {
                    'home': snapshot['home'], 'away': snapshot['away'],
                    'home_name': snapshot['home_name'], 'away_name': snapshot['away_name'],
                    'game_date': snapshot['game_date'],
                }
                prediction.update({
                    'home_probability': float(snapshot['home_probability']),
                    'away_probability': 1 - float(snapshot['home_probability']),
                    'winner': snapshot['predicted_winner'],
                    'winner_name': snapshot['predicted_winner_name'],
                })
                clock = game.get('clock') or {}
                period = int(game.get('period') or 0)
                seconds = int(clock.get('secondsRemaining') or 0)
                away_score, home_score = int(away.get('score') or 0), int(home.get('score') or 0)
                pregame_winner, pregame_winner_name = prediction['winner'], prediction['winner_name']
                home_probability, model_sha256 = live_home_probability(
                    prediction['home_probability'], home_score, away_score, period, seconds, state, include_version=True)
                if (source_fresh and model_sha256 and period >= 1 and 'secondsRemaining' in clock
                        and (game.get('periodDescriptor') or {}).get('periodType') != 'SO'):
                    auth.record_live_estimate(int(game['id']), str(game['gameDate']), state,
                        period, seconds, home_score, away_score, home_probability, model_sha256)
                live_winner = home['abbrev'] if home_probability >= .5 else away['abbrev']
                live_winner_name = prediction['home_name'] if home_probability >= .5 else prediction['away_name']
                goals = game.get('goals') or []
                last_goal = goals[-1] if goals else None
                if state == 'OFF':
                    actual_winner = final_game_winner(game)
                    snapshot = auth.finalize_prediction(game['id'], actual_winner)
                pregame_result = ('pending' if state != 'OFF' else
                                  ('not_scored' if snapshot['correct'] is None else
                                   ('true' if snapshot['correct'] else 'false')))
                games.append({
                    **prediction,
                    'game_id': int(game['id']), 'state': state,
                    'pregame_recorded': snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance'],
                    'start_time_utc': str(game['startTimeUTC']),
                    'away_score': away_score, 'home_score': home_score,
                    'period': period, 'period_type': (game.get('periodDescriptor') or {}).get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''),
                    'clock_running': bool(clock.get('running')),
                    'home_probability': home_probability,
                    'away_probability': 1 - home_probability,
                    'pregame_winner': pregame_winner, 'pregame_winner_name': pregame_winner_name,
                    'pregame_result': pregame_result,
                    'winner': live_winner, 'winner_name': live_winner_name,
                    'latest_goal': None if not last_goal else {
                        'team': last_goal.get('teamAbbrev'),
                        'scorer': (last_goal.get('name') or {}).get('default'),
                        'period': last_goal.get('period'),
                        'time': last_goal.get('timeInPeriod'),
                    },
                    'estimate_kind': 'pregame' if state == 'FUT' else (
                        'final' if state == 'OFF' else 'live'),
                })
            return games
        return self._shared_feed('_live_cache', cache_key, LIVE_CACHE_SECONDS, refresh)

    def prediction_coverage(self, game_date, observed_games=None):
        """Check the ledger against the schedule, independently of the score feed."""
        fixtures = [game for game in self.fixtures(game_date) if game['game_type'] == 'Regular season']
        snapshots = {row['game_id']: row for row in auth.prediction_history(None)}
        missing, retrying, unscored = [], [], []
        now = pd.Timestamp.now(tz='UTC')
        for game in fixtures:
            row = snapshots.get(game['game_id'])
            if row and row['captured_state'] == 'FUT' and not row['excluded_from_performance']:
                continue
            missing.append(game['game_id'])
            upcoming = game['state'] in PREGAME_STATES and pd.Timestamp(game['start_time_utc']) > now
            (retrying if upcoming and row is None else unscored).append(game['game_id'])
        observed = None if observed_games is None else {row['game_id'] for row in observed_games}
        entry = self._fixture_cache.get((str(game_date), False))
        age = time.monotonic() - entry[0] if entry else 0
        return {'scheduled': len(fixtures), 'predicted': len(fixtures) - len(missing),
                'schedule_age_seconds': round(age, 1), 'schedule_stale': age >= SCHEDULE_CACHE_SECONDS,
                'missing_game_ids': missing, 'retrying_game_ids': retrying,
                'unscored_game_ids': unscored,
                'missing_score_feed_game_ids': [] if observed is None else
                    [game['game_id'] for game in fixtures if game['game_id'] not in observed],
                'source': f'https://api-web.nhle.com/v1/schedule/{game_date}'}

    def collect_pregame_inputs(self):
        """Preserve timestamped official inputs for future feature validation."""
        if self._quality_checked != self.model_sha256:
            from data_quality import report
            quality = report(*load_and_clean(self.data_dir))
            atomic_json(quality, PROJECT_DIR / 'data' / 'evaluations' / 'data_quality.json')
            self.data_quality_status = {'status': quality['status'], 'identity_flags': quality['identity_flags'],
                                       'distribution_alerts': quality['distribution_alerts']}
            self._quality_checked = self.model_sha256
        today = current_game_day()
        observed = 0
        fixtures = [game for day in (today, today + timedelta(days=1)) for game in self.fixtures(day)
                    if game['game_type'] == 'Regular season' and game['state'] in PREGAME_STATES
                    and game.get('model_eligible', True) and game.get('time_confirmed') is not False]
        active = {game['game_id'] for game in fixtures}
        self._input_checked = {key: checked for key, checked in self._input_checked.items() if key[0] in active}
        self._input_failures = {key for key in self._input_failures if key[0] in active}
        for game in fixtures:
            if pd.Timestamp(game['start_time_utc']) <= pd.Timestamp.now(tz='UTC'):
                continue
            for source in ('landing', 'boxscore'):
                key = (game['game_id'], source)
                if time.monotonic() - self._input_checked.get(key, -300) < 60:
                    continue
                self._input_checked[key] = time.monotonic()
                try:
                    payload = fetch_json(f'{WEB_API_BASE}/gamecenter/{game["game_id"]}/{source}', timeout=10)
                    auth.record_pregame_inputs(game['game_id'], source, payload)
                    self._input_failures.discard(key)
                    observed += 1
                except (RuntimeError, ValueError) as error:
                    self._input_failures.add(key)
                    logging.getLogger(__name__).warning('Pregame inputs %s/%s will retry: %s', game['game_id'], source, error)
            minutes = (pd.Timestamp(game['start_time_utc']) - pd.Timestamp.now(tz='UTC')).total_seconds() / 60
            key = (game['game_id'], 'roster')
            if 0 < minutes <= 90 and time.monotonic() - self._input_checked.get(key, -300) >= 60:
                self._input_checked[key] = time.monotonic()
                unavailable = {'id': int(game['game_id']), 'startTimeUTC': game['start_time_utc'],
                    'gameState': game['state'], 'home': str(game['home']), 'away': str(game['away']),
                    'game_date': game['game_date'], 'html': None}
                try:
                    from nhl_pregame import fetch_roster
                    payload = fetch_roster(game)
                    auth.record_pregame_inputs(game['game_id'], 'roster', payload or unavailable)
                    self._input_failures.discard(key)
                    if payload is not None:
                        observed += 1
                except (RuntimeError, ValueError) as error:
                    auth.record_pregame_inputs(game['game_id'], 'roster', unavailable)
                    self._input_failures.add(key)
                    logging.getLogger(__name__).warning('Official lineup %s will retry: %s', game['game_id'], error)
        return {'observed': observed, 'failed_game_ids': sorted({key[0] for key in self._input_failures}),
                'goalie_confirmation': 'Official roster starter markers, observed before start, are archived when available. '
                    'Goalie leaders are not confirmed starters. New lineup inputs are not yet used by the score model.'}

    def _archive_today(self):
        today = current_game_day().isoformat()
        return self._shared_feed('_archive_cache', ('today', today), 60,
                                 lambda: fetch_scores(today, regular_season_only=False))

    def archive_seasons(self):
        latest = self.latest_season
        try:
            started = [int(game['season']) for game in self._archive_today()
                       if game['gameState'] in ('OFF', 'FINAL', 'LIVE', 'CRIT')]
            latest = max([latest, *started])
        except (RuntimeError, ValueError):
            pass
        latest = min(latest, current_season(current_game_day()))
        return [{'season': year * 10000 + year + 1,
                 'label': f'{year}–{str(year + 1)[-2:]} season'}
                for year in range(2025, latest // 10000 + 1)]

    def game_archive(self, season):
        season = validate_season(season)
        if not 20252026 <= season <= current_season(current_game_day()):
            raise ValueError('Choose an available NHL season, starting with 2025–26.')
        seasons = self.archive_seasons()
        if season not in {row['season'] for row in seasons}:
            raise ValueError('Choose an available NHL season, starting with 2025–26.')
        today = current_game_day().isoformat()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._archive_cache.get(season)
            lifetime = 60 if season == seasons[-1]['season'] else HISTORY_CACHE_SECONDS
            if cached and now - cached[0] < lifetime:
                return {**cached[1], 'seasons': seasons}
        records = {}
        for row in fetch_season_games(season):
            # NHL registry state 6 = final, 7 = off. Never score future fixtures.
            if row['gameStateId'] not in (6, 7) or row['gameType'] not in (1, 2, 3) or row['gameDate'] > today:
                continue
            records[int(row['id'])] = {
                'id': row['id'], 'gameDate': row['gameDate'], 'gameType': row['gameType'],
                'gameState': 'FINAL', 'season': season,
                'awayTeam': {'id': row['visitingTeamId'], 'score': row.get('visitingScore')},
                'homeTeam': {'id': row['homeTeamId'], 'score': row.get('homeScore')},
            }
        if season == seasons[-1]['season']:
            for game in self._archive_today():
                if int(game['season']) == season and game['gameState'] in ('OFF', 'FINAL', 'LIVE', 'CRIT') and game['gameType'] in (1, 2, 3):
                    records[int(game['id'])] = game
        games = []
        for game in records.values():
            final = game['gameState'] in FINAL_STATES
            scores = [team.get('score') for team in (game['awayTeam'], game['homeTeam'])]
            if final and any(score is None for score in scores):
                raise RuntimeError('The NHL registry is missing a final score. Retry shortly.')
            scores = [None if score is None else int(score) for score in scores]
            outcomes = [None, None]
            if final:
                outcomes = (['DRAW', 'DRAW'] if scores[0] == scores[1] else
                            ['WIN', 'LOSS'] if scores[0] > scores[1] else ['LOSS', 'WIN'])
            teams = []
            for team, score, outcome in zip((game['awayTeam'], game['homeTeam']), scores, outcomes):
                team_id = int(team['id'])
                abbreviation = team.get('abbrev') or self.abbreviations_by_id.get(team_id, str(team_id))
                place = (team.get('placeName') or {}).get('default', '')
                common = (team.get('commonName') or team.get('name') or {}).get('default', '')
                name = ((place + ' ' + common).strip() if place else
                        self.names_by_id.get(team_id) or common or abbreviation)
                teams.append({'abbreviation': abbreviation, 'name': str(name),
                              'score': score, 'result': outcome})
            games.append({
                'game_id': int(game['id']), 'game_date': game['gameDate'], 'season': season,
                'game_type': {1: 'Preseason', 2: 'Regular season', 3: 'Playoffs'}[game['gameType']],
                'state': 'FINAL' if final else game['gameState'],
                'period_type': (game.get('gameOutcome') or {}).get('lastPeriodType') or
                               (game.get('periodDescriptor') or {}).get('periodType'),
                'venue': (game.get('venue') or {}).get('default', ''),
                'away': teams[0], 'home': teams[1],
                'winner_name': next((team['name'] for team in teams if team['result'] == 'WIN'), None),
            })
        games.sort(key=lambda game: (game['game_date'], game['game_id']), reverse=True)
        payload = {'season': season, 'seasons': seasons,
                   'season_label': next(row['label'] for row in seasons if row['season'] == season),
                   'games': games, 'total_games': len(games),
                   'completed_games': sum(game['state'] == 'FINAL' for game in games),
                   'total_goals': sum((team['score'] or 0) for game in games
                                      for team in (game['away'], game['home']))}
        with self._cache_lock:
            if len(self._archive_cache) >= 8:
                self._archive_cache.pop(next(iter(self._archive_cache)))
            self._archive_cache[season] = (now, payload)
        return payload

    def team_history(self, abbreviation):
        abbreviation = str(abbreviation).upper()
        if abbreviation not in self.names:
            raise ValueError('Select a current NHL team.')
        now = time.monotonic()
        with self._cache_lock:
            cached = self._history_cache.get(abbreviation)
            if cached and now - cached[0] < HISTORY_CACHE_SECONDS:
                return cached[1]
        standings = fetch_standings()
        standing = next((row for row in standings
                         if (row.get('teamAbbrev') or {}).get('default') == abbreviation), None)
        if not standing:
            raise RuntimeError('Official NHL standings do not contain this team yet.')
        completed = {}
        team_id = self.active_ids[abbreviation]
        rows = self.teams.drop_duplicates(['game_id', 'team_id'], keep='last')
        team_rows = rows[rows['team_id'] == team_id][
            ['game_id', 'date_time_GMT', 'season', 'HoA', 'won', 'settled_in', 'goals']]
        opponents = rows[(rows['game_id'].isin(team_rows['game_id']))
                         & (rows['team_id'] != team_id)][['game_id', 'team_id', 'goals']].rename(
            columns={'team_id': 'opponent_id', 'goals': 'opponent_score'})
        historical = team_rows.merge(opponents, on='game_id', how='inner', validate='one_to_one')
        for row in historical.itertuples():
            opponent_id = int(row.opponent_id)
            period_type = None if pd.isna(row.settled_in) else str(row.settled_in)
            result = 'W' if int(row.won) else ('OTL' if period_type in ('OT', 'SO') else 'L')
            completed[int(row.game_id)] = {
                'game_id': int(row.game_id), 'game_date': row.date_time_GMT.date().isoformat(),
                'season': int(row.season), 'home_away': 'Home' if row.HoA == 'home' else 'Away',
                'opponent': str(self.abbreviations_by_id.get(opponent_id, opponent_id)),
                'opponent_name': str(self.names_by_id.get(opponent_id, f'Team {opponent_id}')),
                'team_score': int(row.goals), 'opponent_score': int(row.opponent_score),
                'result': result, 'period_type': period_type,
            }
        for history_year in range(2025, self.latest_season // 10000 + 1):
            history_season = history_year * 10000 + history_year + 1
            for game in fetch_team_schedule(abbreviation, history_season):
                if game.get('gameType') != 2 or game.get('gameState') not in ('FINAL', 'OFF'):
                    continue
                away, home = game['awayTeam'], game['homeTeam']
                is_home = home.get('abbrev') == abbreviation
                team, opponent = (home, away) if is_home else (away, home)
                if any(value.get('score') is None for value in (team, opponent)):
                    raise RuntimeError('Official final scores are temporarily incomplete.')
                team_score, opponent_score = int(team.get('score') or 0), int(opponent.get('score') or 0)
                period_type = (game.get('periodDescriptor') or {}).get('periodType')
                result = 'W' if team_score > opponent_score else ('OTL' if period_type in ('OT', 'SO') else 'L')
                opponent_abbreviation = str(opponent.get('abbrev'))
                completed[int(game['id'])] = {
                    'game_id': int(game['id']), 'game_date': str(game['gameDate']),
                    'season': history_season,
                    'home_away': 'Home' if is_home else 'Away',
                    'opponent': opponent_abbreviation,
                    'opponent_name': self.names.get(opponent_abbreviation, opponent_abbreviation),
                    'team_score': team_score, 'opponent_score': opponent_score,
                    'result': result, 'period_type': period_type,
                }
        completed = sorted(completed.values(),
                           key=lambda game: (game['game_date'], game['game_id']), reverse=True)
        payload = {
            'team': abbreviation, 'team_name': self.names[abbreviation],
            'season': self.latest_season, 'games_played': int(standing['gamesPlayed']),
            'wins': int(standing['wins']), 'losses': int(standing['losses']),
            'ot_losses': int(standing['otLosses']), 'points': int(standing['points']),
            'goals_for': int(standing['goalFor']), 'goals_against': int(standing['goalAgainst']),
            'streak': f"{standing['streakCode']}{standing['streakCount']}",
            'last_ten': f"{standing['l10Wins']}-{standing['l10Losses']}-{standing['l10OtLosses']}",
            'season_completed': sum(game['season'] == self.latest_season for game in completed),
            'total_games': len(completed),
            'games': completed,
        }
        with self._cache_lock:
            self._history_cache[abbreviation] = (now, payload)
        return payload


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, predictor, bind_and_activate=True):
        self._worker_stop = threading.Event()
        self._mail_slots = threading.BoundedSemaphore(8)
        self._mail_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='account-mail')
        super().__init__(address, handler, bind_and_activate=bind_and_activate)
        self.predictor = predictor
        self.sports = SportsHub()
        from score_pool import ScoreHistoryHub
        # Small tournaments train their score models on related competitions' history (see score_pool.py).
        from score_decision import decision_goal_prediction
        # Non-NHL picks are chosen for the user's goal rule (see score_decision.py); NHL is unchanged.
        self.goals = decision_goal_prediction(ScoreService)(ScoreHistoryHub(self.sports), lambda: self.predictor)
        from nhl_fixed_pair import FixedPair
        self.fixed_pair = FixedPair(self.goals)
        self._request_times = defaultdict(deque)
        self._rate_lock = threading.Lock()
        self._last_rate_cleanup = -60.0
        self._learning_lock = threading.Lock()
        self._score_lock = threading.Lock()
        self._learning_running = False
        self._last_learning_attempt = -LEARNING_RETRY_SECONDS
        self._live_learning_running = False
        self._last_live_attempt = -LEARNING_RETRY_SECONDS
        self._score_cache = (0.0, None)
        self._prepared_dates = set()
        self._refresh_after_learning = False
        self._last_evaluation_signature = None
        self._worker_threads = {}
        self._capture_checked = None
        self._capture_status = {}
        self._results_checked = None
        self._results_error = False
        self._inputs_checked, self._inputs_error = None, False
        self.input_status = {'state': 'waiting'}
        self.learning_status = {
            'state': 'ready', 'message': f'Model includes {predictor.game_count:,} completed games.',
            'updated_at': predictor.refreshed_at,
        }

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

    def rate_limited(self, address, limit=120, window=60):
        now = time.monotonic()
        with self._rate_lock:
            if now - self._last_rate_cleanup >= 60:
                self._request_times = defaultdict(deque, {key: values for key, values in self._request_times.items()
                    if values and now - values[-1] <= 600})
                self._last_rate_cleanup = now
            if address not in self._request_times and len(self._request_times) >= MAX_RATE_BUCKETS:
                return True
            attempts = self._request_times[address]
            while attempts and now - attempts[0] > window:
                attempts.popleft()
            if len(attempts) >= limit:
                return True
            attempts.append(now)
            return False

    def maybe_learn(self, games):
        if not games or any(game['state'] not in FINAL_STATES for game in games):
            return
        self.maybe_learn_live(games)
        missing = [game['game_id'] for game in games
                   if game['game_id'] not in self.predictor.game_ids]
        now = time.monotonic()
        with self._learning_lock:
            if (not missing or os.getenv('ICEEDGE_AUTO_LEARN', '1') != '1'
                    or self._learning_running or now - self._last_learning_attempt < LEARNING_RETRY_SECONDS):
                return
            self._learning_running = True
            self._last_learning_attempt = now
        self.learning_status = {
            'state': 'learning',
            'message': f'Learning from {len(missing)} newly completed game(s)…',
            'updated_at': datetime.now(timezone.utc).isoformat(),
        }
        threading.Thread(target=self._learn, args=(missing,), daemon=True).start()

    def maybe_learn_live(self, games):
        now = time.monotonic()
        with self._learning_lock:
            if (os.getenv('ICEEDGE_AUTO_LEARN', '1') != '1' or self._live_learning_running
                    or now - self._last_live_attempt < LEARNING_RETRY_SECONDS):
                return
            self._last_live_attempt = now
            self._live_learning_running = True

        def run():
            try:
                known = live_completed_ids()
                missing = [game['game_id'] for game in games if game['game_id'] not in known]
                if missing:
                    refresh_live_model(missing)
            except Exception:
                logging.getLogger(__name__).exception('Live learning retry; previous model retained')
            finally:
                with self._learning_lock:
                    self._live_learning_running = False
        threading.Thread(target=run, name='daily-live-learning', daemon=True).start()

    def require_forecast_ready(self, game_date):
        target = parse_live_date(game_date)
        today = current_game_day()
        if target > today:
            raise ValueError('Future-day predictions appear on that game day, after prior results are learned.')
        # Include the last learned date: more games can finish later on that same day.
        first_day = self.predictor.data_cutoff
        last_day = today if target > today else today - timedelta(days=1)
        closed_games = []
        waiting = False
        for offset in range(max(0, (last_day - first_day).days + 1)):
            game_day = first_day + timedelta(days=offset)
            try:
                raw_games = self.predictor.scoreboard(game_day)
            except RuntimeError:
                return f'Results check delayed. Picks use the verified model through {self.predictor.data_cutoff}.'
            if any(game['gameState'] not in FINAL_STATES for game in raw_games):
                waiting = True
            else:
                closed_games.extend({'game_id': int(game['id']), 'state': 'OFF'}
                                    for game in raw_games)
        missing = [game for game in closed_games if game['game_id'] not in self.predictor.game_ids]
        if closed_games:
            self.maybe_learn_live(closed_games)
        if missing:
            self.maybe_learn(closed_games)
            return f'Results are being learned. Picks use the verified model through {self.predictor.data_cutoff}.'
        if waiting:
            return f'Previous games are unfinished. Picks use the verified model through {self.predictor.data_cutoff}.'
        return ''

    def capture_cycle(self):
        """Keep capture independent of slow result downloads and research jobs."""
        today = current_game_day()
        capture_failed = False
        status = {}
        # Save tomorrow's early starts privately before result downloads or retraining.
        for game_day in (today, today + timedelta(days=1)):
            try:
                refresh = self._refresh_after_learning and game_day.isoformat() not in self._prepared_dates
                self.predictor.scheduled_predictions(game_day, refresh_snapshots=refresh)
                self._prepared_dates.add(game_day.isoformat())
                status[str(game_day)] = self.predictor.prediction_coverage(game_day)
                if status[str(game_day)]['missing_game_ids']:
                    logging.getLogger(__name__).error('Missing pregame picks: %s', status[str(game_day)]['missing_game_ids'])
            except (RuntimeError, ValueError) as error:
                capture_failed = True
                status[str(game_day)] = {'error': str(error)[:220]}
                logging.getLogger(__name__).warning('Pregame capture for %s will retry: %s', game_day, error)
        self._capture_status = status
        self._capture_checked = time.monotonic()
        if not capture_failed:
            self._refresh_after_learning = False

    def daily_cycle(self, capture=True):
        """Run independently of browser traffic, including across midnight and restarts."""
        today = current_game_day()
        if capture:
            self.capture_cycle()
        self._results_error = False
        try:
            finished = self.predictor.scoreboard(today)
        except RuntimeError as error:
            self._results_error = True
            logging.getLogger(__name__).warning('Results feed will retry: %s', error)
            finished = []
        if finished and all(game['gameState'] in FINAL_STATES for game in finished):
            self.maybe_learn([{'game_id': int(game['id']), 'state': 'OFF'} for game in finished])
        try:
            message = self.require_forecast_ready(today.isoformat())
            self._results_error = self._results_error or message.startswith('Results check delayed')
        except (RuntimeError, ValueError) as error:
            self._results_error = True
            logging.getLogger(__name__).warning('Learning check will retry; retaining verified model: %s', error)
        self._results_checked = time.monotonic()
        if self.fixed_pair.enabled:
            try:  # daily refit of the NHL goal model (also runs from the sleep catch-up via daily_cycle)
                self.fixed_pair.goal_model()
            except (OSError, RuntimeError, ValueError) as error:
                logging.getLogger(__name__).warning('Goal model refit will retry: %s', error)
        scoreboard = self.prediction_scores()
        if isinstance(scoreboard, dict) and isinstance(scoreboard.get('total'), dict):
            total = scoreboard['total']
            signature = (today, total['scored'], total['pending'])
            if signature != self._last_evaluation_signature:
                try:
                    write_prospective_report(prospective_database())
                    self._last_evaluation_signature = signature
                except (OSError, ValueError):
                    logging.getLogger(__name__).exception('Private evaluation report will retry')
        # Capture genuine live states without depending on someone opening the website.
        # Yesterday's NHL game day can still be live after midnight UTC.
        for game_day in (today - timedelta(days=1), today):
            try:
                if any(game['gameState'] in ('LIVE', 'CRIT') for game in self.predictor.scoreboard(game_day)):
                    self.predictor.live_predictions(game_day, forecasts_ready=False)
            except (RuntimeError, ValueError):
                logging.getLogger(__name__).exception('Prospective live evaluation capture will retry')

    def start_worker(self):
        if self.fixed_pair.enabled:
            worker = threading.Thread(target=self.fixed_pair.cycle, args=(self._worker_stop,), name='nhl-fixed-pair', daemon=True)
            self._worker_threads['fixed-pair'] = worker
            worker.start()
        def inputs():
            self.input_status = self.predictor.collect_pregame_inputs()
            self._inputs_error = bool(self.input_status.get('failed_game_ids'))
            from nhl_starter_model import refresh_current
            self.input_status['starter_statistics'] = refresh_current(self.goals.root/'starters')
        def run(name, cycle):
            while not self._worker_stop.is_set():
                try:
                    cycle()
                except Exception as exc:
                    logging.getLogger(__name__).warning('%s cycle retry: %s', name, exc)
                    if name == 'results':
                        self.learning_status = {
                            'state': 'waiting', 'message': str(exc)[:220],
                            'updated_at': datetime.now(timezone.utc).isoformat(),
                        }
                    elif name == 'inputs':
                        self._inputs_error = True
                        self.input_status = {'state': 'waiting', 'message': str(exc)[:220]}
                finally:
                    if name == 'inputs':
                        self._inputs_checked = time.monotonic()
                self._worker_stop.wait(LIVE_CACHE_SECONDS)
        for name, cycle in (('capture', self.capture_cycle), ('results', lambda: self.daily_cycle(capture=False)),
                            ('inputs', inputs)):
            worker = threading.Thread(target=run, args=(name, cycle), name=f'nhl-{name}', daemon=True)
            self._worker_threads[name] = worker
            worker.start()
        from catchup import CatchUp
        if getattr(self, 'catchup', None) is None:
            self.catchup = CatchUp(self, PROJECT_DIR / 'data' / 'operations')
        worker = threading.Thread(target=self.catchup.loop, args=(self._worker_stop,), name='nhl-catchup', daemon=True)
        self._worker_threads['catchup'] = worker
        worker.start()
        for name, target in (('sports', self.sports.daily_cycle), ('goals', self.goals.cycle),
                             ('goals-other', lambda stop: self.goals.cycle(stop, other_sports=True)),
                             ('goals-training', self.goals.training_cycle)):
            worker = threading.Thread(target=target, args=(self._worker_stop,), name=name, daemon=True)
            self._worker_threads[name] = worker
            worker.start()

    def operational_status(self):
        now = time.monotonic()
        issues = []
        if 'fixed-pair' in self._worker_threads:
            if not self._worker_threads['fixed-pair'].is_alive():
                issues.append('fixed_pair_worker_stopped')
            if self.fixed_pair.checked is None or now-self.fixed_pair.checked > 300:
                issues.append('fixed_pair_check_overdue')
            if self.fixed_pair.error:
                issues.append('fixed_pair_failed')
        for name in ('capture', 'results', 'inputs', 'sports', 'goals', 'goals-other', 'goals-training'):
            worker = self._worker_threads.get(name)
            if worker is None or not worker.is_alive():
                issues.append(f'{name}_worker_stopped')
        for name, checked in (('capture', self._capture_checked), ('results', self._results_checked),
                              ('inputs', self._inputs_checked)):
            if checked is None or now - checked > 300:
                issues.append(f'{name}_check_overdue')
        if self.goals._cycle_checked is None or now - self.goals._cycle_checked > 300:
            issues.append('goals_check_overdue')
        if self.goals._cycle_error:
            issues.append('goals_cycle_failed')
        if self.goals._training_checked is None or now - self.goals._training_checked > 300:
            issues.append('goals_training_check_overdue')
        if self.goals._training_error:
            issues.append('goals_training_failed')
        exact=getattr(self.goals,'_exact',None)
        qualification = (exact.qualification_status() if exact is not None else
                         {'qualified_model_active':False, 'model_state':'not_started',
                          'model_error':'Exact-score model checks have not started.'})
        if exact is not None:
            if not exact.checked or now-exact.checked>300:
                issues.append('exact_telemetry_overdue')
            elif exact.status.get('state')=='failed':
                issues.append('exact_telemetry_failed')
        if qualification['model_state']=='invalid_forecasts_withheld':
            issues.append('exact_model_invalid')
        expected = {str(current_game_day()), str(current_game_day() + timedelta(days=1))}
        if self._results_error:
            issues.append('results_feed_unavailable')
        if self._inputs_error:
            issues.append('pregame_inputs_unavailable')
        if set(self._capture_status) != expected:
            issues.append('schedule_check_overdue')
        for day, coverage in self._capture_status.items():
            if coverage.get('error'):
                issues.append(f'schedule_unavailable:{day}')
            elif coverage['missing_game_ids']:
                issues.append(f'missing_pregame_picks:{day}')
            elif coverage.get('schedule_stale'):
                issues.append(f'schedule_feed_stale:{day}')
        score_status = [{'sport': sport, 'competition': competition,
                         'status': 'failed' if value['error'] else 'overdue' if now - value['checked'] > 300 else 'ok'}
                        for (sport, competition), value in self.goals._capture_status.copy().items()]
        return {'status': 'degraded' if issues else 'ok', 'issues': issues, 'goal_competitions': score_status,
                'nhl_goal_error': self.goals._cycle_error,
                'nhl_training_error': self.goals._training_error,
                'fixed_pair_error': self.fixed_pair.error,
                'exact_telemetry':exact.status if exact is not None else {'state':'not_started'},
                'exact_forecasts':{**qualification,
                    'note':'Healthy service status does not imply that an exact-score model or fixture has passed its forecast gate.'},
                'model_data_age_days': (current_game_day() - self.predictor.data_cutoff).days}

    def server_close(self):
        self._worker_stop.set()
        self._mail_pool.shutdown(wait=False, cancel_futures=True)
        super().server_close()

    def prediction_scores(self):
        """Resolve finished frozen picks, then return daily success/failure points."""
        now = time.monotonic()
        with self._score_lock:
            if self._score_cache[1] and now - self._score_cache[0] < LIVE_CACHE_SECONDS:
                return self._score_cache[1]
            rows = auth.prediction_history(500)
            today = current_game_day().isoformat()
            dates = sorted({row['game_date'] for row in rows
                            if not row['actual_winner'] and row['game_date'] <= today}, reverse=True)
            # ponytail: reconcile 30 recent prediction days; a background queue can replace
            # this cap if the service begins storing years of unresolved picks.
            for game_date in dates[:30]:
                try:
                    games = self.predictor.scoreboard(date.fromisoformat(game_date))
                except RuntimeError:
                    continue
                for game in games:
                    if game['gameState'] not in FINAL_STATES:
                        continue
                    away, home = game['awayTeam'], game['homeTeam']
                    actual = final_game_winner(game)
                    if actual is None:
                        continue
                    auth.finalize_prediction(game['id'], actual)
            payload = auth.prediction_scoreboard(through_date=today)
            payload['scope'] = 'All recorded model versions'
            digest = getattr(self.predictor, 'model_sha256', None)
            if digest:
                payload['current_model'] = {'model_sha256': digest,
                    **auth.prediction_scoreboard(through_date=today, model_sha256=digest)['total']}
            self._score_cache = (now, payload)
            return payload

    def _learn(self, expected_game_ids):
        """Refresh official results, retrain, validate, then atomically promote the bundle."""
        old = self.predictor
        try:
            data_parent = PROJECT_DIR / 'data' / 'releases'
            data_parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='iceedge-learning-', dir=data_parent) as directory:
                staging = Path(directory)
                season = current_season()
                update(season, season, staging, old.data_dir)
                game, teams, goalies, _ = load_and_clean(staging)
                downloaded_ids = set(game['game_id'].astype(int))
                if not set(expected_game_ids).issubset(downloaded_ids):
                    raise RuntimeError('Waiting for the complete final-day statistics; retrying soon.')
                if not old.game_ids.issubset(downloaded_ids):
                    raise RuntimeError('Refresh dropped historical games; keeping the current model.')
                learned = sorted(set(expected_game_ids) - old.game_ids)
                allowed_ids = old.game_ids | set(expected_game_ids)
                game = game[game['game_id'].isin(allowed_ids)].copy()
                teams = teams[teams['game_id'].isin(allowed_ids)].copy()
                goalies = goalies[goalies['game_id'].isin(allowed_ids)].copy()
                for frame, name in ((game, 'game.csv'), (teams, 'game_teams_stats.csv'),
                                    (goalies, 'game_goalie_stats.csv')):
                    atomic_csv(frame, staging / name)
                metadata = json.loads((staging / 'metadata.json').read_text())
                metadata['data_cutoff'] = str(game['date_time_GMT'].max())
                atomic_json(metadata, staging / 'metadata.json')
                featured_teams = build_team_features(game, teams)
                featured_goalies = build_goalie_features(game, goalies)
                dataset = assemble_dataset(game, featured_teams, featured_goalies)
                staging_model = staging / 'nhl_model_final.joblib'
                incumbent = verified_model_bundle(old.model_path)[0]
                train_and_evaluate(dataset, staging_model, incumbent=incumbent)
                candidate = Predictor(staging, staging_model)
                if candidate.game_count <= old.game_count:
                    raise RuntimeError('Refreshed data did not add a completed game; keeping the current model.')
                candidate_bundle = verified_model_bundle(staging_model)[0]
                quality = promotion_quality(dataset, candidate_bundle, incumbent)
                if quality['accepted']:
                    quality['recent'] = recent_quality(dataset, candidate_bundle, incumbent)
                    quality['accepted'] = bool(quality['recent']['accepted'])
                atomic_json(quality, staging / 'promotion.json')
                record_learning(quality, learned, candidate.game_count, str(game['date_time_GMT'].max())[:10])
                if not quality['accepted']:
                    review = data_parent / f'rejected-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}'
                    os.replace(staging, review)
                    raise RuntimeError('The updated model was not better on recent games, so the current model was kept.')

                # A single manifest swap activates matching data and model together.
                release = data_parent / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"
                os.replace(staging, release)
                candidate.data_dir = release
                candidate.model_path = release / staging_model.name
                atomic_json({
                    'data_dir': str(release.relative_to(PROJECT_DIR)),
                    'model': str(candidate.model_path.relative_to(PROJECT_DIR)),
                    'previous_data_dir': str(old.data_dir.relative_to(PROJECT_DIR)),
                    'previous_model': str(old.model_path.relative_to(PROJECT_DIR)),
                }, PROJECT_DIR / 'data' / 'active_model.json')
                self.predictor = candidate
                prune_releases(data_parent, keep={release, old.data_dir})
                self._prepared_dates.clear()
                self._refresh_after_learning = True
                self._score_cache = (0.0, None)
                self.learning_status = {
                    'state': 'ready',
                    'message': (f'Learned {len(learned)} new final game(s); model now includes '
                                f'{self.predictor.game_count:,} completed games.'),
                    'updated_at': datetime.now(timezone.utc).isoformat(),
                }
        except Exception as exc:  # background job must preserve the last verified model
            logging.getLogger(__name__).warning('Daily learning retry: %s', exc)
            self.learning_status = {
                'state': 'waiting', 'message': str(exc)[:220],
                'updated_at': datetime.now(timezone.utc).isoformat(),
            }
        finally:
            with self._learning_lock:
                self._learning_running = False


class AppHandler(BaseHTTPRequestHandler):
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
        return sport_return_destination(unquote(self._cookies().get('ie_sport_return', ''))) or '/'

    def _sport_return_cookie(self, target):
        secure = self._base_url().startswith('https://')
        return (f'ie_sport_return={quote(target, safe="")}; Path=/; Max-Age=600; HttpOnly; '
                f'SameSite={"None; Secure" if secure else "Lax"}')

    @staticmethod
    def _session_cookie(token, secure=False):
        return (f'{SESSION_COOKIE}={token}; Path=/; Max-Age={30 * 86400}; HttpOnly; '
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
            # Team badges are static images (about 2 per match card); they get their own, larger bucket so normal
            # browsing does not exhaust the 120/min API budget.
            badge = self.command == 'GET' and urlparse(self.path).path.endswith('/badge')
            if (self.server.rate_limited('badge:' + address, limit=BADGE_RATE_LIMIT) if badge
                    else self.server.rate_limited(address)):
                self._json(429, {'error': 'Too many requests. Try again in one minute.'})
                return False
        return True

    def do_GET(self):
        if not self._request_allowed():
            return
        parsed = urlparse(self.path)
        try:
            if parsed.path == '/health':
                self._json(200, {'status': 'ok'})
            elif parsed.path == '/ready':
                operations = self.server.operational_status()
                try:
                    ready = trained_probability(0, 0, 1, 1200) is not None
                    with auth._db() as connection:
                        connection.execute('SELECT 1 FROM users LIMIT 1').fetchone()
                    ready = ready and self.server.predictor.game_count > 0 and operations['status'] == 'ok'
                except Exception:
                    ready = False
                self._json(200 if ready else 503, {**operations, 'status': 'ok' if ready else 'unavailable'})
            elif parsed.path in PAGE_ROUTES:
                if not self._user():
                    target = sport_return_destination(self.path)
                    if target:
                        self._redirect('/login?next=' + quote(target, safe=''), (self._sport_return_cookie(target),))
                    else:
                        self._redirect('/login')
                else:
                    query = parse_qs(parsed.query)
                    sport, competition = query.get('sport', ['nhl'])[0], query.get('competition', [None])[0]
                    from sports import RETIRED_SPORTS
                    if sport in RETIRED_SPORTS:  # rugby and table tennis were removed (2026-11-19); old links go home
                        self._redirect('/')
                        return
                    if sport not in SPORTS or (competition not in (None, 'auto') and competition not in dict(SPORTS[sport]['competitions'])):
                        # Mistyped or outdated links open the sport's home instead of a raw error (deep QA 2026-12-11).
                        self._redirect('/' if sport not in SPORTS or sport == 'nhl' else f'{parsed.path}?sport={sport}')
                        return
                    if parsed.path == '/' and sport != 'nhl':  # these sports have no Dashboard page (2026-11-24)
                        self._redirect('/live?' + parsed.query)
                        return
                    automatic = sport != 'nhl' and competition in (None, 'auto')
                    current = self.server.sports.current(sport) if automatic else None
                    if automatic:
                        competition = current['competition']
                    self._send_bytes(200, render_page(parsed.path, sport, competition, automatic, current).encode('utf-8'), 'text/html; charset=utf-8')
            elif parsed.path == '/login':
                # Preserve provider/linking errors even for an already signed-in customer.
                query = parse_qs(parsed.query)
                target = sport_return_destination(query.get('next', [''])[0])
                destination = '/verify-email' if query.get('next') == ['/verify-email'] else target or self._sport_return()
                if self._user() and 'error' not in query:
                    self._redirect(destination)
                elif target:
                    self._send_bytes(200, (WEB_DIR / 'login.html').read_bytes(), 'text/html; charset=utf-8', [('Set-Cookie', self._sport_return_cookie(target))])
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
                    return
                self._json(200, {**user, **auth.email_verification_status(user['id']),
                    'verification_available': auth.mail_settings(self._base_url()) is not None})
            elif parsed.path in ('/sports.css', '/sport-ui.js', '/sport-app.js', '/sport-video.js', '/sport-motion.js', '/football-motion.js', '/football-3d.mjs', '/sport-3d.mjs', '/football-human.mjs', '/football-state.mjs', '/football-story.css', '/vendor/three.module.min.js', '/vendor/three.core.min.js', '/vendor/GLTFLoader.js', '/vendor/BufferGeometryUtils.js', '/vendor/SkeletonUtils.js'):
                self._asset(parsed.path[1:], 'text/css; charset=utf-8' if parsed.path.endswith('.css') else 'text/javascript; charset=utf-8')
            elif parsed.path in {f'/sport-films/{sport}.{suffix}' for sport in SPORT_FILMS for suffix in ('mp4', 'jpg')}:
                if not (WEB_DIR / parsed.path[1:]).is_file():
                    self._json(404, {'error': 'Video asset unavailable.'})
                elif parsed.path.endswith('.mp4'):
                    self._video(parsed.path[1:])
                else:
                    self._asset(parsed.path[1:], 'image/jpeg')
            elif parsed.path in ('/football-assets/athlete.glb', '/football-assets/hair.glb'):
                self._asset(parsed.path[1:], 'model/gltf-binary')
            elif parsed.path in {f'/football-assets/athlete-texture-{i}.png' for i in range(7)}:
                self._asset(parsed.path[1:], 'image/png')
            elif parsed.path in ('/football-assets/turf-color.jpg', '/football-assets/turf-normal.jpg', '/football-assets/turf-roughness.jpg'):
                self._asset(parsed.path[1:], 'image/jpeg')
            elif parsed.path == '/football-assets/LICENSE.txt':
                self._asset(parsed.path[1:], 'text/plain; charset=utf-8')
            elif parsed.path == '/vendor/three-LICENSE.txt':
                self._asset('vendor/three-LICENSE.txt', 'text/plain; charset=utf-8')
            elif parsed.path == '/sport-art/football-opponents-v2.png':
                self._asset('sport-art/football-opponents-v2.png', 'image/png')
            elif parsed.path in {f'/sport-art/{sport}-{kind}-v1.png' for sport in SPORTS if sport != 'nhl' for kind in ('athlete', 'stadium')}:
                self._asset(parsed.path[1:], 'image/png')
            elif (parsed.path in {f'/sport-art/{sport}-{kind}-v1.webp' for sport in SPORTS if sport != 'nhl' for kind in ('athlete', 'stadium')}
                    and (WEB_DIR / parsed.path[1:]).is_file()):
                self._asset(parsed.path[1:], 'image/webp')
            elif parsed.path in {f'/sport-icons/{sport}.svg' for sport in SPORTS}:
                self._asset(parsed.path[1:], 'image/svg+xml')
            elif parsed.path.startswith('/api/sports/'):
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                parts = parsed.path.strip('/').split('/')
                if len(parts) == 4 and parts[-1] == 'current' and not parsed.query:
                    self._json(200, self.server.sports.current(parts[2]))
                    return
                if len(parts) != 5:
                    raise ValueError('Invalid sports endpoint.')
                _, _, sport, competition, action = parts
                if action == 'status':
                    self.server.sports.prepare(sport, competition)
                result = self.server.sports.request(sport, competition, action, parse_qs(parsed.query, keep_blank_values=True))
                if action == 'badge':
                    self._send_bytes(200, result[0], result[1], cache='private, max-age=86400')
                else:
                    self._json(200, result)
            elif parsed.path == '/fixed-goals.js':
                self._asset('fixed-goals.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/goal-app.js':
                self._asset('goal-app.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/api/goals':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if any(len(values) != 1 for values in query.values()):
                    raise ValueError('Duplicate score request parameter.')
                sport, competition = query.get('sport', ['nhl'])[0], query.get('competition', [None])[0]
                _, competition = selection(sport, competition)
                action = query.get('action', ['status'])[0]
                allowed = {'status': set(), 'performance': set(), 'board': {'date'}}
                if action == 'performance' and 'date' in query:
                    allowed['performance'] = {'date'}
                if action not in allowed or set(query) - {'sport', 'competition', 'action'} != allowed[action]:
                    raise ValueError('Invalid score request parameters.')
                if sport == 'nhl' and self.server.fixed_pair.enabled:
                    day = query.get('date', [str(current_game_day())])[0]
                    date.fromisoformat(day)
                    from nhl_five_hour import progress as frozen_progress
                    games, stale = self.server.predictor.fixtures_with_freshness(day)
                    import nhl_goal_tolerance
                    fixed = self.server.fixed_pair.progress(day)
                    if fixed:
                        fixed['within_one'] = nhl_goal_tolerance.progress(self.server.goals, fixed['release'])
                        import nhl_goal_rule
                        fixed['user_rule'] = nhl_goal_rule.performance(self.server.goals, fixed['release'], day)
                    result = {'fixed_pair': fixed, 'games': games,
                              'feed_stale': stale, 'five_hour_trial': frozen_progress(self.server.goals),
                              'refresh_seconds': 15}
                elif action == 'status':
                    result = self.server.goals.status(sport, competition)
                elif action == 'performance':
                    result = self.server.goals.performance(sport, competition, query.get('date', [None])[0])
                    import score_tolerance
                    result['within_tolerance'] = score_tolerance.progress(self.server.goals.ledger, sport, competition)
                elif action == 'board':
                    result = self.server.goals.board(sport, competition, query['date'][0])
                self._json(200, result)
            elif parsed.path == '/api/model-info':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                bundle, digest = verified_model_bundle(self.server.predictor.model_path)
                comparison = bundle.get('comparison') or {}
                self._json(200, {'name': 'NHL', 'source': 'Official NHL API',
                    'data_cutoff': self.server.predictor.data_cutoff.isoformat(),
                    'completed_games': self.server.predictor.game_count,
                    'input_collection': self.server.input_status,
                    'goal_probability_validation': self.server.goals.probability_status,
                    'selected_goal_model': self.server.fixed_pair.progress() if self.server.fixed_pair.enabled else None,
                    'starter_validation': self.server.goals.starter_status,
                    'goalie_features': 'Last known starter history; upcoming starter confirmation is not established.',
                    'data_quality': self.server.predictor.data_quality_status,
                    'learning': {**self.server.learning_status, 'history': learning_history(),
                                 'catchup': (self.server.catchup.history(5)
                                             if getattr(self.server, 'catchup', None) else [])},
                    'live_record': (lambda board: board.get('total') if isinstance(board, dict) else None)(self.server.prediction_scores()),
                    'model': {'name': bundle['model_name'], 'version': digest,
                        'trained_games': bundle.get('training_games') or (int(bundle['scaler'].n_samples_seen_) if bundle.get('scaler') else None),
                        'trained_through': bundle.get('trained_through'), 'target': 'Regular-season home-team win, including overtime and shootouts',
                        'features': bundle['feat_cols'], 'comparison': bundle.get('comparison'), 'report': {'test_accuracy': bundle['test_metrics']['accuracy'],
                            'test_log_loss': bundle['test_metrics']['log_loss'], 'test_season': bundle['test_season'],
                            'test_games': comparison.get('test_games'),
                            'baseline_accuracy': comparison.get('baseline_test', {}).get('accuracy'),
                            'note': 'Historical evaluation of the selected configuration; not prospective accuracy.'}}})
            elif parsed.path == '/app.css':
                self._asset('app.css', 'text/css; charset=utf-8')
            elif parsed.path == '/app.js':
                self._asset('app.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/login.js':
                self._asset('login.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/motion.js':
                self._asset('motion.js', 'text/javascript; charset=utf-8')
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
                                 for team in self.server.predictor.active_teams}:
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
                    return
                state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
                try:
                    location, config = auth.authorization_url(
                        provider, self._base_url(), state, nonce)
                    auth.create_oauth_flow(provider, state, nonce, linking_token)
                except auth.AuthError as exc:
                    self._redirect(f'/login?error={quote(str(exc))}')
                    return
                secure = config['redirect_uri'].startswith('https://')
                same_site = 'None' if provider == 'apple' else 'Lax'
                cookie = (f'{OAUTH_COOKIE}={provider}.{state}.{nonce}; Path=/; Max-Age=600; '
                          f'HttpOnly; SameSite={same_site}{"; Secure" if secure else ""}')
                self._redirect(location, (cookie,))
            elif parsed.path == '/api/auth/google/callback':
                query = parse_qs(parsed.query)
                self._oauth_callback('google', query)
            elif parsed.path == '/api/status':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                predictor = self.server.predictor
                self._json(200, {
                    'data_cutoff': predictor.data_cutoff.isoformat(),
                    'refreshed_at': predictor.refreshed_at,
                    'data_source': 'Official NHL API',
                    'game_day': current_game_day().isoformat(),
                    'game_day_timezone': 'America/New_York',
                    'team_count': len(predictor.active_teams),
                    'teams': predictor.active_teams,
                    'archive_seasons': predictor.archive_seasons(),
                })
            elif parsed.path == '/api/schedule':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'date'} or len(query['date']) != 1:
                    raise ValueError('Exactly one date parameter is required.')
                self._json(200, {'games': self.server.predictor.fixtures(query['date'][0])})
            elif parsed.path in ('/api/live', '/api/estimates'):
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'date'} or len(query['date']) != 1:
                    raise ValueError('Exactly one date parameter is required.')
                game_date = date.fromisoformat(query['date'][0])
                today = current_game_day()
                earliest = (date.fromisoformat(auth.PERFORMANCE_START_DATE) if parsed.path == '/api/estimates'
                            else today - timedelta(days=30))
                if game_date > today or game_date < earliest:
                    raise ValueError(f'Choose a game day from {earliest} through {today}.')
                forecasts_ready, forecast_message = True, ''
                if parsed.path == '/api/estimates' and game_date == today:
                    try:
                        forecast_message = self.server.require_forecast_ready(game_date.isoformat())
                    except (RuntimeError, ValueError) as exc:
                        forecast_message = f'Learning check delayed. Using the last verified model: {exc}'
                games = (self.server.predictor.live_predictions(game_date, forecasts_ready)
                         if parsed.path == '/api/estimates' else self.server.predictor.fixtures(game_date, live=True))
                predictor = self.server.predictor
                feed_entries = ([getattr(predictor, '_live_cache', {}).get((game_date.isoformat(), forecasts_ready)),
                                 getattr(predictor, '_scores_cache', {}).get(game_date.isoformat())]
                                if parsed.path == '/api/estimates' else
                                [getattr(predictor, '_fixture_cache', {}).get((game_date.isoformat(), True))])
                age = max((time.monotonic() - entry[0] for entry in feed_entries if entry), default=0)
                self._json(200, {
                    'games': games,
                    'forecast_message': forecast_message,
                    **({'coverage': predictor.prediction_coverage(game_date, games)}
                       if parsed.path == '/api/estimates' else {}),
                    'data_cutoff': self.server.predictor.data_cutoff.isoformat(),
                    'refreshed_at': self.server.predictor.refreshed_at,
                    'polled_at': datetime.now(timezone.utc).isoformat(),
                    'refresh_seconds': LIVE_CACHE_SECONDS,
                    'data_age_seconds': round(age, 1),
                    'feed_stale': age >= LIVE_CACHE_SECONDS,
                    **({'prediction_scores': self.server.prediction_scores()}
                       if parsed.path == '/api/estimates' else {}),
                })
            elif parsed.path == '/api/predictions':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                self._json(200, self.server.prediction_scores())
            elif parsed.path == '/api/archive':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'season'} or len(query['season']) != 1:
                    raise ValueError('Exactly one NHL archive season is required.')
                self._json(200, recorded_predictions(self.server.predictor.game_archive(query['season'][0])))
            elif parsed.path == '/api/history':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'team'} or len(query['team']) != 1:
                    raise ValueError('Exactly one team parameter is required.')
                self._json(200, recorded_predictions(self.server.predictor.team_history(query['team'][0])))
            elif parsed.path == '/api/nhl/standings':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                if parsed.query:
                    raise ValueError('Standings take no parameters.')
                if getattr(self.server, 'nhl_standings', None) is None:
                    from nhl_game_centre import Standings
                    self.server.nhl_standings = Standings()
                self._json(200, self.server.nhl_standings.get(current_game_day().isoformat()))
            elif parsed.path == '/api/nhl/game-centre':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'game'} or len(query['game']) != 1:
                    raise ValueError('Exactly one game parameter is required.')
                if getattr(self.server, 'game_centre', None) is None:
                    from nhl_game_centre import GameCentre
                    self.server.game_centre = GameCentre()
                self._json(200, self.server.game_centre.get(query['game'][0]))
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
                    self._json(200, admin.summary(self.server))
            else:
                self._json(404, {'error': 'Not found.'})
        except (RuntimeError, ValueError) as exc:
            self._json(400, {'error': friendly_feed_error(exc)})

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
                if not isinstance(payload, dict) or set(payload) != {'email', 'password'}:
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
                    token, self._base_url().startswith('https://'))), ('Set-Cookie', self._clear_cookie('ie_sport_return'))])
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
        if path.startswith('/api/sports/'):
            try:
                parts = path.strip('/').split('/')
                if len(parts) != 5 or parts[-1] != 'predict':
                    raise ValueError('Invalid sports endpoint.')
                payload = self._read_json()
                if not isinstance(payload, dict) or set(payload) != {'home', 'away', 'game_date'} or not all(isinstance(value, str) for value in payload.values()):
                    raise ValueError('Choose two participants and a match date.')
                self._json(200, self.server.sports.predict(parts[2], parts[3], payload['home'], payload['away'], payload['game_date']))
            except (ValueError, RuntimeError) as exc:
                self._json(400, {'error': str(exc)})
            return
        if path != '/api/predict':
            self._json(404, {'error': 'Not found.'})
            return
        try:
            payload = self._read_json()
            required = {'home', 'away', 'game_date'}
            if not isinstance(payload, dict) or set(payload) != required:
                raise ValueError('Only home, away and game_date are accepted.')
            message = self.server.require_forecast_ready(payload['game_date'])
            result = self.server.predictor.predict(payload['home'], payload['away'], payload['game_date'])
            self._json(200, {**result, 'forecast_message': message})
        except (json.JSONDecodeError, RuntimeError, TypeError, ValueError) as exc:
            self._json(400, {'error': friendly_feed_error(exc)})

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


def configured_predictor(data_dir=None, model_path=None):
    manifest = PROJECT_DIR / 'data' / 'active_model.json'
    if data_dir is None and model_path is None and manifest.is_file():
        release = json.loads(manifest.read_text(encoding='utf-8'))
        try:
            return Predictor(PROJECT_DIR / release['data_dir'], PROJECT_DIR / release['model'])
        except (RuntimeError, ValueError, OSError):
            return Predictor(PROJECT_DIR / release['previous_data_dir'],
                             PROJECT_DIR / release['previous_model'])
    return Predictor(data_dir or PROJECT_DIR / 'data' / 'processed',
                     model_path or PROJECT_DIR / 'nhl_model_final.joblib')


def prospective_database():
    """SQLite path for the private prospective report; with Postgres, a fresh private SQLite export."""
    if not db_backend.using_postgres():
        return auth.DB_PATH
    target = PROJECT_DIR / 'data' / 'operations' / 'accounts-export.sqlite3'
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.unlink(missing_ok=True)
    return db_backend.export_to_sqlite(target)


def configure_environment():
    load_environment(PROJECT_DIR / '.env')
    auth.DB_PATH = Path(os.getenv('ICEEDGE_DB', PROJECT_DIR / 'data' / 'iceedge.sqlite3'))
    origin = os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/')
    if origin:
        parsed = urlparse(origin)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError('ICEEDGE_PUBLIC_ORIGIN must be an HTTPS origin without a path.')
    if auth.production_mode() and not origin:
        raise ValueError('ICEEDGE_ENV=production needs ICEEDGE_PUBLIC_ORIGIN (https://...) for secure cookies.')
    auth.bootstrap_admin()


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1', choices=['127.0.0.1', 'localhost'])
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--model', type=Path)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('--port must be between 1024 and 65535')
    return args


if __name__ == '__main__':
    from production import SERVER_OPTIONS, create_application
    from waitress import serve
    args = parse_args()
    logging.basicConfig(level=logging.INFO)
    import sys
    from catchup import keep_awake_enabled
    if keep_awake_enabled() and sys.platform == 'darwin' and Path('/usr/bin/caffeinate').is_file():
        # Opt-in only (ICEEDGE_KEEP_AWAKE=1). By default the Mac may sleep; catchup.py redoes missed
        # work on wake and marks games that started while asleep as missed (never back-filled).
        import subprocess
        subprocess.Popen(['/usr/bin/caffeinate', '-is', '-w', str(os.getpid())],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        serve(create_application(data_dir=args.data_dir, model_path=args.model, port=args.port),
              **{**SERVER_OPTIONS, 'host': args.host, 'port': args.port})
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise SystemExit(f'Port {args.port} is already in use. Open the existing server or stop it before restarting.') from None
        raise
