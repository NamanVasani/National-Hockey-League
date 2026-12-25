"""Winner-model-only data feed (26 Dec 2026, docs/DATA_FEED_FIX_2026_12.md).

Three gaps in the stored game history hurt the WINNER model only:
  1. Shootout games are stored with a tied score (e.g. 5-5). nhl_win_adaptive.fast_elo skips tied scores, so the
     training rows hold diff_elo_fast = 0 for every shootout game (a value that depends on the result) while the live
     server computes the real pregame value: a train/serve mismatch.
  2. No venue time zone for any game since 2020-21 and a placeholder 12:00 UTC start, so the travel inputs
     diff_tz_shift / diff_tz_from_home are 0 for six seasons.
  3. The starting goalie known before a game is not saved anywhere the model could later use without leakage.

What this module does, WITHOUT touching game.csv (the goal model reads it; it must stay byte-identical):
  * keeps a separate, winner-only file data/winner_feed/game_winner_feed.csv: official start time (UTC), venue UTC
    offset and time zone, last period type (REG/OT/SO) and the official final score, where the shootout winner gets
    +1 goal (the standard NHL convention; the NHL API reports finals that way);
  * clean_history() returns a CORRECTED COPY of the game frame for the winner pipeline of model version clean_v1
    only. The live adaptive_v1 model and every goal-model reader keep reading the frame exactly as before;
  * capture_starting_goalies() saves the official starting goalie from the NHL roster report (published shortly
    before puck drop) with captured_at, only while the game has not started. Not used by any model yet.
"""
import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

LOG = logging.getLogger(__name__)
CLEAN_VERSION = 'clean_v1'
FEED_DIR = 'winner_feed'
FEED_FILE = 'game_winner_feed.csv'
GOALIE_FILE = 'starting_goalies.jsonl'
FEED_COLUMNS = ['game_id', 'season', 'start_time_utc', 'venue_utc_offset', 'venue_timezone', 'neutral_site',
                'last_period_type', 'home_score_final', 'away_score_final', 'source']
FINAL_STATES = {'FINAL', 'OFF'}
REQUEST_DELAY_SECONDS = 0.35   # be polite to the NHL API


def uses_clean(feature_version):
    return CLEAN_VERSION in str(feature_version or '').split('+')


def with_clean(feature_version):
    return feature_version if uses_clean(feature_version) else f'{feature_version}+{CLEAN_VERSION}'


def mark_clean(data):
    """Tag training rows built from clean_history() so the trained bundle's feature version says clean_v1."""
    data.attrs = {**data.attrs, 'feature_version': with_clean(data.attrs.get('feature_version', 'tie_aware_elo_v2'))}
    return data


def feed_path(data_root):
    return Path(data_root) / FEED_DIR / FEED_FILE


def _offset_hours(text):
    """'-05:00' -> -5.0; '+05:30' -> 5.5; anything else -> NaN."""
    try:
        sign = -1.0 if str(text).startswith('-') else 1.0
        hours, minutes = str(text).lstrip('+-').split(':')
        return sign * (int(hours) + int(minutes) / 60)
    except (ValueError, AttributeError):
        return np.nan


# ------------------------------------------------------------------------------------------------ feed rows
def rows_from_schedule(games, season=None):
    """Regular-season rows from api-web.nhle.com schedule games (club-schedule-season, schedule/<date>, score)."""
    out = []
    for g in games or []:
        if not isinstance(g, dict) or g.get('gameType') != 2 or 'id' not in g:
            continue
        if season is not None and int(g.get('season', season)) != int(season):
            continue
        final = g.get('gameState') in FINAL_STATES
        home, away = g.get('homeTeam') or {}, g.get('awayTeam') or {}
        out.append({
            'game_id': int(g['id']), 'season': int(g.get('season', season or 0)),
            'start_time_utc': str(g.get('startTimeUTC') or ''),
            'venue_utc_offset': _offset_hours(g.get('venueUTCOffset')),
            'venue_timezone': str(g.get('venueTimezone') or ''),
            'neutral_site': bool(g.get('neutralSite', False)),
            'last_period_type': str((g.get('gameOutcome') or {}).get('lastPeriodType') or '') if final else '',
            'home_score_final': float(home['score']) if final and home.get('score') is not None else np.nan,
            'away_score_final': float(away['score']) if final and away.get('score') is not None else np.nan,
            'source': 'api-web.nhle.com'})
    return out


def fetch_season(season, abbreviations, fetch=None, delay=REQUEST_DELAY_SECONDS, cache_dir=None):
    """Feed rows for one season from every club's season schedule (each game appears twice; ids de-duplicate).

    cache_dir: optional folder for raw responses (backfills re-run without new requests)."""
    if fetch is None:
        from update_data import fetch_team_schedule as fetch
    rows, failures = {}, []
    for abbreviation in sorted(set(abbreviations)):
        cached = Path(cache_dir) / f'{season}-{abbreviation}.json' if cache_dir else None
        try:
            if cached is not None and cached.is_file():
                games = json.loads(cached.read_text())
            else:
                games = fetch(abbreviation, season)
                if cached is not None:
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    cached.write_text(json.dumps(games))
                if delay:
                    time.sleep(delay)
        except (RuntimeError, ValueError) as error:
            failures.append(f'{abbreviation}: {error}')
            continue
        for row in rows_from_schedule(games, season):
            rows[row['game_id']] = row
    return list(rows.values()), failures


def stored_rows(game, teams):
    """Fallback rows from the stored history: the winner flag of game_teams_stats (correct for shootouts) gives the
    shootout winner +1 goal. Start times / time zones are unknown here (NaN)."""
    g = game.drop_duplicates('game_id')
    tie = g[g.home_goals == g.away_goals]
    flags = {True: 1, False: 0, 1: 1, 0: 0, 'True': 1, 'False': 0, 'TRUE': 1, 'FALSE': 0}
    side = {hoa: teams[teams.HoA == hoa].drop_duplicates('game_id').set_index('game_id')['won'].map(flags)
            for hoa in ('home', 'away')}
    out = []
    for r in tie.itertuples(index=False):
        flag, other = side['home'].get(r.game_id), side['away'].get(r.game_id)
        if pd.isna(flag) or pd.isna(other) or flag + other != 1:  # a genuine tie (before 2005-06) has no winner
            continue
        out.append({'game_id': int(r.game_id), 'season': int(r.season), 'start_time_utc': '', 'venue_utc_offset': np.nan,
                    'venue_timezone': '', 'neutral_site': False, 'last_period_type': 'SO',
                    'home_score_final': float(r.home_goals + flag), 'away_score_final': float(r.away_goals + 1 - flag),
                    'source': 'stored winner flag'})
    return out


def merge(old, new):
    """Newer rows replace older ones per game; API rows are never replaced by stored-history fallback rows."""
    frames = [f for f in (old, new) if f is not None and len(f)]
    if not frames:
        return pd.DataFrame(columns=FEED_COLUMNS)
    both = pd.concat([pd.DataFrame(f, columns=FEED_COLUMNS) for f in frames], ignore_index=True)
    both['_rank'] = (both.source != 'stored winner flag').astype(int)
    both['_order'] = np.arange(len(both))
    both = both.sort_values(['game_id', '_rank', '_order']).drop_duplicates('game_id', keep='last')
    return both[FEED_COLUMNS].sort_values('game_id').reset_index(drop=True)


def load(data_root):
    path = feed_path(data_root)
    if not path.is_file():
        return pd.DataFrame(columns=FEED_COLUMNS)
    return pd.read_csv(path, dtype={'venue_timezone': str, 'start_time_utc': str, 'last_period_type': str,
                                    'source': str}, keep_default_na=False, na_values=[''])


def save(frame, data_root):
    path = feed_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, prefix='.feed.', suffix='.tmp', delete=False) as handle:
        frame.to_csv(handle, index=False)
    os.replace(handle.name, path)


def refresh(data_root, seasons, abbreviations, game=None, teams=None, fetch=None, delay=REQUEST_DELAY_SECONDS,
            cache_dir=None):
    """Update the winner feed for `seasons` (API) plus the stored-history fallback; returns a status dict.
    Never raises for a provider failure: the old feed is kept and the failure is reported."""
    feed = load(data_root)
    status = {'seasons': {}, 'failures': []}
    if game is not None and teams is not None:
        fallback = stored_rows(game, teams)
        feed = merge(feed, fallback)
        status['stored_fallback_rows'] = len(fallback)
    for season in seasons:
        rows, failures = fetch_season(season, abbreviations, fetch=fetch, delay=delay, cache_dir=cache_dir)
        status['seasons'][str(season)] = len(rows)
        status['failures'] += failures
        if rows and not failures:  # a partial season is not saved (each game needs both clubs' schedules to agree)
            feed = merge(feed, rows)
    save(feed, data_root)
    status['rows'] = int(len(feed))
    return status


# ------------------------------------------------------------------------------------------- winner pipeline
def clean_history(game, feed):
    """A corrected COPY of `game` for the clean_v1 winner pipeline (the input frame is never modified):
      * tied stored scores of finished games -> official final score (shootout winner +1 goal);
      * missing venue_time_zone_offset -> the game's real venue UTC offset.
    Start times (date_time_GMT) are NOT changed: rest/back-to-back inputs count calendar days and the placeholder
    noon start keeps that rule identical between training and serving."""
    out = game.copy()
    if feed is None or not len(feed):
        return out
    f = feed.drop_duplicates('game_id', keep='last').set_index('game_id')
    ids = out['game_id']
    hs, as_ = ids.map(f['home_score_final']), ids.map(f['away_score_final'])
    tied = (out['home_goals'] == out['away_goals']) & hs.notna() & as_.notna() & (hs != as_)
    # Only a shootout changes the score by exactly one goal for the winner; anything else is a data conflict.
    consistent = tied & ((hs - out['home_goals']).abs() + (as_ - out['away_goals']).abs() == 1)
    out.loc[consistent, 'home_goals'] = hs[consistent].astype(out['home_goals'].dtype)
    out.loc[consistent, 'away_goals'] = as_[consistent].astype(out['away_goals'].dtype)
    if 'venue_time_zone_offset' in out:
        offset = ids.map(f['venue_utc_offset']).astype(float)
        fill = out['venue_time_zone_offset'].isna() & offset.notna()
        out.loc[fill, 'venue_time_zone_offset'] = offset[fill]
    out.attrs = {**game.attrs, 'clean_shootouts': int(consistent.sum()), 'clean_venue_offsets': int(
        fill.sum()) if 'venue_time_zone_offset' in out else 0}
    return out


def home_time_zones(game, feed):
    """{home_team_id: IANA time zone of its latest non-neutral home game} for serving upcoming games."""
    if feed is None or not len(feed):
        return {}
    f = feed[(feed.venue_timezone.astype(str) != '') & (~feed.neutral_site.astype(str).isin(['True', 'true', '1']))]
    g = game[['game_id', 'home_team_id', 'date_time_GMT']].merge(f[['game_id', 'venue_timezone']], on='game_id')
    latest = g.sort_values(['date_time_GMT', 'game_id']).groupby('home_team_id').tail(1)
    return dict(zip(latest.home_team_id.astype(int), latest.venue_timezone.astype(str)))


def venue_offset_at(time_zone, start):
    """UTC offset in hours of `time_zone` at `start` (daylight saving aware); NaN when unknown."""
    try:
        start = pd.Timestamp(start)
        start = start.tz_localize('UTC') if start.tzinfo is None else start
        return start.tz_convert(ZoneInfo(time_zone)).utcoffset().total_seconds() / 3600
    except Exception:  # noqa: BLE001 - unknown zone -> unknown offset (travel input 0, as in training)
        return np.nan


# ------------------------------------------------------------------------------------- starting goalie capture
def goalie_path(data_root):
    return Path(data_root) / FEED_DIR / GOALIE_FILE


def _already(path):
    seen = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            seen[int(row['game_id'])] = row.get('fingerprint')
    return seen


def capture_starting_goalies(fixtures, data_root, fetch_roster=None, now=None, window_minutes=120):
    """Append the official starting goalie per team (NHL roster report) for games that have NOT started yet.

    One line per game and per change: {game_id, start_time_utc, captured_at, home/away goalie, source}. A line is
    written only when captured_at < start time, so only genuinely pregame information is ever stored.
    Returns a status dict for the logs."""
    if fetch_roster is None:
        from nhl_pregame import fetch_roster
    fixed_now = now
    now = now or datetime.now(timezone.utc)
    path = goalie_path(data_root)
    seen = _already(path)
    status = {'checked': 0, 'saved': 0, 'not_published': 0, 'errors': 0, 'too_early': 0, 'started': 0}
    lines = []
    for game in fixtures:
        try:
            start = datetime.fromisoformat(str(game['start_time_utc']).replace('Z', '+00:00'))
        except (KeyError, ValueError):
            continue
        minutes = (start - now).total_seconds() / 60
        if minutes <= 0 or game.get('state') not in ('FUT', 'PRE'):
            status['started'] += 1
            continue
        if minutes > window_minutes:
            status['too_early'] += 1
            continue
        status['checked'] += 1
        try:
            payload = fetch_roster(game)
        except (RuntimeError, ValueError) as error:
            status['errors'] += 1
            LOG.warning('Starting goalie %s not captured yet: %s', game.get('game_id'), error)
            continue
        if payload is None:
            status['not_published'] += 1
            continue
        captured = datetime.now(timezone.utc) if fixed_now is None else fixed_now
        if captured >= start:
            status['started'] += 1
            continue
        evidence = payload['evidence']
        goalies = {side: {'number': evidence[side]['starting_goalie']['number'],
                          'name': evidence[side]['starting_goalie']['name']} for side in ('home', 'away')}
        fingerprint = json.dumps(goalies, sort_keys=True)
        if seen.get(int(game['game_id'])) == fingerprint:
            continue
        seen[int(game['game_id'])] = fingerprint
        lines.append({'game_id': int(game['game_id']), 'game_date': game.get('game_date'),
                      'home': str(game.get('home')), 'away': str(game.get('away')),
                      'start_time_utc': str(game['start_time_utc']), 'captured_at': captured.isoformat(),
                      'home_goalie': goalies['home'], 'away_goalie': goalies['away'],
                      'status': 'official_roster_starter', 'source': 'nhl.com roster report (RO)',
                      'fingerprint': fingerprint, 'used_by_model': False})
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a') as handle:
            for line in lines:
                handle.write(json.dumps(line, sort_keys=True) + '\n')
    status['saved'] = len(lines)
    status['total_games_with_starter'] = len(seen)
    return status


def pregame_goalies(data_root, game_id, start_time_utc):
    """The latest captured starters strictly before `start_time_utc` (for later, leak-free use), or None."""
    start = pd.Timestamp(start_time_utc)
    best = None
    path = goalie_path(data_root)
    if not path.is_file():
        return None
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if int(row['game_id']) == int(game_id) and pd.Timestamp(row['captured_at']) < start:
            if best is None or row['captured_at'] > best['captured_at']:
                best = row
    return best


# ------------------------------------------------------------------------------------------ pipeline step
STATUS_FILE = 'status.json'
FIRST_SEASON = 20202021          # the API era: the seasons whose stored rows lack time zones / shootout winners
REFRESH_HOURS = 20


def season_abbreviations(game, team_info, season):
    """Clubs that played `season` in the stored history (handles ARI -> UTA, SEA's first season, ...)."""
    s = game[game.season == season]
    ids = set(s.home_team_id) | set(s.away_team_id)
    return sorted(team_info[team_info.team_id.isin(ids)].abbreviation.dropna().astype(str))


def pipeline_step(data_root, game, team_info, current, fixtures, force=False, fetch=None, fetch_roster=None, now=None,
                  delay=REQUEST_DELAY_SECONDS, current_clubs=None):
    """The GitHub Actions 'winner_feed' step. Collects data only; no model reads it unless it is a clean_v1 bundle.

    * schedule feed: first run backfills every season since 2020-21; afterwards the current season is re-read at most
      once per REFRESH_HOURS (32 small requests);
    * starting goalies: every run, for games starting within 2 hours."""
    data_root = Path(data_root)
    now = now or datetime.now(timezone.utc)
    status_path = data_root / FEED_DIR / STATUS_FILE
    try:
        status = json.loads(status_path.read_text())
    except (OSError, ValueError):
        status = {}
    feed = load(data_root)
    last = pd.Timestamp(status['refreshed_at']) if status.get('refreshed_at') else None
    have = set(feed.season.astype(int)) if len(feed) else set()
    seasons = [s for s in range(FIRST_SEASON, current + 1, 10001) if s not in have]
    if force or last is None or (pd.Timestamp(now) - last).total_seconds() > REFRESH_HOURS * 3600:
        seasons = sorted(set(seasons) | {current})
    result = {'feed': 'fresh', 'goalies': None}
    if seasons:
        failures, counts = [], {}
        for season in seasons:
            clubs = season_abbreviations(game, team_info, season)
            if not clubs or (season == current and len(clubs) < 30):  # season just started: use the current clubs
                if current_clubs is None:
                    from update_data import season_team_abbreviations as current_clubs
                clubs = current_clubs(season)
            got = refresh(data_root, [season], clubs, fetch=fetch, delay=delay)
            counts.update(got['seasons'])
            failures += got['failures']
        result['feed'] = {'seasons': counts, 'failures': failures[:5], 'rows': int(len(load(data_root)))}
        if not failures:
            status['refreshed_at'] = pd.Timestamp(now).isoformat()
    result['goalies'] = capture_starting_goalies(fixtures, data_root, fetch_roster=fetch_roster,
                                                 now=None if fetch_roster is None else now)
    status['last_run'] = {'at': pd.Timestamp(now).isoformat(), **result}
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps(status, indent=1, default=str))
    return result
