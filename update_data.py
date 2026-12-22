"""Download regular-season NHL team/goalie data and merge it with the legacy CSVs."""

import argparse
import json
import os
import re
import tempfile
from http.client import HTTPException
from datetime import date, datetime, timezone
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pandas as pd


PROJECT_DIR = Path(__file__).resolve().parent
API_BASE = 'https://api.nhle.com/stats/rest/en'
WEB_API_BASE = 'https://api-web.nhle.com/v1'
ALLOWED_API_HOSTS = {'api.nhle.com', 'api-web.nhle.com'}
PREGAME_STATES = {'FUT', 'PRE'}
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
REPORTS = {
    'summary': 'team/summary',
    'realtime': 'team/realtime',
    'penalties': 'team/penalties',
    'powerplay': 'team/powerplay',
    'goalies': 'goalie/savesByStrength',
}

GAME_COLUMNS = [
    'game_id', 'season', 'type', 'date_time_GMT', 'away_team_id', 'home_team_id',
    'away_goals', 'home_goals', 'outcome', 'home_rink_side_start', 'venue',
    'venue_link', 'venue_time_zone_id', 'venue_time_zone_offset', 'venue_time_zone_tz',
]
TEAM_COLUMNS = [
    'game_id', 'team_id', 'HoA', 'won', 'settled_in', 'head_coach', 'goals', 'shots',
    'hits', 'pim', 'powerPlayOpportunities', 'powerPlayGoals', 'faceOffWinPercentage',
    'giveaways', 'takeaways', 'blocked', 'startRinkSide',
]
GOALIE_COLUMNS = [
    'game_id', 'player_id', 'team_id', 'timeOnIce', 'assists', 'goals', 'pim', 'shots',
    'saves', 'powerPlaySaves', 'shortHandedSaves', 'evenSaves', 'shortHandedShotsAgainst',
    'evenShotsAgainst', 'powerPlayShotsAgainst', 'decision', 'savePercentage',
    'powerPlaySavePercentage', 'evenStrengthSavePercentage',
]
TEAM_INFO_COLUMNS = ['team_id', 'franchiseId', 'shortName', 'teamName', 'abbreviation', 'link']


def validate_api_url(url):
    parsed_url = urlsplit(url)
    if parsed_url.scheme != 'https' or parsed_url.hostname not in ALLOWED_API_HOSTS:
        raise ValueError('Refusing to access a non-NHL or non-HTTPS URL')


class SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_api_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_season(season):
    text = str(season)
    if len(text) != 8 or not text.isdigit() or int(text[4:]) != int(text[:4]) + 1:
        raise ValueError(f"Invalid season '{season}'; expected a value such as 20252026")
    return int(text)


def season_range(start, end):
    start, end = validate_season(start), validate_season(end)
    if start > end:
        raise ValueError('Start season must not be after end season')
    return [year * 10000 + year + 1 for year in range(start // 10000, end // 10000 + 1)]


def current_season(today=None):
    today = today or date.today()
    start_year = today.year if today.month >= 7 else today.year - 1
    return start_year * 10000 + start_year + 1


def fetch_json(url, timeout=30):
    try:
        payload = _fetch_json_once(url, timeout)
    except RuntimeError as error:
        rebuilt = _rebuilt_season_report(url, error, timeout)
        if rebuilt is None:
            raise
        return rebuilt
    return _complete_capped_report(url, payload, timeout)


def _rebuilt_season_report(url, error, timeout):
    """A whole-season per-game statistics request (start=0, limit=-1, seasonId=... and gameTypeId=2) that the
    statistics API rejected with HTTP 400 is answered with the same rows rebuilt from api-web.nhle.com.
    Callers such as nhl_starter_model (whose source is fingerprinted by pinned models) stay unchanged."""
    if not _is_rejected_filter(error):
        return None
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    match = re.fullmatch(r'seasonId=(\d{8}) and gameTypeId=2', query.get('cayenneExp', ''))
    path = parts.path.split('/stats/rest/en/', 1)[-1]
    if (parts.hostname != 'api.nhle.com' or match is None or query.get('isGame') != 'true'
            or query.get('isAggregate', 'false') != 'false' or query.get('start', '0') != '0'
            or query.get('limit') != '-1'):
        return None
    import nhl_web_stats
    if path not in nhl_web_stats.REPORT_ROWS:
        return None
    rows = nhl_web_stats.report(path, validate_season(match.group(1)), timeout)
    return {'data': rows, 'total': len(rows), 'rebuilt_from': nhl_web_stats.SOURCE}


def _complete_capped_report(url, payload, timeout):
    """Since 2026-11-20 the NHL statistics API caps limit=-1 responses at 100 rows. For per-game team and goalie
    reports, read the remaining rows in stable sorted pages so every caller still receives the complete report."""
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    rows, total = payload.get('data'), payload.get('total')
    if (parts.hostname != 'api.nhle.com' or '/stats/rest/' not in parts.path or query.get('limit') != '-1'
            or not isinstance(rows, list) or not isinstance(total, int) or len(rows) >= total):
        return payload
    key = 'playerId' if '/goalie/' in parts.path else 'teamId' if '/team/' in parts.path else None
    if key is None:
        return payload  # unknown report: leave the short response for the caller's own completeness check
    query['sort'] = json.dumps([{'property': 'gameId', 'direction': 'ASC'}, {'property': key, 'direction': 'ASC'}], separators=(',', ':'))
    collected = []
    while len(collected) < total:
        query.update(start=str(len(collected)), limit='100')
        page = _fetch_json_once(parts._replace(query=urlencode(query)).geturl(), timeout)
        batch = page.get('data')
        if not isinstance(batch, list) or not batch or page.get('total') != total:
            raise RuntimeError(f'Incomplete NHL API response: received {len(collected)} of {total} rows')
        collected.extend(batch)
    if len(collected) != total or len({(row.get('gameId'), row.get(key)) for row in collected}) != total:
        raise RuntimeError(f'Incomplete NHL API response: received {len(collected)} unique of {total} rows')
    return {**payload, 'data': collected}


# Short, bounded retries for temporary provider failures (rate limit / 5xx). Client errors such as
# HTTP 400 are never retried because the same request will fail again.
TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}
TRANSIENT_RETRY_DELAYS = (0.5, 1.5)


def _fetch_json_once(url, timeout=30):
    validate_api_url(url)
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'nhl-prediction/1.0'})
    for attempt in range(len(TRANSIENT_RETRY_DELAYS) + 1):
        try:
            with build_opener(SafeRedirectHandler()).open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f'NHL API returned HTTP {response.status}')
                content_type = response.headers.get_content_type()
                if content_type != 'application/json':
                    raise RuntimeError(f'Unexpected NHL API content type: {content_type}')
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            break
        except HTTPError as exc:
            if exc.code in TRANSIENT_HTTP_CODES and attempt < len(TRANSIENT_RETRY_DELAYS):
                time.sleep(TRANSIENT_RETRY_DELAYS[attempt])
                continue
            raise RuntimeError(f'Could not download {url}: {exc}') from exc
        except (URLError, OSError, HTTPException) as exc:
            raise RuntimeError(f'Could not download {url}: {exc}') from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise RuntimeError(f'NHL API response exceeded {MAX_RESPONSE_BYTES:,} bytes')
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError('NHL API returned invalid JSON') from exc
    if not isinstance(payload, dict):
        raise RuntimeError('NHL API returned an unexpected JSON root')
    return payload


def regular_season_rows(games):
    # Legacy CSVs mislabel the 2020 postseason round-robin as regular season.
    identifiers = games['game_id'].astype(str).str.replace(r'\.0$', '', regex=True)
    official = identifiers.str.fullmatch(r'\d{10}')
    return games[(games['type'] == 'R') & (~official | identifiers.str[4:6].eq('02'))].copy()


def fetch_report(path, season, timeout=30):
    """One per-game regular-season report. The statistics API is tried first; when it rejects the query
    (HTTP 400, as it has for every season since Dec 2026) the same rows are rebuilt from the official
    per-game feeds on api-web.nhle.com (see nhl_web_stats)."""
    if path not in REPORTS.values():
        raise ValueError('Unknown NHL statistics report')
    try:
        return _fetch_report_stats(path, season, timeout)
    except RuntimeError as error:
        if not _is_rejected_filter(error):
            raise
    import nhl_web_stats
    return nhl_web_stats.report(path, validate_season(season), timeout)


def _fetch_report_stats(path, season, timeout=30):
    # Since 2026-11-20 the statistics API caps every response at 100 rows (limit=-1 no longer returns all rows),
    # so read stable, sorted pages until the reported total is reached.
    key = 'playerId' if path.startswith('goalie/') else 'teamId'
    sort = json.dumps([{'property': 'gameId', 'direction': 'ASC'}, {'property': key, 'direction': 'ASC'}], separators=(',', ':'))
    rows, total, page = [], None, 100
    while total is None or len(rows) < total:
        params = urlencode({
            'isAggregate': 'false',
            'isGame': 'true',
            'start': len(rows),
            'limit': page,
            'sort': sort,
            'cayenneExp': f'seasonId={season} and gameTypeId=2',
        })
        payload = fetch_json(f'{API_BASE}/{path}?{params}', timeout)
        batch, reported = payload.get('data'), payload.get('total')
        if not isinstance(batch, list) or not isinstance(reported, int) or (total is not None and reported != total):
            raise RuntimeError(f'Incomplete NHL API response: received {len(rows)} of {total} rows')
        total = reported
        if not batch and len(rows) < total:
            raise RuntimeError(f'Incomplete NHL API response: received {len(rows)} of {total} rows')
        rows.extend(batch)
        if len(rows) > 50 * page + total:
            raise RuntimeError('NHL API pagination did not converge')
    if len(rows) != total or len({(row.get('gameId'), row.get(key)) for row in rows}) != total:
        raise RuntimeError(f'Incomplete NHL API response: received {len(rows)} unique of {total} rows')
    return rows


def fetch_schedule(game_date, timeout=30, *, regular_season_only=True):
    game_date = pd.Timestamp(game_date).date().isoformat()
    payload = fetch_json(f'{WEB_API_BASE}/schedule/{game_date}', timeout)
    weeks = payload.get('gameWeek')
    if not isinstance(weeks, list):
        raise RuntimeError('NHL schedule response is missing gameWeek')
    day = next((item for item in weeks if item.get('date') == game_date), None)
    if day is None:
        raise RuntimeError('NHL schedule response does not contain the requested date')
    games = day.get('games')
    if not isinstance(games, list):
        raise RuntimeError('NHL schedule response has an invalid games list')
    required = {'id', 'gameType', 'gameState', 'awayTeam', 'homeTeam', 'startTimeUTC'}
    for game in games:
        if not isinstance(game, dict) or not required.issubset(game):
            raise RuntimeError('NHL schedule game is missing required fields')
        if not isinstance(game['awayTeam'], dict) or not isinstance(game['homeTeam'], dict):
            raise RuntimeError('NHL schedule game has invalid team objects')
        if 'abbrev' not in game['awayTeam'] or 'abbrev' not in game['homeTeam']:
            raise RuntimeError('NHL schedule game is missing a team abbreviation')
    return ([game for game in games if game['gameType'] == 2 and game['gameState'] in PREGAME_STATES]
            if regular_season_only else games)


def fetch_scores(game_date, timeout=30, *, regular_season_only=True):
    """Return the official scoreboard payload, including scores and live clocks."""
    game_date = pd.Timestamp(game_date).date().isoformat()
    payload = fetch_json(f'{WEB_API_BASE}/score/{game_date}', timeout)
    games = payload.get('games')
    if not isinstance(games, list):
        raise RuntimeError('NHL scoreboard response has an invalid games list')
    required = {'id', 'gameType', 'gameState', 'awayTeam', 'homeTeam', 'startTimeUTC'}
    for game in games:
        if not isinstance(game, dict) or not required.issubset(game):
            raise RuntimeError('NHL scoreboard game is missing required fields')
        if not isinstance(game['awayTeam'], dict) or not isinstance(game['homeTeam'], dict):
            raise RuntimeError('NHL scoreboard game has invalid team objects')
        if 'abbrev' not in game['awayTeam'] or 'abbrev' not in game['homeTeam']:
            raise RuntimeError('NHL scoreboard game is missing a team abbreviation')
    return [game for game in games if game['gameType'] == 2] if regular_season_only else games


# api-web.nhle.com gameState -> statistics-API gameStateId (verified against both feeds, Dec 2026).
WEB_GAME_STATE_IDS = {'FUT': 1, 'PRE': 2, 'LIVE': 3, 'CRIT': 4, 'FINAL': 6, 'OFF': 7}


def _is_rejected_filter(error):
    cause = getattr(error, '__cause__', None)
    return isinstance(cause, HTTPError) and cause.code == 400


def fetch_season_games(season, timeout=30):
    """Return the full official season registry, including all clubs and game types.

    The statistics API ``/game`` endpoint started rejecting the ``season=`` filter with
    HTTP 400 ("Invalid filter") in late 2026. When that happens, the same registry rows are
    rebuilt from the per-club season schedules on api-web.nhle.com.
    """
    season = validate_season(season)
    try:
        return _fetch_season_games_stats(season, timeout)
    except RuntimeError as error:
        if not _is_rejected_filter(error):
            raise
    return fetch_season_games_from_club_schedules(season, timeout)


def season_team_abbreviations(season, timeout=30):
    """Club abbreviations for a season: current standings, else the legacy team list."""
    try:
        rows = fetch_standings(timeout)
        teams = sorted({(row.get('teamAbbrev') or {}).get('default') for row in rows} - {None})
        if len(teams) >= 30:
            return teams
    except RuntimeError:
        pass
    teams = recent_processed_team_abbreviations()
    if not teams:
        raise RuntimeError('Could not determine the NHL clubs for this season. Retry shortly.')
    return teams


def recent_processed_team_abbreviations(data_dir=None):
    """Clubs that played in the latest season of the local processed data (not defunct legacy teams)."""
    data_dir = Path(data_dir or PROJECT_DIR / 'data' / 'processed')
    try:
        games = pd.read_csv(data_dir / 'game.csv', usecols=['season', 'home_team_id', 'away_team_id'])
        info = pd.read_csv(data_dir / 'team_info.csv', usecols=['team_id', 'abbreviation'])
    except (OSError, ValueError, pd.errors.ParserError):
        return []
    if games.empty:
        return []
    latest = games[games.season == games.season.max()]
    ids = set(latest.home_team_id) | set(latest.away_team_id)
    abbreviations = info[info.team_id.isin(ids)].abbreviation.dropna().astype(str)
    return sorted(abbreviations.unique())


def web_game_to_registry_row(game, season):
    """Convert one api-web schedule game into the statistics-API registry row format."""
    state = WEB_GAME_STATE_IDS.get(game.get('gameState'))
    if state is None or not isinstance(game.get('homeTeam'), dict) or not isinstance(game.get('awayTeam'), dict):
        return None
    home, away = game['homeTeam'], game['awayTeam']
    return {
        'id': int(game['id']), 'season': int(game.get('season', season)), 'gameType': int(game['gameType']),
        'gameDate': str(game.get('gameDate') or str(game.get('startTimeUTC', ''))[:10]),
        'gameStateId': state, 'homeTeamId': int(home['id']), 'visitingTeamId': int(away['id']),
        'homeScore': int(home.get('score') or 0), 'visitingScore': int(away.get('score') or 0),
        'period': int((game.get('periodDescriptor') or {}).get('number') or 1),
        'startTimeUTC': str(game.get('startTimeUTC') or ''),
    }


def fetch_season_games_from_club_schedules(season, timeout=30):
    season = validate_season(season)
    rows, failures, teams = {}, [], season_team_abbreviations(season, timeout)
    for abbreviation in teams:
        try:
            games = fetch_team_schedule(abbreviation, season, timeout)
        except (RuntimeError, ValueError) as error:
            failures.append(f'{abbreviation}: {error}')
            continue
        for game in games:
            if not isinstance(game, dict) or int(game.get('season', season)) != season:
                continue
            row = web_game_to_registry_row(game, season)
            if row is not None:
                rows[row['id']] = row
    # Every game appears in two club schedules, so a few missing clubs still leave a complete
    # registry only if none were missing; fail closed rather than silently dropping games.
    if failures:
        raise RuntimeError('The NHL schedule feed is temporarily incomplete. Retry shortly. ' + '; '.join(failures[:3]))
    if not rows:
        raise RuntimeError('The NHL schedule feed returned no matches for this season. Retry shortly.')
    return sorted(rows.values(), key=lambda row: row['id'])


def _fetch_season_games_stats(season, timeout=30):
    params = urlencode({'cayenneExp': f'season={season}', 'start': 0, 'limit': -1})
    payload = fetch_json(f'{API_BASE}/game?{params}', timeout)
    rows, total = payload.get('data'), payload.get('total')
    if not isinstance(rows, list) or not isinstance(total, int) or len(rows) != total:
        raise RuntimeError('The NHL season registry returned an incomplete match list. Retry shortly.')
    required = {'id', 'season', 'gameType', 'gameDate', 'gameStateId',
                'homeTeamId', 'visitingTeamId'}
    if any(not isinstance(row, dict) or not required.issubset(row) for row in rows):
        raise RuntimeError('The NHL season registry is missing match details.')
    if any(int(row['season']) != season for row in rows):
        raise RuntimeError('The NHL registry returned a different season.')
    return rows


def fetch_standings(timeout=30):
    """Return the official current standings rows."""
    rows = fetch_json(f'{WEB_API_BASE}/standings/now', timeout).get('standings')
    if not isinstance(rows, list):
        raise RuntimeError('NHL standings response has an invalid standings list')
    return rows


def fetch_team_schedule(abbreviation, season, timeout=30):
    """Return one club's official schedule for a validated NHL season."""
    abbreviation = str(abbreviation).upper()
    if not re.fullmatch(r'[A-Z]{2,4}', abbreviation):
        raise ValueError('Invalid NHL team abbreviation')
    season = validate_season(season)
    games = fetch_json(
        f'{WEB_API_BASE}/club-schedule-season/{abbreviation}/{season}', timeout).get('games')
    if not isinstance(games, list):
        raise RuntimeError('NHL club schedule response has an invalid games list')
    return games


def require_columns(frame, columns, name):
    missing = sorted(set(columns) - set(frame.columns))
    if missing:
        raise ValueError(f'{name} report is missing columns: {missing}')


def normalized_game_timestamp(value):
    """Normalize NHL's date-only or ISO gameDate to the legacy noon-UTC convention."""
    timestamp = pd.to_datetime(value, errors='coerce', utc=True)
    if pd.isna(timestamp):
        raise ValueError('NHL statistics report contains an invalid game date')
    return (timestamp.normalize() + pd.Timedelta(hours=12)).isoformat(sep=' ')


def parse_season(season, reports):
    summary = pd.DataFrame(reports['summary'])
    if summary.empty:
        return tuple(pd.DataFrame(columns=columns) for columns in
                     (GAME_COLUMNS, TEAM_COLUMNS, GOALIE_COLUMNS, TEAM_INFO_COLUMNS))

    require_columns(summary, ['gameId', 'teamId', 'teamFullName', 'gameDate', 'homeRoad',
                              'opponentTeamAbbrev', 'wins', 'goalsFor', 'shotsForPerGame',
                              'faceoffWinPct', 'winsInRegulation', 'winsInShootout'], 'summary')
    if summary.duplicated(['gameId', 'teamId']).any():
        raise ValueError(f'{season}: duplicate team/game rows in summary report')
    if not summary.groupby('gameId').size().eq(2).all():
        raise ValueError(f'{season}: every game must have exactly two team rows')
    if set(summary['homeRoad'].dropna()) != {'H', 'R'}:
        raise ValueError(f'{season}: unexpected homeRoad values')

    # Each row names its opponent, so the opposite row supplies this team's abbreviation.
    opponent = summary[['gameId', 'teamId', 'opponentTeamAbbrev']].copy()
    opponent['teamAbbrev'] = opponent.groupby('gameId')['opponentTeamAbbrev'].transform(
        lambda values: values.iloc[::-1].to_numpy())
    summary = summary.merge(opponent[['gameId', 'teamId', 'teamAbbrev']], on=['gameId', 'teamId'])

    selected = summary[['gameId', 'teamId', 'teamFullName', 'teamAbbrev', 'gameDate', 'homeRoad',
                        'wins', 'winsInRegulation', 'winsInShootout', 'goalsFor',
                        'shotsForPerGame', 'faceoffWinPct']].copy()
    selected['settled_in'] = selected.groupby('gameId')['winsInRegulation'].transform('max').map({1: 'REG', 0: 'OT'})
    selected.loc[selected.groupby('gameId')['winsInShootout'].transform('max').eq(1), 'settled_in'] = 'SO'
    if selected['settled_in'].isna().any():
        raise ValueError(f'{season}: invalid regulation/shootout result fields')
    report_fields = {
        'realtime': ['hits', 'blockedShots', 'giveaways', 'takeaways'],
        'penalties': ['penaltyMinutes'],
        'powerplay': ['ppOpportunities', 'powerPlayGoalsFor'],
    }
    for name, fields in report_fields.items():
        report = pd.DataFrame(reports[name])
        require_columns(report, ['gameId', 'teamId'] + fields, name)
        selected = selected.merge(report[['gameId', 'teamId'] + fields],
                                  on=['gameId', 'teamId'], how='left', validate='one_to_one')
    if selected[list(sum(report_fields.values(), []))].isna().any().any():
        raise ValueError(f'{season}: team reports did not join completely')

    games = []
    for game_id, pair in selected.groupby('gameId', sort=False):
        home = pair.loc[pair['homeRoad'] == 'H'].iloc[0]
        away = pair.loc[pair['homeRoad'] == 'R'].iloc[0]
        games.append({
            'game_id': game_id, 'season': season, 'type': 'R',
            'date_time_GMT': normalized_game_timestamp(home['gameDate']),
            'away_team_id': away['teamId'], 'home_team_id': home['teamId'],
            'away_goals': away['goalsFor'], 'home_goals': home['goalsFor'],
            'outcome': ('home win ' if home['wins'] else 'away win ') + home['settled_in'],
        })
    game = pd.DataFrame(games).reindex(columns=GAME_COLUMNS)

    team = pd.DataFrame({
        'game_id': selected['gameId'],
        'team_id': selected['teamId'],
        'HoA': selected['homeRoad'].map({'H': 'home', 'R': 'away'}),
        'won': selected['wins'].astype(bool),
        'settled_in': selected['settled_in'],
        'goals': selected['goalsFor'],
        'shots': selected['shotsForPerGame'],
        'hits': selected['hits'],
        'pim': selected['penaltyMinutes'],
        'powerPlayOpportunities': selected['ppOpportunities'],
        'powerPlayGoals': selected['powerPlayGoalsFor'],
        'faceOffWinPercentage': selected['faceoffWinPct'] * 100,
        'giveaways': selected['giveaways'],
        'takeaways': selected['takeaways'],
        'blocked': selected['blockedShots'],
    }).reindex(columns=TEAM_COLUMNS)

    team_info = selected[['teamId', 'teamFullName', 'teamAbbrev']].drop_duplicates('teamId')
    team_info = pd.DataFrame({
        'team_id': team_info['teamId'], 'shortName': team_info['teamFullName'],
        'teamName': team_info['teamFullName'], 'abbreviation': team_info['teamAbbrev'],
    }).reindex(columns=TEAM_INFO_COLUMNS)

    goalie = pd.DataFrame(reports['goalies'])
    require_columns(goalie, ['gameId', 'playerId', 'teamAbbrev', 'gamesStarted', 'saves',
                             'ppSaves', 'shSaves', 'evSaves', 'shShotsAgainst',
                             'evShotsAgainst', 'ppShotsAgainst', 'savePct', 'ppSavePct',
                             'evSavePct', 'wins', 'losses'], 'goalies')
    id_by_abbr = team_info.set_index('abbreviation')['team_id']
    goalie = pd.DataFrame({
        'game_id': goalie['gameId'], 'player_id': goalie['playerId'],
        'team_id': goalie['teamAbbrev'].map(id_by_abbr),
        'timeOnIce': goalie['gamesStarted'].fillna(0).astype(int) * 3600,
        'saves': goalie['saves'], 'powerPlaySaves': goalie['ppSaves'],
        'shots': goalie[['evShotsAgainst', 'ppShotsAgainst', 'shShotsAgainst']].sum(axis=1, min_count=3),
        'shortHandedSaves': goalie['shSaves'], 'evenSaves': goalie['evSaves'],
        'shortHandedShotsAgainst': goalie['shShotsAgainst'],
        'evenShotsAgainst': goalie['evShotsAgainst'],
        'powerPlayShotsAgainst': goalie['ppShotsAgainst'],
        'decision': goalie.apply(lambda row: 'W' if row['wins'] else ('L' if row['losses'] else None), axis=1),
        'savePercentage': goalie['savePct'] * 100,
        'powerPlaySavePercentage': goalie['ppSavePct'] * 100,
        'evenStrengthSavePercentage': goalie['evSavePct'] * 100,
    }).reindex(columns=GOALIE_COLUMNS)
    if goalie['team_id'].isna().any():
        raise ValueError(f'{season}: goalie report contains unknown team abbreviations')

    return game, team, goalie, team_info


def load_legacy(before_season, source_dir=PROJECT_DIR):
    game = pd.read_csv(Path(source_dir) / 'game.csv').drop_duplicates()
    if game['game_id'].isna().any() or game.duplicated('game_id').any():
        raise ValueError('Legacy game rows have missing or conflicting identifiers.')
    game = game[(game['type'] == 'R') & (game['season'] < before_season)]
    game_ids = set(game['game_id'])
    team = pd.read_csv(Path(source_dir) / 'game_teams_stats.csv').drop_duplicates()
    goalie = pd.read_csv(Path(source_dir) / 'game_goalie_stats.csv').drop_duplicates()
    for frame, keys in ((team, ['game_id', 'team_id']),
                        (goalie, ['game_id', 'team_id', 'player_id'])):
        if frame[keys].isna().any().any() or frame.duplicated(keys).any():
            raise ValueError('Legacy statistics have missing or conflicting identifiers.')
    team_info = pd.read_csv(Path(source_dir) / 'team_info.csv').drop_duplicates('team_id')
    return game, team[team['game_id'].isin(game_ids)], goalie[goalie['game_id'].isin(game_ids)], team_info


def validate_dataset(game, team, goalie, team_info):
    if game.empty or team.empty or goalie.empty or team_info.empty:
        raise ValueError('Processed dataset must not be empty')
    if game['game_id'].duplicated().any():
        raise ValueError('Duplicate game IDs remain after processing')
    roles = team.groupby('game_id')['HoA'].agg(list)
    if not roles.map(lambda values: sorted(values) == ['away', 'home']).all():
        raise ValueError('Each game must have exactly one home and one away team row')
    if not set(team['game_id']).issubset(set(game['game_id'])):
        raise ValueError('Team statistics contain unknown game IDs')
    if not set(goalie['game_id']).issubset(set(game['game_id'])):
        raise ValueError('Goalie statistics contain unknown game IDs')
    known_teams = set(team_info['team_id'])
    if not set(team['team_id']).issubset(known_teams) or not set(goalie['team_id']).issubset(known_teams):
        raise ValueError('Statistics contain unknown team IDs')
    if team_info['team_id'].isna().any() or team_info['team_id'].duplicated().any():
        raise ValueError('Team IDs must be present and unique')
    if team_info['abbreviation'].isna().any():
        raise ValueError('Team abbreviations must be present')
    if (game[['home_goals', 'away_goals']] < 0).any().any():
        raise ValueError('Game scores must be non-negative')
    if pd.to_datetime(game['date_time_GMT'], errors='coerce', utc=True).isna().any():
        raise ValueError('Game dates must be valid timestamps')


def atomic_csv(frame, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=path.parent, prefix=f'.{path.name}.',
                                         suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            frame.to_csv(handle, index=False)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def atomic_json(payload, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=path.parent, prefix=f'.{path.name}.',
                                         suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, separators=(',', ':'))
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def update(start_season, end_season, output_dir, source_dir=PROJECT_DIR):
    seasons = season_range(start_season, end_season)
    frames = [[frame] for frame in load_legacy(seasons[0], source_dir)]
    for season in seasons:
        print(f'Downloading {season} regular season...')
        reports = {name: fetch_report(path, season) for name, path in REPORTS.items()}
        parsed = parse_season(season, reports)
        if parsed[0].empty:
            print('  no completed regular-season games yet; skipped')
            continue
        for collection, frame in zip(frames, parsed):
            collection.append(frame)
        print(f'  {len(parsed[0]):,} games')

    game, team, goalie, team_info = [pd.concat(parts, ignore_index=True) for parts in frames]
    game = game.drop_duplicates('game_id', keep='last').sort_values('date_time_GMT')
    team = team.drop_duplicates(['game_id', 'team_id'], keep='last')
    goalie = goalie.drop_duplicates(['game_id', 'team_id', 'player_id'], keep='last')
    team_info = team_info.drop_duplicates('team_id', keep='last')
    validate_dataset(game, team, goalie, team_info)

    output_dir = Path(output_dir)
    for frame, name in [(game, 'game.csv'), (team, 'game_teams_stats.csv'),
                        (goalie, 'game_goalie_stats.csv'), (team_info, 'team_info.csv')]:
        atomic_csv(frame, output_dir / name)
    atomic_json({
        'refreshed_at': datetime.now(timezone.utc).isoformat(),
        'data_cutoff': str(pd.to_datetime(game['date_time_GMT'], utc=True).max()),
        'start_season': seasons[0], 'end_season': seasons[-1],
    }, output_dir / 'metadata.json')
    print(f'Wrote {len(game):,} games through {game.date_time_GMT.max()} to {output_dir}')


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start-season', type=validate_season, default=20202021)
    parser.add_argument('--end-season', type=validate_season, default=current_season())
    parser.add_argument('--output-dir', type=Path, default=PROJECT_DIR / 'data' / 'processed')
    parser.add_argument('--source-dir', type=Path, default=PROJECT_DIR,
                        help='Directory containing the legacy four CSV files')
    return parser.parse_args()


if __name__ == '__main__':
    args = parse_args()
    update(args.start_season, args.end_season, args.output_dir, args.source_dir)
