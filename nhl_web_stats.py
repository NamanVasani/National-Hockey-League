"""Per-game NHL team and goalie statistics rebuilt from the official game-centre feed (api-web.nhle.com).

Why: since ~17 Dec 2026 every per-game query to the statistics API (api.nhle.com/stats/rest/en/team/summary,
goalie/summary, goalie/savesByStrength, ...) is rejected with HTTP 400 "Unsupported request (SEASON)",
"(GAME_TYPE)", "(GAME_DATE)" or "(MISSING_RANGE)" for every season and filter shape. The same numbers are still
published per game in the official boxscore and right-rail feeds, so this module rebuilds the statistics-API rows
(same field names, same units, same rounding) that update_data.parse_season, nhl_goal_history and
nhl_starter_model already consume. Downstream code and pinned models therefore see identical inputs.

One small, derived record per completed game is cached under data/nhl_web_stats/<season>/ (final games never
change), so a daily refresh only downloads the newly finished games.
"""
import json
import math
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from update_data import (PROJECT_DIR, WEB_API_BASE, atomic_json, fetch_json, fetch_season_games,
                         validate_season)

CACHE_DIR = PROJECT_DIR / 'data' / 'nhl_web_stats'
SOURCE = 'https://api-web.nhle.com/v1/gamecenter/{id}/boxscore + right-rail'
RECORD_VERSION = 3
FINAL_STATE_IDS = {6, 7}   # FINAL, OFF (api-web states mapped to statistics-API ids)
OFFICIAL_STATE = 'OFF'     # only fully official games are cached
WORKERS = 8
MEMO_SECONDS = 600
_memo, _memo_lock = {}, threading.Lock()


def _truncate(value, places):
    """The statistics API truncates (does not round) its percentages, e.g. 23/41 -> 0.560975."""
    if value is None:
        return None
    factor = 10 ** places
    return math.floor(value * factor + 1e-9) / factor


def _ratio(done, total, places=6):
    return _truncate(done / total, places) if total else None


def _pair(text, name):
    match = re.fullmatch(r'(\d+)/(\d+)', str(text))
    if not match:
        raise RuntimeError(f'NHL game feed has an invalid {name} value: {text!r}')
    return int(match.group(1)), int(match.group(2))


def _seconds(clock):
    match = re.fullmatch(r'(\d+):(\d{2})', str(clock))
    if not match:
        raise RuntimeError(f'NHL game feed has an invalid ice time: {clock!r}')
    return int(match.group(1)) * 60 + int(match.group(2))


def _names(value):
    return (value or {}).get('default') if isinstance(value, dict) else None


def _plain(text):
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')


def build_record(boxscore, right_rail, full_names):
    """Reduce one game's boxscore + right-rail to the fields the statistics reports provided."""
    game_id = boxscore.get('id')
    if boxscore.get('gameType') != 2 or boxscore.get('gameState') not in ('OFF', 'FINAL'):
        raise RuntimeError(f'{game_id}: game is not a completed regular-season game')
    outcome = (boxscore.get('gameOutcome') or {}).get('lastPeriodType')
    if outcome not in ('REG', 'OT', 'SO'):
        raise RuntimeError(f'{game_id}: game outcome is missing')
    stats = {item.get('category'): item for item in (right_rail.get('teamGameStats') or [])}
    needed = ('sog', 'faceoffWins', 'powerPlay', 'pim', 'hits', 'blockedShots', 'giveaways', 'takeaways')
    if any(name not in stats for name in needed):
        raise RuntimeError(f'{game_id}: team game statistics are not published yet')
    record = {'version': RECORD_VERSION, 'gameId': int(game_id), 'season': int(boxscore['season']),
              'gameDate': str(boxscore['gameDate']), 'state': boxscore['gameState'], 'outcome': outcome,
              'teams': {}, 'goalies': []}
    for side, key in (('home', 'homeTeam'), ('away', 'awayTeam')):
        team = boxscore[key]
        value = lambda name: stats[name][side + 'Value']  # noqa: E731
        players = (boxscore.get('playerByGameStats') or {}).get(key) or {}
        skaters = list(players.get('forwards') or []) + list(players.get('defense') or [])
        goalies = list(players.get('goalies') or [])
        if not skaters or not goalies:
            raise RuntimeError(f'{game_id}: player statistics are not published yet')
        faceoffs = _pair(value('faceoffWins'), 'faceoff')
        power_play = _pair(value('powerPlay'), 'power-play')
        record['teams'][side] = {
            'id': int(team['id']), 'abbrev': str(team['abbrev']),
            'name': f"{_names(team.get('placeName'))} {_names(team.get('commonName'))}",
            'score': int(team['score']), 'sog': int(team['sog']),
            'faceoffWins': faceoffs[0], 'faceoffs': faceoffs[1],
            'ppGoals': power_play[0], 'ppOpportunities': power_play[1],
            **{name: int(value(name)) for name in ('hits', 'blockedShots', 'takeaways')},
            # The statistics API summed giveaways and penalty minutes over players; the right-rail team totals
            # differ (they add team giveaways), so use the same player sums.
            'giveaways': sum(int(player.get('giveaways') or 0) for player in skaters),
            # Player sums include misconducts but miss bench minors; the right-rail total is the reverse.
            'pim': max(int(value('pim')), sum(int(player.get('pim') or 0) for player in skaters + goalies))}
        if int(value('sog')) != record['teams'][side]['sog']:
            raise RuntimeError(f'{game_id}: boxscore and right-rail shots disagree')
        for goalie in goalies:
            seconds = _seconds(goalie.get('toi', '00:00'))
            if seconds <= 0:
                continue  # dressed backup who did not play: the statistics API never listed these
            player = int(goalie['playerId'])
            ev, pp, sh = (_pair(goalie[name], name) for name in
                          ('evenStrengthShotsAgainst', 'powerPlayShotsAgainst', 'shorthandedShotsAgainst'))
            record['goalies'].append({
                'playerId': player, 'side': side, 'name': full_names(player),
                'starter': bool(goalie.get('starter')), 'timeOnIce': seconds,
                'decision': goalie.get('decision'), 'pim': int(goalie.get('pim') or 0),
                'evSaves': ev[0], 'evShotsAgainst': ev[1], 'ppSaves': pp[0], 'ppShotsAgainst': pp[1],
                'shSaves': sh[0], 'shShotsAgainst': sh[1],
                'saves': int(goalie['saves']), 'shotsAgainst': int(goalie['shotsAgainst']),
                'goalsAgainst': int(goalie['goalsAgainst'])})
    for side in ('home', 'away'):
        starters = [g for g in record['goalies'] if g['side'] == side and g['starter']]
        if len(starters) != 1:
            raise RuntimeError(f'{game_id}: exactly one starting goalie per team is required')
    return record


class _Names:
    """Full goalie names (the boxscore only prints 'Y. Askarov'); cached per player."""

    def __init__(self, path, timeout):
        self.path, self.timeout, self.lock = Path(path), timeout, threading.Lock()
        try:
            self.names = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.names = {}
        self.changed = False

    def __call__(self, player):
        key = str(player)
        with self.lock:
            if key in self.names:
                return self.names[key]
        landing = fetch_json(f'{WEB_API_BASE}/player/{int(player)}/landing', self.timeout)
        first, last = _names(landing.get('firstName')), _names(landing.get('lastName'))
        if not first or not last:
            raise RuntimeError(f'NHL player feed has no name for {player}')
        with self.lock:
            # The statistics API printed names without accents ('Merilainen', not 'Meriläinen').
            first, last = _plain(first), _plain(last)
            self.names[key] = [f'{first} {last}', last]
            self.changed = True
            return self.names[key]

    def save(self):
        if self.changed:
            atomic_json(self.names, self.path)


def completed_games(season, timeout=30):
    """Completed regular-season games from the official registry (stats API, else club schedules)."""
    rows = fetch_season_games(season, timeout)
    return sorted(int(row['id']) for row in rows
                  if int(row['gameType']) == 2 and int(row['gameStateId']) in FINAL_STATE_IDS)


def season_records(season, timeout=30, cache_dir=None):
    season = validate_season(season)
    with _memo_lock:
        hit = _memo.get((season, str(cache_dir)))
        if hit and time.monotonic() - hit[0] < MEMO_SECONDS:
            return hit[1]
    directory = Path(cache_dir or CACHE_DIR) / str(season)
    directory.mkdir(parents=True, exist_ok=True)
    names = _Names(Path(cache_dir or CACHE_DIR) / 'goalie_names.json', timeout)

    def load(game_id):
        path = directory / f'{game_id}.json'
        if path.is_file():
            try:
                cached = json.loads(path.read_text())
                if cached.get('version') == RECORD_VERSION and cached.get('gameId') == game_id:
                    return cached
            except (OSError, ValueError):
                pass
        boxscore = fetch_json(f'{WEB_API_BASE}/gamecenter/{game_id}/boxscore', timeout)
        right_rail = fetch_json(f'{WEB_API_BASE}/gamecenter/{game_id}/right-rail', timeout)
        record = build_record(boxscore, right_rail, names)
        if record['state'] == OFFICIAL_STATE:
            atomic_json(record, path)
        return record

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        records = list(pool.map(load, completed_games(season, timeout)))
    names.save()
    with _memo_lock:
        _memo[(season, str(cache_dir))] = (time.monotonic(), records)
    return records


def clear_memo():
    with _memo_lock:
        _memo.clear()


def _team_rows(record):
    home, away = record['teams']['home'], record['teams']['away']
    winner = 'home' if home['score'] > away['score'] else 'away'
    rows = []
    for side, other in (('home', 'away'), ('away', 'home')):
        own, against = record['teams'][side], record['teams'][other]
        won = side == winner
        # The statistics API excludes the shootout decider from goalsFor (nhl_goal_history relies on this).
        goals_for = own['score'] - (1 if won and record['outcome'] == 'SO' else 0)
        goals_against = against['score'] - (1 if not won and record['outcome'] == 'SO' else 0)
        rows.append({
            'gameId': record['gameId'], 'teamId': own['id'], 'teamFullName': own['name'],
            'gameDate': record['gameDate'], 'homeRoad': 'H' if side == 'home' else 'R',
            'opponentTeamAbbrev': against['abbrev'], 'gamesPlayed': 1,
            'wins': int(won), 'losses': int(not won and record['outcome'] == 'REG'),
            'otLosses': int(not won and record['outcome'] != 'REG'),
            'winsInRegulation': int(won and record['outcome'] == 'REG'),
            'winsInShootout': int(won and record['outcome'] == 'SO'),
            'regulationAndOtWins': int(won and record['outcome'] != 'SO'),
            'goalsFor': goals_for, 'goalsAgainst': goals_against,
            'shotsForPerGame': float(own['sog']), 'shotsAgainstPerGame': float(against['sog']),
            'faceoffWinPct': _ratio(own['faceoffWins'], own['faceoffs'], 6),
            'hits': own['hits'], 'blockedShots': own['blockedShots'],
            'giveaways': own['giveaways'], 'takeaways': own['takeaways'],
            'penaltyMinutes': own['pim'],
            'ppOpportunities': own['ppOpportunities'], 'powerPlayGoalsFor': own['ppGoals'],
            'shots': own['sog'],
        })
    return rows


def _goalie_rows(record, save_places=6):
    teams = record['teams']
    rows = []
    for goalie in record['goalies']:
        side = goalie['side']
        other = 'away' if side == 'home' else 'home'
        decision = goalie['decision']
        rows.append({
            'gameId': record['gameId'], 'gameDate': record['gameDate'], 'playerId': goalie['playerId'],
            'goalieFullName': goalie['name'][0], 'lastName': goalie['name'][1],
            'teamAbbrev': teams[side]['abbrev'], 'opponentTeamAbbrev': teams[other]['abbrev'],
            'homeRoad': 'H' if side == 'home' else 'R', 'gamesPlayed': 1, 'gamesStarted': int(goalie['starter']),
            'wins': int(decision == 'W'), 'losses': int(decision == 'L'), 'otLosses': int(decision == 'O'),
            'timeOnIce': goalie['timeOnIce'], 'penaltyMinutes': goalie['pim'],
            'saves': goalie['saves'], 'shotsAgainst': goalie['shotsAgainst'], 'goalsAgainst': goalie['goalsAgainst'],
            'savePct': _ratio(goalie['saves'], goalie['shotsAgainst'], save_places),
            'evSaves': goalie['evSaves'], 'evShotsAgainst': goalie['evShotsAgainst'],
            'evGoalsAgainst': goalie['evShotsAgainst'] - goalie['evSaves'],
            'evSavePct': _ratio(goalie['evSaves'], goalie['evShotsAgainst']),
            'ppSaves': goalie['ppSaves'], 'ppShotsAgainst': goalie['ppShotsAgainst'],
            'ppGoalsAgainst': goalie['ppShotsAgainst'] - goalie['ppSaves'],
            'ppSavePct': _ratio(goalie['ppSaves'], goalie['ppShotsAgainst']),
            'shSaves': goalie['shSaves'], 'shShotsAgainst': goalie['shShotsAgainst'],
            'shGoalsAgainst': goalie['shShotsAgainst'] - goalie['shSaves'],
            'shSavePct': _ratio(goalie['shSaves'], goalie['shShotsAgainst']),
        })
    return rows


REPORT_ROWS = {
    'team/summary': _team_rows, 'team/realtime': _team_rows, 'team/penalties': _team_rows,
    'team/powerplay': _team_rows, 'goalie/savesByStrength': _goalie_rows,
    # goalie/summary printed savePct with 5 decimals (0.90909); savesByStrength with 6 (0.909090).
    'goalie/summary': lambda record: _goalie_rows(record, 5),
}


def report(path, season, timeout=30, cache_dir=None):
    """Rows shaped like api.nhle.com/stats/rest/en/<path>?isGame=true for one regular season."""
    if path not in REPORT_ROWS:
        raise ValueError('Unknown NHL statistics report')
    build = REPORT_ROWS[path]
    rows = [row for record in season_records(season, timeout, cache_dir) for row in build(record)]
    key = 'playerId' if path.startswith('goalie/') else 'teamId'
    return sorted(rows, key=lambda row: (row['gameId'], row[key]))
