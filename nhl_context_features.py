"""Pregame context inputs for the NHL winner model (rest/travel, goalie quality, margin Elo, shot share, standings).

First written for the December 2026 win-model studies (research/win_feature_families.py re-exports this module).
Since the December 2026 accuracy study (docs/WIN_MODEL_DIAGNOSIS_2026_12.md) the live winner model can use the
`CONTEXT_FAMILIES` below: `add_context` builds them for training and `ServingContext` builds the very same values
for an upcoming game by running the same code on the completed history plus one not-yet-played game row.

Every value for a game is computed only from games that finished BEFORE that game started
(each team series is shifted by one game before any rolling/expanding window). The
``goalie_oracle`` family uses the goalie who actually started, which the live service cannot
know reliably before puck drop; it is measured as an upper bound only and never deployable.
"""
import threading

import numpy as np
import pandas as pd

DEPLOYABLE = ['rest_travel', 'form_windows', 'special_teams', 'shots', 'elo_variants',
              'standings', 'head_to_head', 'goalie_team']
NOT_DEPLOYABLE = ['goalie_oracle']


def _prior(group, func):
    """Apply ``func`` to each team's series shifted by one game (pre-game information only)."""
    return group.transform(lambda x: func(x.shift(1)))


def _games_in_prior_days(dates, days=4):
    """Games this team played in the ``days`` days before each game (excluding the game itself)."""
    values = pd.to_datetime(dates, utc=True).dt.tz_localize(None).to_numpy()
    starts = np.searchsorted(values, values - np.timedelta64(days, 'D'), side='left')
    return pd.Series(np.arange(len(values)) - starts, index=dates.index, dtype=float)


def team_game_table(game, teams_stats):
    """One row per team per game with opponent columns, sorted chronologically per team."""
    g = game[['game_id', 'season', 'date_time_GMT', 'venue_time_zone_offset', 'home_team_id', 'away_team_id']]
    ts = teams_stats.drop(columns=[c for c in ('season', 'date_time_GMT') if c in teams_stats], errors='ignore')
    ts = ts.merge(g, on='game_id', how='inner')
    opp = ts[['game_id', 'team_id', 'goals', 'shots', 'powerPlayGoals', 'powerPlayOpportunities']].rename(columns={
        'team_id': 'opp_id', 'goals': 'goals_against', 'shots': 'shots_against',
        'powerPlayGoals': 'opp_ppg', 'powerPlayOpportunities': 'opp_ppo'})
    ts = ts.merge(opp, on='game_id')
    ts = ts[ts.team_id != ts.opp_id].copy()
    ts['won'] = ts['won'].map({True: 1, False: 0, 1: 1, 0: 0, 'True': 1, 'False': 0, 'TRUE': 1, 'FALSE': 0})
    ts = ts.dropna(subset=['won'])
    ts['won'] = ts['won'].astype(int)
    return ts.sort_values(['team_id', 'date_time_GMT', 'game_id']).reset_index(drop=True)


def team_families(ts):
    """Per team-game pregame features, grouped by family name -> list of columns."""
    ts = ts.copy()
    by_team = ts.groupby('team_id')
    ts['goal_diff'] = ts.goals - ts.goals_against
    ts['shot_diff'] = ts.shots - ts.shots_against
    fam = {}

    # Rest / schedule / travel (time-zone shift as the travel proxy; no venue coordinates exist).
    rest = by_team['date_time_GMT'].diff().dt.total_seconds().div(86400)
    ts['back_to_back'] = (rest <= 1.1).astype(int)
    ts['games_last_4d'] = by_team['date_time_GMT'].transform(_games_in_prior_days)
    tz = ts['venue_time_zone_offset'].astype(float)
    ts['tz_shift'] = (tz - by_team['venue_time_zone_offset'].shift(1).astype(float)).abs().fillna(0)
    home_tz = tz.where(ts.HoA == 'home')
    ts['home_tz_known'] = home_tz.groupby(ts.team_id).transform(lambda x: x.shift(1).ffill())
    ts['tz_from_home'] = (tz - ts['home_tz_known']).abs().fillna(0)
    fam['rest_travel'] = ['back_to_back', 'games_last_4d', 'tz_shift', 'tz_from_home']

    # Rolling form at several windows plus exponentially decayed form.
    for w in (5, 20):
        ts[f'gd_roll{w}'] = _prior(ts.groupby('team_id')['goal_diff'],
                                   lambda x, w=w: x.rolling(w, min_periods=3).mean())
    for hl in (5, 15):
        ts[f'gd_ewm{hl}'] = _prior(ts.groupby('team_id')['goal_diff'], lambda x, hl=hl: x.ewm(halflife=hl, min_periods=3).mean())
    ts['win_ewm10'] = _prior(ts.groupby('team_id')['won'], lambda x: x.ewm(halflife=10, min_periods=3).mean())
    fam['form_windows'] = ['gd_roll5', 'gd_roll20', 'gd_ewm5', 'gd_ewm15', 'win_ewm10']

    # Special teams over the last 20 games (sums, not mean of ratios).
    grp = ts.groupby('team_id')
    s = lambda col: _prior(grp[col], lambda x: x.rolling(20, min_periods=5).sum())
    ts['pp_pct20'] = s('powerPlayGoals') / s('powerPlayOpportunities').replace(0, np.nan)
    ts['pk_pct20'] = 1 - s('opp_ppg') / s('opp_ppo').replace(0, np.nan)
    fam['special_teams'] = ['pp_pct20', 'pk_pct20']

    # Shot-share proxies (no high-danger / xG data is available live).
    ts['shot_share20'] = s('shots') / (s('shots') + s('shots_against'))
    ts['shot_diff_ewm10'] = _prior(grp['shot_diff'], lambda x: x.ewm(halflife=10, min_periods=3).mean())
    fam['shots'] = ['shot_share20', 'shot_diff_ewm10']

    # Standings strength: points % (OT/SO losses earn a point) and goal difference per game.
    lost_late = (ts.won == 0) & ts.settled_in.isin(['OT', 'SO'])
    ts['points'] = 2 * ts.won + lost_late.astype(int)
    season_grp = ts.groupby(['team_id', 'season'])
    ts['points_pct'] = season_grp['points'].transform(lambda x: x.shift(1).expanding().mean() / 2)
    ts['points_pct'] = ts['points_pct'].fillna(_prior(grp['points'], lambda x: x.rolling(82, min_periods=3).mean() / 2))
    ts['season_gd_pg'] = season_grp['goal_diff'].transform(lambda x: x.shift(1).expanding().mean()).fillna(0)
    fam['standings'] = ['points_pct', 'season_gd_pg']
    return ts, fam


def margin_elo(ts, k=6.0, carry=0.7, home_adv=35, state=None):
    """Goal-margin Elo with regression to the mean between seasons; pregame home-minus-away."""
    home = ts[ts.HoA == 'home'].set_index('game_id')
    away = ts[ts.HoA == 'away'].set_index('game_id')
    games = home[['date_time_GMT', 'season', 'team_id', 'goals', 'won']].join(
        away[['team_id', 'goals']], rsuffix='_a', how='inner').sort_values(['date_time_GMT'])
    ratings, last_season, out = {}, {}, {}
    for gid, r in games.iterrows():
        h, a = pregame_margin_elo(ratings, last_season, r.team_id, r.team_id_a, r.season, carry)
        out[gid] = h - a
        exp = 1 / (1 + 10 ** (-(h + home_adv - a) / 400))
        change = k * np.log1p(max(abs(r.goals - r.goals_a), 1)) * (r.won - exp) * 2
        ratings[r.team_id], ratings[r.team_id_a] = h + change, a - change
    if state is not None:  # ratings after every game, for ServingContext
        state.update(ratings=ratings, last_season=last_season, carry=carry)
    return pd.Series(out, name='diff_margin_elo')


def pregame_margin_elo(ratings, last_season, home, away, season, carry=0.7):
    """Ratings of both teams just before their game (regress to the mean at a new season). Updates the state."""
    for t in (home, away):
        if last_season.get(t) not in (None, season):
            ratings[t] = 1500 + carry * (ratings[t] - 1500)
        last_season[t] = season
    return ratings.get(home, 1500.0), ratings.get(away, 1500.0)


def head_to_head(ts, n=5):
    """Home team's win share in the last ``n`` prior meetings with this opponent (0.5 if none)."""
    home = ts[ts.HoA == 'home'][['game_id', 'date_time_GMT', 'team_id', 'opp_id', 'won']].copy()
    home['pair'] = [tuple(sorted(p)) for p in zip(home.team_id, home.opp_id)]
    home['first_won'] = np.where(home.team_id == [p[0] for p in home.pair], home.won, 1 - home.won)
    home = home.sort_values('date_time_GMT')
    home['first_share'] = home.groupby('pair')['first_won'].transform(lambda x: x.shift(1).rolling(n, min_periods=1).mean())
    share = np.where(home.team_id == [p[0] for p in home.pair], home.first_share, 1 - home.first_share)
    return pd.Series(np.nan_to_num(share - 0.5, nan=0.0), index=home.game_id.values, name='h2h_home_share')


def goalie_frames(game, goalie_stats):
    """Starter rows (most TOI) with prior-only GSAx-per-shot form and rest."""
    gs = goalie_stats.merge(game[['game_id', 'date_time_GMT']], on='game_id')
    st = gs.sort_values('timeOnIce', ascending=False).drop_duplicates(['game_id', 'team_id']).copy()
    st = st.sort_values(['date_time_GMT', 'game_id', 'team_id'], kind='mergesort')  # same order in every history
    st['shots'] = st['shots'].astype(float)
    league_sv = (st.saves.cumsum().shift(1) / st.shots.cumsum().shift(1)).fillna(0.905)
    st['gsax'] = st.saves - league_sv * st.shots
    st = st.sort_values(['player_id', 'date_time_GMT'])
    g = st.groupby('player_id')
    st['gsax_ps20'] = (g['gsax'].transform(lambda x: x.shift(1).rolling(20, min_periods=3).sum())
                       / g['shots'].transform(lambda x: x.shift(1).rolling(20, min_periods=3).sum()))
    st['goalie_rest'] = g['date_time_GMT'].diff().dt.total_seconds().div(86400).clip(upper=14).fillna(14)
    # Team-level: share of this goalie among the team's last 10 starts (backup flag), prior only.
    st = st.sort_values(['team_id', 'date_time_GMT'])
    st['start_share10'] = st.groupby('team_id')['player_id'].transform(
        lambda ids: pd.Series([(ids.iloc[max(0, i - 10):i] == ids.iloc[i]).mean() if i else 0.0
                               for i in range(len(ids))], index=ids.index))
    return st


def goalie_features(data, st):
    """Return (deployable team-goalie columns, oracle actual-starter columns) for each game."""
    out = data[['game_id', 'date_time_GMT', 'home_team_id', 'away_team_id']].copy()
    # Deployable: the team's most recent starter BEFORE this game (what the live service knows).
    src = st.sort_values('date_time_GMT')
    # Their GSAx form *including* that last start (it finished before this game).
    src = src.assign(gsax_incl=(src.groupby('player_id')['gsax'].transform(lambda x: x.rolling(20, min_periods=3).sum())
                                / src.groupby('player_id')['shots'].transform(lambda x: x.rolling(20, min_periods=3).sum())))
    team_sv = (src.groupby('team_id')['saves'].transform(lambda x: x.rolling(20, min_periods=5).sum())
               / src.groupby('team_id')['shots'].transform(lambda x: x.rolling(20, min_periods=5).sum()))
    src = src.assign(team_sv20=team_sv)
    oracle = st.set_index(['game_id', 'team_id'])[['gsax_ps20', 'goalie_rest', 'start_share10']]
    for side in ('home', 'away'):
        tgt = out[['date_time_GMT', side + '_team_id']].rename(columns={side + '_team_id': 'team_id'})
        tgt = tgt.assign(i=tgt.index).sort_values('date_time_GMT')
        prior = pd.merge_asof(tgt, src[['date_time_GMT', 'team_id', 'gsax_incl', 'team_sv20']], on='date_time_GMT',
                              by='team_id', allow_exact_matches=False, direction='backward').set_index('i')
        out[side + '_last_gsax'] = prior['gsax_incl']
        out[side + '_team_sv20'] = prior['team_sv20']
        o = oracle.reindex(pd.MultiIndex.from_arrays([out.game_id, out[side + '_team_id']]))
        out[side + '_starter_gsax'] = o['gsax_ps20'].to_numpy()
        out[side + '_starter_rest'] = o['goalie_rest'].to_numpy()
        out[side + '_starter_share'] = o['start_share10'].to_numpy()
    res = pd.DataFrame({'game_id': out.game_id})
    for c in ('last_gsax', 'team_sv20', 'starter_gsax', 'starter_rest', 'starter_share'):
        res['diff_' + c] = (out['home_' + c] - out['away_' + c]).to_numpy()
    res = res.fillna(0.0)
    return res, ['diff_last_gsax', 'diff_team_sv20'], ['diff_starter_gsax', 'diff_starter_rest', 'diff_starter_share']


def add_families(data, game, teams_stats, goalie_stats):
    """Attach every family's diff columns to the production dataset. Returns (data, families)."""
    ts, fam_team = team_families(team_game_table(game, teams_stats))
    families = {}
    for name, cols in fam_team.items():
        for side in ('home', 'away'):
            part = ts[ts.HoA == side][['game_id'] + cols].rename(columns={c: f'{side}_{c}' for c in cols})
            data = data.merge(part, on='game_id', how='left')
        families[name] = []
        for c in cols:
            data[f'diff_{c}'] = data[f'home_{c}'] - data[f'away_{c}']
            families[name].append(f'diff_{c}')
        if name == 'rest_travel':
            families[name] += ['home_back_to_back', 'away_back_to_back']
    elo = margin_elo(ts).rename_axis('game_id').reset_index()
    data = data.merge(elo, on='game_id', how='left')
    families['elo_variants'] = ['diff_margin_elo']
    h2h = head_to_head(ts).rename_axis('game_id').reset_index()
    data = data.merge(h2h, on='game_id', how='left')
    families['head_to_head'] = ['h2h_home_share']
    gf, deploy, oracle = goalie_features(data, goalie_frames(game, goalie_stats))
    data = data.merge(gf, on='game_id', how='left')
    families['goalie_team'], families['goalie_oracle'] = deploy, oracle
    return data, families


# --------------------------------------------------------------------------------------------------------------
# Live winner model: context inputs (adopted after docs/WIN_MODEL_DIAGNOSIS_2026_12.md; walk-forward held-out test).
CONTEXT_VERSION = 'context_v1'
CONTEXT_FAMILIES = ('rest_travel', 'goalie_team', 'elo_variants', 'shots', 'standings')
CONTEXT_COLUMNS = ['diff_back_to_back', 'diff_games_last_4d', 'diff_tz_shift', 'diff_tz_from_home',
                   'home_back_to_back', 'away_back_to_back', 'diff_last_gsax', 'diff_team_sv20', 'diff_margin_elo',
                   'diff_shot_share20', 'diff_shot_diff_ewm10', 'diff_points_pct', 'diff_season_gd_pg']


def with_context(feature_version):
    """Bundle feature version for a base version plus the context inputs, e.g. 'tie_aware_elo_v2+context_v1'."""
    return f'{feature_version}+{CONTEXT_VERSION}'


def uses_context(feature_version):
    return CONTEXT_VERSION in str(feature_version or '').split('+')[1:]


def base_version(feature_version):
    return str(feature_version).split('+')[0]


def add_context(data, game, teams_stats, goalie_stats):
    """Training rows plus CONTEXT_COLUMNS (no prior value -> neutral 0, exactly as in the walk-forward study)."""
    version = data.attrs.get('feature_version')
    out, families = add_families(data, game, teams_stats, goalie_stats)
    columns = [c for name in CONTEXT_FAMILIES for c in families[name]]
    if columns != CONTEXT_COLUMNS:
        raise RuntimeError('Context input recipe changed; keep the current model.')
    out[CONTEXT_COLUMNS] = out[CONTEXT_COLUMNS].astype(float).fillna(0.0)
    out.attrs = {**data.attrs, 'feature_version': with_context(version)}
    return out


def _season(start):
    year = start.year if start.month >= 7 else start.year - 1
    return year * 10000 + year + 1


class ServingContext:
    """CONTEXT_COLUMNS for a game that has not been played yet.

    The upcoming game is added as one extra row (results unknown, filled with placeholders) to the completed history,
    then the training functions above run unchanged. Every family only looks at EARLIER games of each team, so the
    placeholders never reach the extra row's own values. test_win_context.py checks training/serving equality.
    """

    def __init__(self, game, teams_stats, goalie_stats):
        self.game, self.teams, self.goalies = game, teams_stats, goalie_stats
        self.cutoff = game['date_time_GMT'].max()
        self._cache, self._lock = {}, threading.Lock()
        self.starters = goalie_frames(game, goalie_stats)
        self.elo = {}
        margin_elo(team_game_table(game, teams_stats), state=self.elo)
        # Venue time-zone offset: the home team's latest recorded home game (the API-era history stores none, so
        # this is NaN there and the travel inputs stay 0, exactly as in training).
        latest = game.sort_values('date_time_GMT').groupby('home_team_id').tail(1)
        self.venue_offset = dict(zip(latest['home_team_id'], latest['venue_time_zone_offset'].astype(float)))
        # clean_v1 winner bundles only (nhl_winner_feed): {home_team_id: IANA zone}; the upcoming game's offset is then
        # the home venue's real, daylight-saving-aware offset at puck drop, as stored in training. Empty = unchanged.
        self.venue_time_zones = {}

    def row(self, home_id, away_id, start, venue_offset=None, season=None):
        key = (int(home_id), int(away_id), str(start), venue_offset, season)
        with self._lock:
            if key in self._cache:
                return dict(self._cache[key])
        values = self._row(home_id, away_id, start, venue_offset, season)
        with self._lock:
            if len(self._cache) >= 512:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = values
        return dict(values)

    def _row(self, home_id, away_id, start, venue_offset=None, season=None):
        start = pd.Timestamp(start)
        start = start.tz_localize('UTC') if start.tzinfo is None else start.tz_convert('UTC')
        game, teams, goalies, starters, elo = self.game, self.teams, self.goalies, self.starters, self.elo
        if start <= self.cutoff:  # an earlier date: only games finished before it may be used
            game = game[game['date_time_GMT'] < start]
            ids = set(game['game_id'])
            teams, goalies = teams[teams['game_id'].isin(ids)], goalies[goalies['game_id'].isin(ids)]
            starters, elo = goalie_frames(game, goalies), {}
            margin_elo(team_game_table(game, teams), state=elo)
        season = _season(start) if season is None else int(season)
        if venue_offset is None and home_id in self.venue_time_zones:
            from nhl_winner_feed import venue_offset_at
            venue_offset = venue_offset_at(self.venue_time_zones[home_id], start)
        offset = self.venue_offset.get(home_id, np.nan) if venue_offset is None else float(venue_offset)
        involved = game[game['home_team_id'].isin([home_id, away_id]) | game['away_team_id'].isin([home_id, away_id])]
        pseudo_game = pd.DataFrame([{'game_id': -1, 'season': season, 'date_time_GMT': start,
                                     'venue_time_zone_offset': offset, 'home_team_id': home_id, 'away_team_id': away_id}])
        pseudo_teams = pd.DataFrame([{'game_id': -1, 'team_id': team, 'HoA': side, 'won': 0, 'settled_in': 'REG',
                                      'goals': 0, 'shots': 0, 'powerPlayGoals': 0, 'powerPlayOpportunities': 0}
                                     for team, side in ((home_id, 'home'), (away_id, 'away'))])
        frame = pd.concat([involved, pseudo_game], ignore_index=True)
        stats = pd.concat([teams[teams['game_id'].isin(set(involved['game_id']))], pseudo_teams], ignore_index=True)
        ts, families = team_families(team_game_table(frame, stats))
        upcoming = ts[ts['game_id'] == -1].set_index('HoA')
        values = {}
        for name in ('rest_travel', 'shots', 'standings'):
            for column in families[name]:
                values['diff_' + column] = upcoming.at['home', column] - upcoming.at['away', column]
        values['home_back_to_back'] = upcoming.at['home', 'back_to_back']
        values['away_back_to_back'] = upcoming.at['away', 'back_to_back']
        h, a = pregame_margin_elo(dict(elo.get('ratings', {})), dict(elo.get('last_season', {})),
                                  home_id, away_id, season, elo.get('carry', 0.7))
        values['diff_margin_elo'] = h - a
        goalie, _, _ = goalie_features(pseudo_game[['game_id', 'date_time_GMT', 'home_team_id', 'away_team_id']], starters)
        for column in ('diff_last_gsax', 'diff_team_sv20'):
            values[column] = goalie[column].iloc[0]
        return {column: (0.0 if pd.isna(values[column]) else float(values[column])) for column in CONTEXT_COLUMNS}
