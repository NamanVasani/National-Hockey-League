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
import threading

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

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


# ------------------------------------------------------------------------------------------ live wiring (24 Dec)
# The NEW winner recipe of docs/MODEL_FIX_2026_12.md as a live model version:
#   inputs  = production + context inputs + ALL_COLUMNS above
#   model   = scaled logistic regression, C=0.03, seasons weighted by age (half-life 4 seasons)
# C and the half-life were chosen on 2024-25 only (docs/model_fix_2026_12.json "tuning").
ADAPTIVE_VERSION = 'adaptive_v1'
SEASON_KEY = 'season_weight_key'   # start year of the game's season; used ONLY for the sample weights, never an input
NEW_C, NEW_HALF_LIFE_SEASONS = 0.03, 4.0


def uses_adaptive(feature_version):
    return ADAPTIVE_VERSION in str(feature_version or '').split('+')


def with_adaptive(feature_version):
    """'tie_aware_elo_v2+context_v1' -> 'tie_aware_elo_v2+context_v1+adaptive_v1'."""
    return feature_version if uses_adaptive(feature_version) else f'{feature_version}+{ADAPTIVE_VERSION}'


def season_of(start):
    """Season code (e.g. 20262027) of a puck-drop time, using the New York calendar day."""
    day = pd.Timestamp(start)
    day = (day.tz_localize('UTC') if day.tzinfo is None else day).tz_convert('America/New_York')
    year = day.year if day.month >= 7 else day.year - 1
    return year * 10000 + year + 1


def add_adaptive_inputs(data, game, teams):
    """Training rows (NHL.assemble_dataset [+ context]) plus ALL_COLUMNS and SEASON_KEY; marks the feature version."""
    version = data.attrs.get('feature_version')
    out = add_adaptive(data, game, teams)
    out[SEASON_KEY] = (out['season'] // 10000).astype(float)
    out.attrs = {**data.attrs, 'feature_version': with_adaptive(version)}
    return out


class SeasonWeightedLogistic(BaseEstimator, ClassifierMixin):
    """StandardScaler + LogisticRegression where newer seasons count more: weight = 0.5 ** (age / half_life).

    The LAST input column must be SEASON_KEY (NHL.model_inputs puts it there). It sets the weights and is dropped
    before scaling, so the season itself is never a model input. Age is measured from the newest season in the
    training rows, so every ordinary refit (daily learning, promotion checks) uses the same weighting automatically.
    """

    def __init__(self, C=NEW_C, half_life_seasons=NEW_HALF_LIFE_SEASONS, max_iter=3000):
        self.C, self.half_life_seasons, self.max_iter = C, half_life_seasons, max_iter

    @staticmethod
    def _split(X):
        values = np.asarray(X, dtype=float)
        if hasattr(X, 'columns') and list(X.columns)[-1] != SEASON_KEY:
            raise ValueError(f'The last input column must be {SEASON_KEY}.')
        return values[:, :-1], values[:, -1]

    def fit(self, X, y, sample_weight=None):
        features, season = self._split(X)
        weight = np.power(.5, (season.max() - season) / self.half_life_seasons) if self.half_life_seasons else None
        if sample_weight is not None:
            weight = np.asarray(sample_weight, float) * (1.0 if weight is None else weight)
        self.pipeline_ = make_pipeline(StandardScaler(), LogisticRegression(C=self.C, max_iter=self.max_iter))
        self.pipeline_.fit(features, np.asarray(y), logisticregression__sample_weight=weight)
        self.classes_ = self.pipeline_.classes_
        return self

    def predict_proba(self, X):
        return self.pipeline_.predict_proba(self._split(X)[0])

    def predict(self, X):
        return self.classes_[self.predict_proba(X).argmax(axis=1)]


def _team_next_values(t, season):
    """{team_id: values for the team's NEXT game} -- exactly what team_table gives a row after all of t's games."""
    out = {}
    for team, s in t.groupby('team_id', sort=False):
        current = s[s.season == season]
        pp = s.powerPlayGoals.ewm(halflife=15, min_periods=1).mean().iloc[-1] / \
            (s.powerPlayOpportunities.ewm(halflife=15, min_periods=1).mean().iloc[-1] or np.nan)
        pk = s.opp_powerPlayGoals.ewm(halflife=15, min_periods=1).mean().iloc[-1] / \
            (s.opp_powerPlayOpportunities.ewm(halflife=15, min_periods=1).mean().iloc[-1] or np.nan)
        sa = s.opp_shots.astype(float).ewm(halflife=10, min_periods=1).mean().iloc[-1]
        ga = s.opp_goals.astype(float).ewm(halflife=10, min_periods=1).mean().iloc[-1]
        share = (s.shots / (s.shots + s.opp_shots).replace(0, np.nan)).ewm(halflife=10, min_periods=1).mean().iloc[-1]
        out[team] = {
            'gd_ewm_season': ((current.goals - current.opp_goals).ewm(halflife=6, min_periods=1).mean().iloc[-1]
                              if len(current) else 0.0),
            'last10_win': s.won.astype(float).rolling(10, min_periods=1).mean().iloc[-1],
            'pp_ewm': pp, 'pk_ewm': 1 - pk, 'sv_ewm': 1 - ga / sa if sa else np.nan, 'shot_share_ewm': share}
    return out


class AdaptiveServing:
    """ALL_COLUMNS (+ SEASON_KEY) for a game that has not been played yet, from finished games on EARLIER days only.

    Same formulas as add_adaptive (training); test_live_model_switch.py checks serving == training on past games.
    """

    def __init__(self, game, teams):
        self.game, self.teams = game, teams
        self.last_day = pd.to_datetime(game.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date.max()
        self._state = self._build(game, teams)
        self._cache, self._lock = {}, threading.Lock()

    @staticmethod
    def _build(game, teams):
        rates, elo = season_home_rates(game), {}
        fast_elo(game, rates, state=elo)
        return {'rates': rates, 'elo': elo, 't': team_games(game, teams), 'next': {}}

    def row(self, home_id, away_id, start, season=None):
        start = pd.Timestamp(start)
        start = start.tz_localize('UTC') if start.tzinfo is None else start.tz_convert('UTC')
        day = start.tz_convert('America/New_York').date()
        season = season_of(start) if season is None else int(season)
        key = (int(home_id), int(away_id), day, season)
        with self._lock:
            if key in self._cache:
                return dict(self._cache[key])
        state = self._state
        if day <= self.last_day:  # an earlier date (backtests): only games finished before that day may be used
            days = pd.to_datetime(self.game.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
            game = self.game[days < day]
            state = self._build(game, self.teams[self.teams.game_id.isin(set(game.game_id))])
        if season not in state['next']:
            state['next'][season] = _team_next_values(state['t'], season)
        nxt = state['next'][season]
        ratings, last_season = state['elo'].get('ratings', {}), state['elo'].get('last_season', {})

        def rating(team):
            value = ratings.get(team, 1500.0)
            return 1500 + ELO_CARRY * (value - 1500) if last_season.get(team) not in (None, season) else value
        values = {'season_home_logit': float(_logit(home_rate(state['rates'], season, day))),
                  'diff_elo_fast': rating(home_id) - rating(away_id)}
        for col in ('gd_ewm_season', 'last10_win', 'pp_ewm', 'pk_ewm', 'sv_ewm', 'shot_share_ewm'):
            h, a = nxt.get(home_id, {}).get(col, np.nan), nxt.get(away_id, {}).get(col, np.nan)
            values['diff_' + col] = h - a
        values = {c: (0.0 if pd.isna(values[c]) else float(values[c])) for c in ALL_COLUMNS}
        values[SEASON_KEY] = float(season // 10000)
        with self._lock:
            if len(self._cache) >= 512:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = values
        return dict(values)
