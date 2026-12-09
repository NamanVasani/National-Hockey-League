"""NHL game centre: goalie matchup, special teams, shots and injuries for one game.

Free public sources only (no paid data, no betting):
  * api-web.nhle.com  gamecenter landing / right-rail / boxscore (official NHL feed)
  * site.api.espn.com hockey/nhl/injuries (ESPN public JSON, already used elsewhere in the project)
Every number shown comes straight from those feeds; nothing here is a model output.
"""

import re
import threading
import time
import unicodedata

from update_data import WEB_API_BASE, fetch_json

GAME_ID = re.compile(r'20\d{2}0[1-4]\d{4}')
ESPN_INJURIES = 'https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries'
CACHE_SECONDS = {'LIVE': 30, 'CRIT': 30, 'OFF': 3600}
DEFAULT_CACHE = 300
TEAM_STAT_LABELS = [('sog', 'Shots on goal'), ('powerPlay', 'Power play'), ('pim', 'Penalty minutes'),
                    ('faceoffWinningPctg', 'Faceoff %'), ('hits', 'Hits'), ('blockedShots', 'Blocked shots'),
                    ('giveaways', 'Giveaways'), ('takeaways', 'Takeaways')]
SEASON_STAT_LABELS = [('ppPctg', 'Power play %', True), ('pkPctg', 'Penalty kill %', True),
                      ('faceoffWinningPctg', 'Faceoff %', True), ('goalsForPerGamePlayed', 'Goals for / game', False),
                      ('goalsAgainstPerGamePlayed', 'Goals against / game', False)]


def _text(value):
    if isinstance(value, dict):
        value = value.get('default')
    return str(value).strip() if value not in (None, '') else None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _team_label(team):
    place, common = _text(team.get('placeName')), _text(team.get('commonName'))
    return ' '.join(part for part in (place, common) if part) or _text(team.get('abbrev')) or 'Team'


def _plain(name):
    return unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower().strip()


def _goalie(entry):
    return {'name': _text(entry.get('name')) or 'Goalie', 'record': _text(entry.get('record')),
            'games': _number(entry.get('gamesPlayed')), 'gaa': _number(entry.get('gaa')),
            'save_pct': _number(entry.get('savePctg')), 'shutouts': _number(entry.get('shutouts'))}


def goalie_matchup(landing):
    comparison = ((landing.get('matchup') or {}).get('goalieComparison') or {})
    result = {}
    for side in ('away', 'home'):
        block = comparison.get(side + 'Team') or {}
        totals = block.get('teamTotals') or {}
        leaders = [_goalie(entry) for entry in (block.get('leaders') or [])[:3] if isinstance(entry, dict)]
        result[side] = {'team_record': _text(totals.get('record')), 'team_gaa': _number(totals.get('gaa')),
                        'team_save_pct': _number(totals.get('savePctg')), 'goalies': leaders}
    return result if any(result[side]['goalies'] or result[side]['team_record'] for side in result) else None


def special_teams(right_rail):
    stats = right_rail.get('teamSeasonStats') or {}
    away, home = stats.get('awayTeam') or {}, stats.get('homeTeam') or {}
    rows = []
    for key, label, percent in SEASON_STAT_LABELS:
        a, h = _number(away.get(key)), _number(home.get(key))
        if a is None and h is None:
            continue
        rows.append({'key': key, 'label': label, 'percent': percent, 'away': a, 'home': h,
                     'away_rank': _number(away.get(key + 'Rank')), 'home_rank': _number(home.get(key + 'Rank'))})
    return rows or None


def game_stats(right_rail):
    found = {row.get('category'): row for row in right_rail.get('teamGameStats') or [] if isinstance(row, dict)}
    rows = []
    for key, label in TEAM_STAT_LABELS:
        row = found.get(key)
        if not row:
            continue
        a, h = row.get('awayValue'), row.get('homeValue')
        if key == 'powerPlay':
            a, h = _text(a), _text(h)
        elif _number(a) is None or _number(h) is None:
            continue
        rows.append({'key': key, 'label': label, 'percent': key == 'faceoffWinningPctg', 'away': a, 'home': h})
    return rows or None


def shots_by_period(right_rail):
    rows = []
    for row in right_rail.get('shotsByPeriod') or []:
        descriptor = row.get('periodDescriptor') or {}
        kind, number = descriptor.get('periodType'), descriptor.get('number')
        if _number(row.get('away')) is None or _number(row.get('home')) is None:
            continue
        label = 'OT' if kind == 'OT' else 'SO' if kind == 'SO' else f'P{number}'
        rows.append({'period': label, 'away': row['away'], 'home': row['home']})
    return rows or None


def goalies_in_game(boxscore):
    players = boxscore.get('playerByGameStats') or {}
    result = {}
    for side in ('away', 'home'):
        rows = []
        for entry in (players.get(side + 'Team') or {}).get('goalies') or []:
            shots, saves = _number(entry.get('shotsAgainst')), _number(entry.get('saves'))
            if not shots and not entry.get('starter'):
                continue  # dressed backup who never played
            rows.append({'name': _text(entry.get('name')) or 'Goalie', 'saves': saves, 'shots': shots,
                         'save_pct': _number(entry.get('savePctg')), 'toi': _text(entry.get('toi')),
                         'starter': bool(entry.get('starter')), 'decision': _text(entry.get('decision'))})
        result[side] = rows
    return result if result['away'] or result['home'] else None


def team_injuries(espn_payload, team_name, limit=8):
    if not isinstance(espn_payload, dict):
        return None
    wanted = _plain(team_name)
    for team in espn_payload.get('injuries') or []:
        if _plain(team.get('displayName')) != wanted:
            continue
        rows = []
        for entry in (team.get('injuries') or [])[:limit]:
            athlete = entry.get('athlete') or {}
            position = (athlete.get('position') or {}).get('abbreviation')
            rows.append({'name': _text(athlete.get('displayName')) or 'Player', 'position': _text(position),
                         'status': _text(entry.get('status')) or 'Unknown', 'detail': _text(entry.get('shortComment'))})
        return rows
    return []  # team present in feed coverage but nobody listed


def build_game_centre(landing, right_rail=None, boxscore=None, injuries=None):
    """Normalise raw feed payloads into the small dictionary the page renders. Pure function (tested offline)."""
    right_rail, boxscore = right_rail or {}, boxscore or {}
    away, home = landing.get('awayTeam') or {}, landing.get('homeTeam') or {}
    state = _text(landing.get('gameState')) or 'FUT'
    series = right_rail.get('seasonSeriesWins') or {}
    started = state in ('LIVE', 'CRIT', 'OFF', 'FINAL')
    return {
        'game_id': landing.get('id'), 'state': state,
        'away': {'abbrev': _text(away.get('abbrev')), 'name': _team_label(away)},
        'home': {'abbrev': _text(home.get('abbrev')), 'name': _team_label(home)},
        'venue': _text(landing.get('venue')),
        'season_series': ({'away_wins': series.get('awayTeamWins'), 'home_wins': series.get('homeTeamWins')}
                          if _number(series.get('awayTeamWins')) is not None else None),
        'goalie_matchup': goalie_matchup(landing),
        'special_teams': special_teams(right_rail),
        'game_stats': game_stats(right_rail) if started else None,
        'shots_by_period': shots_by_period(right_rail) if started else None,
        'goalies_in_game': goalies_in_game(boxscore) if started else None,
        'injuries': ({'away': team_injuries(injuries, _team_label(away)), 'home': team_injuries(injuries, _team_label(home))}
                     if injuries is not None else None),
        'sources': ['NHL public game centre feed (api-web.nhle.com)'] + (['ESPN public injury list'] if injuries is not None else []),
        'note': 'Official feed numbers, not model outputs. Goalie matchup lists each team’s season goalies; the NHL '
                'feed does not confirm tonight’s starter before warm-ups.',
    }


class GameCentre:
    """Small TTL cache in front of the public feeds so many viewers do not multiply upstream requests."""

    def __init__(self, fetch=fetch_json, espn=None, clock=time.monotonic):
        self.fetch, self.clock = fetch, clock
        self.espn = espn
        self.cache, self.lock = {}, threading.Lock()

    def _espn_injuries(self):
        if self.espn is None:
            from sports import download
            self.espn = download
        key = ('injuries',)
        with self.lock:
            hit = self.cache.get(key)
            if hit and hit[0] > self.clock():
                return hit[1]
        try:
            payload = self.espn(ESPN_INJURIES)
        except (RuntimeError, ValueError):
            payload = None
        with self.lock:
            self.cache[key] = (self.clock() + 900, payload)
        return payload

    def get(self, game_id):
        game_id = str(game_id)
        if not GAME_ID.fullmatch(game_id):
            raise ValueError('Choose a valid NHL game id.')
        with self.lock:
            hit = self.cache.get(game_id)
            if hit and hit[0] > self.clock():
                return hit[1]
        landing = self.fetch(f'{WEB_API_BASE}/gamecenter/{game_id}/landing', 15)
        right_rail = self.fetch(f'{WEB_API_BASE}/gamecenter/{game_id}/right-rail', 15)
        state = _text(landing.get('gameState')) or 'FUT'
        boxscore = self.fetch(f'{WEB_API_BASE}/gamecenter/{game_id}/boxscore', 15) if state in ('LIVE', 'CRIT', 'OFF', 'FINAL') else {}
        injuries = self._espn_injuries() if state not in ('OFF', 'FINAL') else None
        result = build_game_centre(landing, right_rail, boxscore, injuries)
        with self.lock:
            if len(self.cache) > 500:
                self.cache.clear()
            self.cache[game_id] = (self.clock() + CACHE_SECONDS.get(state, DEFAULT_CACHE), result)
        return result


# [improved] Official NHL standings for the Teams page (api-web.nhle.com/v1/standings/{date}).
def build_standings(payload):
    """Group the official standings by division, in the league's own order. Pure function (tested offline)."""
    rows = []
    for team in (payload or {}).get('standings') or []:
        abbrev = _text(team.get('teamAbbrev'))
        if not abbrev or _number(team.get('points')) is None:
            continue
        streak = f"{team.get('streakCode') or ''}{team.get('streakCount') or ''}" or None
        rows.append({'abbrev': abbrev, 'name': _text(team.get('teamName')) or abbrev,
                     'conference': _text(team.get('conferenceName')), 'division': _text(team.get('divisionName')) or 'League',
                     'division_rank': _number(team.get('divisionSequence')), 'league_rank': _number(team.get('leagueSequence')),
                     'wildcard_rank': _number(team.get('wildcardSequence')),
                     'played': _number(team.get('gamesPlayed')), 'wins': _number(team.get('wins')),
                     'losses': _number(team.get('losses')), 'ot_losses': _number(team.get('otLosses')),
                     'points': team['points'], 'point_pct': _number(team.get('pointPctg')),
                     'regulation_wins': _number(team.get('regulationWins')),
                     'goals_for': _number(team.get('goalFor')), 'goals_against': _number(team.get('goalAgainst')),
                     'goal_diff': _number(team.get('goalDifferential')),
                     'last10': f"{team.get('l10Wins', 0)}-{team.get('l10Losses', 0)}-{team.get('l10OtLosses', 0)}" if _number(team.get('l10GamesPlayed')) else None,
                     'streak': streak, 'home': f"{team.get('homeWins', 0)}-{team.get('homeLosses', 0)}-{team.get('homeOtLosses', 0)}",
                     'road': f"{team.get('roadWins', 0)}-{team.get('roadLosses', 0)}-{team.get('roadOtLosses', 0)}"})
    divisions = {}
    for row in sorted(rows, key=lambda row: (row['conference'] or '', row['division'], row['division_rank'] or 99)):
        divisions.setdefault(row['division'], {'name': row['division'], 'conference': row['conference'], 'teams': []})['teams'].append(row)
    return {'divisions': list(divisions.values()), 'team_count': len(rows),
            'source': 'Official NHL standings (api-web.nhle.com)',
            'note': 'Official points: 2 for a win, 1 for an overtime or shootout loss. Ties on points are broken by the NHL’s own order.'}


class Standings:
    def __init__(self, fetch=fetch_json, clock=time.monotonic):
        self.fetch, self.clock, self.cached, self.lock = fetch, clock, None, threading.Lock()

    def get(self, game_day):
        if not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', str(game_day)):
            raise ValueError('Choose a valid standings date.')
        with self.lock:
            if self.cached and self.cached[0] == game_day and self.cached[1] > self.clock():
                return self.cached[2]
        result = {**build_standings(self.fetch(f'{WEB_API_BASE}/standings/{game_day}', 15)), 'date': game_day}
        with self.lock:
            self.cached = (game_day, self.clock() + 600, result)
        return result
