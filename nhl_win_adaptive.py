"""Adaptive winner-model inputs (24 Dec 2026): season-aware home advantage and faster team strength.

Why (docs/MODEL_FIX_2026_12.md):
  * The live logistic model learns home advantage once, as its intercept, from every season since 2009 with equal
    weight (home won ~54-56% then). This season home teams win ~52%, so the model over-picks the home side.
  * Team strength moves slowly: Elo K=20 with no regression between seasons (NHL.py), 10-game rolling means, and an
    82-game rolling win%; teams that changed a lot over the summer stay mis-rated for months.

Every input uses only games that finished on an EARLIER day than the game it describes.
  season_home_logit   logit of this season's home-win rate so far, shrunk toward last season's rate (150 games)
  diff_elo_fast       goal-margin Elo, K=10, 50% regression to the mean each new season, adaptive home edge
  diff_gd_ewm_season  exponentially weighted goal difference, this season only (half-life 6 games)
  diff_last10_win     win share over the last 10 games
  diff_pp_ewm / diff_pk_ewm   power-play % and penalty-kill % (EW, half-life 15 games)
  diff_sv_ewm         team save % (EW, half-life 10 games) -- goalie quality of recent starters
  diff_shot_share_ewm shot share (EW, half-life 10 games) -- an expected-goals proxy
"""
import numpy as np
import pandas as pd

HOME_COLUMNS = ['season_home_logit']
FAST_COLUMNS = ['diff_elo_fast', 'diff_gd_ewm_season', 'diff_last10_win']
EXTRA_COLUMNS = ['diff_pp_ewm', 'diff_pk_ewm', 'diff_sv_ewm', 'diff_shot_share_ewm']
ALL_COLUMNS = HOME_COLUMNS + FAST_COLUMNS + EXTRA_COLUMNS
HOME_PRIOR_GAMES, LONG_RUN_HOME = 150.0, 0.54
ELO_K, ELO_CARRY = 10.0, 0.5


def _logit(p):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    return np.log(p / (1 - p))


def team_games(game, teams):
    """One row per team per game with its opponent's numbers; sorted by date."""
    g = game.drop_duplicates('game_id').set_index('game_id')[['season', 'date_time_GMT']]
    t = teams[['game_id', 'team_id', 'HoA', 'won', 'goals', 'shots', 'powerPlayOpportunities', 'powerPlayGoals']]
    t = t.join(g, on='game_id')
    opp = t[['game_id', 'team_id', 'goals', 'shots', 'powerPlayOpportunities', 'powerPlayGoals']].rename(
        columns=lambda c: c if c == 'game_id' else 'opp_' + c)
    t = t.merge(opp, on='game_id')
    t = t[t.team_id != t.opp_team_id].copy()
    t['day'] = pd.to_datetime(t.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    return t.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)


def _ewm_prior(t, value, half_life, by):
    """EW mean of earlier games only (shift(1) first, so the game itself never counts)."""
    return t.groupby(by)[value].transform(lambda x: x.shift(1).ewm(halflife=half_life, min_periods=1).mean())


def season_home_rates(game):
    """{(season, day): home-win rate known before `day`, shrunk to the previous season's final rate}."""
    g = game.drop_duplicates('game_id').copy()
    g = g[g.home_goals != g.away_goals]
    g['day'] = pd.to_datetime(g.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    g['home_win'] = (g.home_goals > g.away_goals).astype(float)
    out, prior = {}, LONG_RUN_HOME
    for season, s in g.sort_values('day').groupby('season'):
        daily = s.groupby('day').home_win.agg(['sum', 'size'])
        wins = games = 0.0
        for day, row in daily.iterrows():
            out[(season, day)] = (wins + HOME_PRIOR_GAMES * prior) / (games + HOME_PRIOR_GAMES)
            wins, games = wins + row['sum'], games + row['size']
        out[(season, 'next')] = (wins + HOME_PRIOR_GAMES * prior) / (games + HOME_PRIOR_GAMES)
        prior = .5 * LONG_RUN_HOME + .5 * (wins / games if games else LONG_RUN_HOME)
        out[('prior', season + 10001)] = prior
    return out


def home_rate(rates, season, day):
    if (season, day) in rates:
        return rates[(season, day)]
    known = [d for (s, d) in rates if s == season and d != 'next' and d < day]
    if known:
        return rates[(season, 'next')]
    return rates.get(('prior', season), LONG_RUN_HOME)


def fast_elo(game, rates, state=None):
    """Pregame home-minus-away margin Elo; ratings updated after each day's games."""
    g = game.drop_duplicates('game_id').copy()
    g = g[g.home_goals != g.away_goals]
    g['day'] = pd.to_datetime(g.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    ratings, last_season, out = {}, {}, {}
    for _, r in g.sort_values(['date_time_GMT', 'game_id']).iterrows():
        for team in (r.home_team_id, r.away_team_id):
            if last_season.get(team) not in (None, r.season):
                ratings[team] = 1500 + ELO_CARRY * (ratings[team] - 1500)
            last_season[team] = r.season
        h, a = ratings.get(r.home_team_id, 1500.0), ratings.get(r.away_team_id, 1500.0)
        out[r.game_id] = h - a
        edge = 400 * np.log10(home_rate(rates, r.season, r.day) / (1 - home_rate(rates, r.season, r.day)))
        expected = 1 / (1 + 10 ** (-(h + edge - a) / 400))
        won = float(r.home_goals > r.away_goals)
        change = ELO_K * np.log1p(abs(r.home_goals - r.away_goals)) * (won - expected) * 2
        ratings[r.home_team_id], ratings[r.away_team_id] = h + change, a - change
    if state is not None:
        state.update(ratings=ratings, last_season=last_season)
    return out


def team_table(game, teams):
    t = team_games(game, teams)
    t['gd'] = t.goals - t.opp_goals
    t['gd_ewm_season'] = _ewm_prior(t, 'gd', 6, ['team_id', 'season']).fillna(0.0)
    t['last10_win'] = t.groupby('team_id').won.transform(lambda x: x.shift(1).rolling(10, min_periods=1).mean()).fillna(.5)
    for name, num, den, hl in (('pp', 'powerPlayGoals', 'powerPlayOpportunities', 15),
                               ('pk', 'opp_powerPlayGoals', 'opp_powerPlayOpportunities', 15)):
        t[name + '_n'], t[name + '_d'] = _ewm_prior(t, num, hl, 'team_id'), _ewm_prior(t, den, hl, 'team_id')
        t[name + '_ewm'] = (t[name + '_n'] / t[name + '_d'].replace(0, np.nan))
    t['pk_ewm'] = 1 - t['pk_ewm']
    t['ga'], t['sa'] = t.opp_goals.astype(float), t.opp_shots.astype(float)
    t['sv_ewm'] = 1 - _ewm_prior(t, 'ga', 10, 'team_id') / _ewm_prior(t, 'sa', 10, 'team_id').replace(0, np.nan)
    t['share'] = t.shots / (t.shots + t.opp_shots).replace(0, np.nan)
    t['shot_share_ewm'] = _ewm_prior(t, 'share', 10, 'team_id')
    # Same-day doubles cannot happen in the NHL, so shift(1) already means "an earlier day".
    return t


def add_adaptive(rows, game, teams, goalies=None):
    """Training rows plus ALL_COLUMNS (missing early values -> neutral 0)."""
    rows = rows.copy()
    rates = season_home_rates(game)
    day = pd.to_datetime(rows.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    rows['season_home_logit'] = [_logit(home_rate(rates, s, d)) for s, d in zip(rows.season, day)]
    elo = fast_elo(game, rates)
    rows['diff_elo_fast'] = rows.game_id.map(elo).astype(float)
    t = team_table(game, teams).set_index(['game_id', 'team_id'])
    for col in ('gd_ewm_season', 'last10_win', 'pp_ewm', 'pk_ewm', 'sv_ewm', 'shot_share_ewm'):
        h = t[col].reindex(pd.MultiIndex.from_arrays([rows.game_id, rows.home_team_id])).to_numpy()
        a = t[col].reindex(pd.MultiIndex.from_arrays([rows.game_id, rows.away_team_id])).to_numpy()
        rows['diff_' + col] = h - a
    rows[ALL_COLUMNS] = rows[ALL_COLUMNS].astype(float).fillna(0.0)
    return rows
