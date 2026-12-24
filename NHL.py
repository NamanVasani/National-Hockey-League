"""
NHL Game Outcome Predictor — Full Pipeline
============================================
Steps: 1) Load & merge  2) Clean  3) Feature engineer  4) Train/evaluate  5) Predict matchups

Run from any directory:
  python NHL.py --home COL --away VGK
"""

import argparse
import hashlib
from pathlib import Path
import warnings

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
import joblib
from sklearn.base import clone
from model_selection import select_models
from nhl_context_features import CONTEXT_COLUMNS, uses_context
from nhl_win_adaptive import ALL_COLUMNS as ADAPTIVE_COLUMNS, SEASON_KEY, uses_adaptive

from update_data import current_season, fetch_schedule, regular_season_rows

PROJECT_DIR = Path(__file__).resolve().parent

ROLL_WINDOW = 10  # games of history used for "recent form"
ELO_K = 20
ELO_HOME_ADVANTAGE = 35
BASE_STATS = ['goals', 'shots', 'hits', 'pim', 'powerPlayOpportunities', 'powerPlayGoals',
              'faceOffWinPercentage', 'giveaways', 'takeaways', 'blocked', 'won']
TEAM_FORM_FEATURES = [f'roll_{c}' for c in BASE_STATS] + [
    'season_win_pct', 'days_rest', 'pregame_elo'
]
FEATURE_VERSION = 'tie_aware_elo_v2'


# =========================================================
# STEP 1: LOAD + CLEAN
# =========================================================
def load_and_clean(data_dir=PROJECT_DIR):
    data_dir = Path(data_dir)
    # Remove identical rows, but never silently choose between conflicting results.
    game = pd.read_csv(data_dir / 'game.csv').drop_duplicates()
    if game['game_id'].isna().any() or game.duplicated('game_id').any():
        raise ValueError('Conflicting game rows; refusing to choose an arbitrary result.')
    game = regular_season_rows(game)
    game['date_time_GMT'] = pd.to_datetime(game['date_time_GMT'], utc=True)
    if game['date_time_GMT'].isna().any():
        raise ValueError('Game start dates must be known.')
    game = game.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)

    # game_teams_stats.csv also had exact duplicate rows -> drop_duplicates() (no subset = full-row dedupe)
    game_ids = set(game['game_id'])
    teams_stats = pd.read_csv(data_dir / 'game_teams_stats.csv').drop_duplicates()
    teams_stats = teams_stats[teams_stats['game_id'].isin(game_ids)].copy()
    goalie_stats = pd.read_csv(data_dir / 'game_goalie_stats.csv').drop_duplicates()
    goalie_stats = goalie_stats[goalie_stats['game_id'].isin(game_ids)].copy()
    for frame, keys, name in ((teams_stats, ['game_id', 'team_id'], 'Team'),
                             (goalie_stats, ['game_id', 'team_id', 'player_id'], 'Goalie')):
        if frame[keys].isna().any().any() or frame.duplicated(keys).any():
            raise ValueError(f'{name} rows require unique, nonmissing identifiers.')
    # Keep genuine unknowns missing; never invent historical faceoff or turnover values.
    for frame, columns in ((teams_stats, BASE_STATS[:-1]),
                           (goalie_stats, ['shots', 'saves', 'evenShotsAgainst',
                            'powerPlayShotsAgainst', 'shortHandedShotsAgainst',
                            'savePercentage', 'evenStrengthSavePercentage', 'powerPlaySavePercentage'])):
        for column in columns:
            frame[column] = pd.to_numeric(frame[column], errors='raise')
            known = frame[column].dropna()
            if not np.isfinite(known).all() or known.lt(0).any():
                raise ValueError(f'Invalid numerical statistics in {column}.')
            if ('Percentage' in column) and known.gt(100).any():
                raise ValueError(f'{column} must be between 0 and 100.')
    components = goalie_stats[['evenShotsAgainst', 'powerPlayShotsAgainst',
                               'shortHandedShotsAgainst']].sum(axis=1, min_count=3)
    recover = goalie_stats['shots'].isna() & components.ge(goalie_stats['saves'])
    goalie_stats.loc[recover, 'shots'] = components[recover]
    if goalie_stats['shots'].lt(goalie_stats['saves']).any():
        raise ValueError('Goalie saves cannot exceed shots against.')
    team_info = pd.read_csv(data_dir / 'team_info.csv')

    return game, teams_stats, goalie_stats, team_info


# =========================================================
# STEP 2: MERGE + FEATURE ENGINEER (team rolling form)
# =========================================================
def build_team_features(game, teams_stats, *, feature_version=FEATURE_VERSION):
    if feature_version not in ('legacy_v1', FEATURE_VERSION):
        raise ValueError(f'Unsupported pregame feature version: {feature_version}')
    # Pull each game's date/season onto the team-stats table so we can sort a team's
    # games chronologically (required for rolling averages to make sense).
    teams_stats = teams_stats.merge(
        game[['game_id', 'date_time_GMT', 'season', 'type']], on='game_id', how='left',
        validate='many_to_one'
    )
    teams_stats = teams_stats.sort_values(['team_id', 'date_time_GMT']).reset_index(drop=True)
    # Robust bool->int cast: astype(bool).astype(int) on a column containing NaN silently
    # turns NaN into True (1) because bool(nan) == True in Python. Map explicitly instead,
    # then drop any row where the result truly couldn't be determined.
    teams_stats['won'] = teams_stats['won'].map(
        {True: 1, False: 0, 1: 1, 0: 0, 'TRUE': 1, 'FALSE': 0, 'True': 1, 'False': 0})
    if teams_stats['won'].isna().any():
        n_bad = teams_stats['won'].isna().sum()
        print(f"WARNING: dropping {n_bad} rows with unparseable 'won' value")
        teams_stats = teams_stats.dropna(subset=['won']).reset_index(drop=True)
    teams_stats['won'] = teams_stats['won'].astype(int)

    # Rolling average of last N games, per team.
    # .shift(1) BEFORE .rolling() is critical: it excludes the current game from its own
    # "pre-game form" feature, preventing data leakage (model would otherwise see the future).
    for col in BASE_STATS:
        teams_stats[f'roll_{col}'] = (
            teams_stats.groupby('team_id')[col]
            .transform(lambda x: x.shift(1).rolling(ROLL_WINDOW, min_periods=3).mean())
        )

    # Season-to-date win% (shifted to avoid leakage). At the start of a season,
    # fall back to the previous 82 games rather than dropping live early-season games.
    teams_stats['season_win_pct'] = (
        teams_stats.groupby(['team_id', 'season'])['won']
        .transform(lambda x: x.shift(1).expanding(min_periods=1).mean())
    )
    prior_form = teams_stats.groupby('team_id')['won'].transform(
        lambda x: x.shift(1).rolling(82, min_periods=3).mean())
    teams_stats['season_win_pct'] = teams_stats['season_win_pct'].fillna(prior_form)

    # Rest is known before puck drop; cap long off-season gaps so they cannot dominate.
    teams_stats['days_rest'] = (
        teams_stats.groupby('team_id')['date_time_GMT'].diff().dt.total_seconds().div(86400)
        .clip(lower=0, upper=14).fillna(7)
    )

    # Pregame Elo is updated strictly after each result, so the current result never leaks in.
    ratings = {}
    pregame_elo = pd.Series(index=teams_stats.index, dtype=float)
    postgame_elo = pd.Series(index=teams_stats.index, dtype=float)
    ordered = teams_stats.sort_values(['date_time_GMT', 'game_id'])
    for _, pair in ordered.groupby('game_id', sort=False):
        if len(pair) != 2 or set(pair['HoA']) != {'home', 'away'}:
            continue
        home_index = pair.index[pair['HoA'] == 'home'][0]
        away_index = pair.index[pair['HoA'] == 'away'][0]
        home_id, away_id = pair.loc[home_index, 'team_id'], pair.loc[away_index, 'team_id']
        home_elo, away_elo = ratings.get(home_id, 1500.0), ratings.get(away_id, 1500.0)
        pregame_elo.loc[[home_index, away_index]] = [home_elo, away_elo]
        expected_home = 1 / (1 + 10 ** (-(home_elo + ELO_HOME_ADVANTAGE - away_elo) / 400))
        home_result = float(pair.loc[home_index, 'won'])
        if feature_version == FEATURE_VERSION:
            wins = pair['won'].sum()
            if wins == 0 and pair.loc[home_index, 'goals'] == pair.loc[away_index, 'goals']:
                home_result = .5
            elif wins != 1:
                raise ValueError('Elo requires one winner or a verified tied game.')
        change = ELO_K * (home_result - expected_home)
        ratings[home_id], ratings[away_id] = home_elo + change, away_elo - change
        postgame_elo.loc[[home_index, away_index]] = [ratings[home_id], ratings[away_id]]
    teams_stats['pregame_elo'] = pregame_elo
    teams_stats['postgame_elo'] = postgame_elo
    teams_stats.attrs['feature_version'] = feature_version

    return teams_stats


# =========================================================
# STEP 3: MERGE + FEATURE ENGINEER (starting goalie form)
# =========================================================
def build_goalie_features(game, goalie_stats):
    goalie_stats = goalie_stats.merge(game[['game_id', 'date_time_GMT', 'season']], on='game_id', how='left')

    # "Starting goalie" = whoever logged the most time-on-ice for that team in that game
    # (backups sometimes appear in the data with only a few minutes played).
    goalie_stats = goalie_stats.sort_values('timeOnIce', ascending=False)
    starters = goalie_stats.drop_duplicates(subset=['game_id', 'team_id'], keep='first').copy()
    starters = starters.sort_values(['player_id', 'date_time_GMT']).reset_index(drop=True)

    # Rolling save% over goalie's last 10 starts, shifted to avoid leakage
    starters['roll_save_pct'] = (
        starters.groupby('player_id')['savePercentage']
        .transform(lambda x: x.shift(1).rolling(10, min_periods=3).mean())
    )
    starters['roll_even_save_pct'] = (
        starters.groupby('player_id')['evenStrengthSavePercentage']
        .transform(lambda x: x.shift(1).rolling(10, min_periods=3).mean())
    )
    # Fallback to career-to-date save% for goalies without 3+ recent starts yet
    starters['career_save_pct'] = (
        starters.groupby('player_id')['savePercentage']
        .transform(lambda x: x.shift(1).expanding(min_periods=1).mean())
    )
    starters['career_even_save_pct'] = (
        starters.groupby('player_id')['evenStrengthSavePercentage']
        .transform(lambda x: x.shift(1).expanding(min_periods=1).mean())
    )
    starters['roll_save_pct'] = starters['roll_save_pct'].fillna(starters['career_save_pct'])
    starters['roll_even_save_pct'] = starters['roll_even_save_pct'].fillna(starters['career_even_save_pct'])
    chronological = starters.sort_values('date_time_GMT')
    league_save_pct = chronological['savePercentage'].shift(1).expanding(min_periods=20).mean()
    league_even_save_pct = (
        chronological['evenStrengthSavePercentage'].shift(1).expanding(min_periods=20).mean())
    starters['roll_save_pct'] = starters['roll_save_pct'].fillna(league_save_pct)
    starters['roll_even_save_pct'] = starters['roll_even_save_pct'].fillna(league_even_save_pct)

    # Keep actual save percentages and dates too: they are needed to build a truly
    # up-to-date profile for a future game (the shifted roll_* values are for training).
    return starters[['game_id', 'team_id', 'player_id', 'date_time_GMT', 'savePercentage',
                     'evenStrengthSavePercentage', 'roll_save_pct', 'roll_even_save_pct']] \
        .rename(columns={'player_id': 'goalie_id'})


# =========================================================
# STEP 4: ASSEMBLE ONE ROW PER GAME
# =========================================================
def known_goalie_form(data, starters):
    """Use the latest known goalie profile strictly before each game's start."""
    source = starters.sort_values(['goalie_id', 'date_time_GMT']).copy()
    for column in ('savePercentage', 'evenStrengthSavePercentage'):
        source['known_' + column] = source.groupby('goalie_id')[column].transform(lambda values: values.rolling(10, min_periods=1).mean())
    source = source.sort_values('date_time_GMT')
    result = data.copy()
    for side in ('home', 'away'):
        target = result[['date_time_GMT', side + '_team_id']].rename(columns={side + '_team_id': 'team_id'})
        target = target.assign(original_index=target.index).sort_values('date_time_GMT')
        prior = pd.merge_asof(target, source[['date_time_GMT', 'team_id', 'known_savePercentage', 'known_evenStrengthSavePercentage']],
            on='date_time_GMT', by='team_id', allow_exact_matches=False, direction='backward').set_index('original_index')
        result[side + '_roll_save_pct'] = prior['known_savePercentage']
        result[side + '_roll_even_save_pct'] = prior['known_evenStrengthSavePercentage']
    return result.dropna(subset=[side + '_' + name for side in ('home', 'away')
        for name in ('roll_save_pct', 'roll_even_save_pct')]).sort_values('date_time_GMT')


def assemble_dataset(game, teams_stats, goalie_feat):
    feat_cols_team = TEAM_FORM_FEATURES

    # Split team-stats (one row per team per game) into home/away halves,
    # then join both back onto game.csv keyed on game_id + team_id.
    home = teams_stats[teams_stats['HoA'] == 'home'][['game_id', 'team_id'] + feat_cols_team] \
        .add_prefix('home_').rename(columns={'home_game_id': 'game_id', 'home_team_id': 'home_team_id'})
    away = teams_stats[teams_stats['HoA'] == 'away'][['game_id', 'team_id'] + feat_cols_team] \
        .add_prefix('away_').rename(columns={'away_game_id': 'game_id', 'away_team_id': 'away_team_id'})

    data = game[['game_id', 'season', 'type', 'date_time_GMT', 'home_team_id', 'away_team_id', 'outcome']]
    data = (data
            .merge(home, on=['game_id', 'home_team_id'], how='left')
            .merge(away, on=['game_id', 'away_team_id'], how='left'))
    # A completed game's actual goalie identity is unavailable at prediction time.
    data = known_goalie_form(data, goalie_feat)

    # outcome.str.contains returns NaN (not False) for missing outcome text, and astype(int)
    # would silently turn that NaN into 0 (mislabeling an unknown result as "away win").
    # Drop those rows explicitly instead.
    valid_outcome = data['outcome'].str.match(r'^(home|away) win(?:\s|$)', na=False)
    if not valid_outcome.all():
        print(f"WARNING: dropping {int((~valid_outcome).sum())} games without a known winner")
        data = data[valid_outcome].reset_index(drop=True)
    data['home_win'] = data['outcome'].str.contains('home win').astype(int)

    # Drop games without enough prior history to compute rolling features
    # (e.g. a team's first 2-3 games of a season)
    required = [f'{side}_{feature}' for side in ('home', 'away') for feature in TEAM_FORM_FEATURES]
    required += ['home_roll_save_pct', 'away_roll_save_pct',
                 'home_roll_even_save_pct', 'away_roll_even_save_pct']
    data_clean = data.dropna(subset=required).reset_index(drop=True)
    data_clean.attrs['feature_version'] = teams_stats.attrs.get('feature_version', FEATURE_VERSION)
    return data_clean


# =========================================================
# STEP 5: TRAIN + EVALUATE (chronological split — no shuffling!)
# =========================================================
def calibration_error(y_true, probabilities, bins=10):
    frame = pd.DataFrame({'actual': list(y_true), 'probability': list(probabilities)})
    frame['bin'] = pd.cut(frame['probability'], bins=[i / bins for i in range(bins + 1)],
                          include_lowest=True)
    grouped = frame.groupby('bin', observed=True)
    return sum(len(group) / len(frame) * abs(group['actual'].mean() - group['probability'].mean())
               for _, group in grouped)


def score_probabilities(name, y_true, probabilities):
    probabilities = pd.Series(probabilities, index=y_true.index)
    accuracy = accuracy_score(y_true, probabilities >= 0.5)
    auc = roc_auc_score(y_true, probabilities)
    loss = log_loss(y_true, probabilities)
    brier = brier_score_loss(y_true, probabilities)
    calibration = calibration_error(y_true, probabilities)
    print(f'{name:<24} Accuracy {accuracy:.3f} | ROC-AUC {auc:.3f} | '
          f'LogLoss {loss:.3f} | Brier {brier:.3f} | CalErr {calibration:.3f}')
    return {'accuracy': accuracy, 'roc_auc': auc, 'log_loss': loss,
            'brier': brier, 'calibration_error': calibration}


def fit_candidate(kind, setting, X, y):
    if kind == 'logistic_regression':
        scaler = StandardScaler().fit(X)
        model = LogisticRegression(max_iter=2000, C=setting, solver='liblinear').fit(
            scaler.transform(X), y)
        return model, scaler
    model = GradientBoostingClassifier(
        n_estimators=150, max_depth=setting, learning_rate=0.05, random_state=42
    ).fit(X, y)
    return model, None


def predict_probabilities(model, scaler, X):
    model_input = scaler.transform(X) if scaler is not None else X
    # NumPy 2 + Apple's Accelerate can emit false-positive matmul warnings here even
    # when every input and output is finite. Limit suppression to prediction only.
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
        return model.predict_proba(model_input)[:, 1]


def resolve_team_id(abbreviation, team_info, teams_stats):
    """Resolve reused abbreviations to the NHL team ID with the newest game."""
    matches = team_info.loc[
        team_info['abbreviation'] == str(abbreviation).upper(), 'team_id']
    if matches.empty:
        return None
    candidates = teams_stats[teams_stats['team_id'].isin(matches)]
    if candidates.empty:
        return matches.iloc[-1]
    return candidates.groupby('team_id')['date_time_GMT'].max().idxmax()


def model_inputs(data):
    data = data.copy()
    for s in BASE_STATS:
        data[f'diff_{s}'] = data[f'home_roll_{s}'] - data[f'away_roll_{s}']
    data['diff_season_win_pct'] = data['home_season_win_pct'] - data['away_season_win_pct']
    data['diff_save_pct'] = data['home_roll_save_pct'] - data['away_roll_save_pct']
    data['diff_even_save_pct'] = data['home_roll_even_save_pct'] - data['away_roll_even_save_pct']
    data['diff_days_rest'] = data['home_days_rest'] - data['away_days_rest']
    data['diff_elo'] = data['home_pregame_elo'] - data['away_pregame_elo']

    # Home-minus-away inputs avoid adding redundant home/away columns to the same model.
    feat_cols = (
        [f'diff_{s}' for s in BASE_STATS]
        + ['diff_season_win_pct', 'diff_save_pct', 'diff_even_save_pct',
           'diff_days_rest', 'diff_elo']
    )
    if uses_context(data.attrs.get('feature_version')):
        # Context inputs (rest/travel, goalie quality, margin Elo, shot share, standings): nhl_context_features.py.
        missing = [column for column in CONTEXT_COLUMNS if column not in data]
        if missing:
            raise ValueError('Context inputs are missing; build them with nhl_context_features.add_context.')
        feat_cols = feat_cols + CONTEXT_COLUMNS
    if uses_adaptive(data.attrs.get('feature_version')):
        # NEW winner inputs (docs/MODEL_FIX_2026_12.md); SEASON_KEY stays LAST: it only sets the sample weights.
        missing = [column for column in ADAPTIVE_COLUMNS + [SEASON_KEY] if column not in data]
        if missing:
            raise ValueError('Adaptive inputs are missing; build them with nhl_win_adaptive.add_adaptive_inputs.')
        feat_cols = feat_cols + ADAPTIVE_COLUMNS + [SEASON_KEY]
    if not np.isfinite(data[feat_cols].to_numpy(dtype=float)).all():
        raise ValueError('Training features must be finite; repair the source statistics first.')
    return data, feat_cols


def promotion_quality(data, candidate, incumbent):
    """Refit both templates before the same validation season; never gate on test."""
    data, columns = model_inputs(data)
    season = int(candidate['validation_season'])
    training, validation = data[data.season < season], data[data.season == season]
    if (season >= current_season() or not len(training) or len(validation) < 500 or
            training.date_time_GMT.max() >= validation.date_time_GMT.min()):
        raise ValueError('Promotion requires a complete, strictly chronological validation season.')
    if (incumbent['validation_season'] > season or candidate['feat_cols'] != incumbent['feat_cols']
            or candidate['feat_cols'] != columns or
            candidate.get('feature_version') != incumbent.get('feature_version')):
        raise ValueError('Promotion protocol or feature schema changed; keep the incumbent for review.')
    measurements = {}
    for name, bundle in (('candidate', candidate), ('incumbent', incumbent)):
        if bundle.get('scaler') is not None:
            raise ValueError('Promotion requires a refittable pipeline containing its preprocessing.')
        estimator = clone(bundle['model']).fit(training[columns], training.home_win)
        probabilities = predict_probabilities(estimator, None, validation[columns])
        measurements[name] = {'accuracy': float(accuracy_score(validation.home_win, probabilities >= .5)),
            'brier': float(brier_score_loss(validation.home_win, probabilities)),
            'log_loss': float(log_loss(validation.home_win, probabilities)),
            'calibration_error': float(calibration_error(validation.home_win, probabilities))}
    prior = np.full(len(validation), training.home_win.mean())
    prior_loss = float(log_loss(validation.home_win, prior))
    loss = measurements['candidate']['log_loss']
    calibration = measurements['candidate']['calibration_error']
    checks = {'log_loss': loss <= min(measurements['incumbent']['log_loss'], prior_loss) + 1e-12,
              'accuracy': measurements['candidate']['accuracy'] >= measurements['incumbent']['accuracy'],
              'brier': measurements['candidate']['brier'] <= measurements['incumbent']['brier'] + 1e-12,
              'calibration': calibration <= min(.10, measurements['incumbent']['calibration_error'] + .02)}
    return {'accepted': bool(all(checks.values())), 'checks': checks, 'policy': 'chronological_validation_accuracy_v2',
            'validation_season': season, 'validation_games': len(validation),
            'validation_ids_sha256': hashlib.sha256(','.join(map(str, sorted(validation.game_id))).encode()).hexdigest(),
            'measurements': measurements, 'prior_log_loss': prior_loss,
            'max_log_loss_regression': 0., 'max_calibration_regression': .02,
            'max_calibration_error': .10, 'test_used_for_promotion': False}


RECENT_CHECK_GAMES = 150
RECENT_MIN_GAMES = 60
RECENT_LOG_LOSS_TOLERANCE = 0.002


def recent_quality(data, candidate, incumbent, games=RECENT_CHECK_GAMES):
    """Score both recipes on the newest completed games, refitting each only on older games.

    This is the "does it still work on the latest hockey" check. The candidate must not be
    worse than the current model on these recent held-out games. Too few recent games
    (early season) means the check is skipped, never faked.
    """
    data, columns = model_inputs(data)
    ordered = data.sort_values(['date_time_GMT', 'game_id'])
    recent = ordered[ordered.season == ordered.season.max()].tail(games)
    if len(recent) < RECENT_MIN_GAMES:
        return {'checked': False, 'accepted': True, 'games': int(len(recent)),
                'reason': f'Only {len(recent)} games played this season; need {RECENT_MIN_GAMES}.'}
    training = ordered[ordered.date_time_GMT < recent.date_time_GMT.min()]
    measurements = {}
    for name, bundle in (('candidate', candidate), ('incumbent', incumbent)):
        estimator = clone(bundle['model']).fit(training[columns], training.home_win)
        probabilities = predict_probabilities(estimator, None, recent[columns])
        measurements[name] = {'accuracy': float(accuracy_score(recent.home_win, probabilities >= .5)),
                              'log_loss': float(log_loss(recent.home_win, probabilities, labels=[0, 1]))}
    home_rate = float(training.home_win.mean())
    measurements['always_home'] = {'accuracy': float(recent.home_win.mean() if home_rate >= .5 else 1 - recent.home_win.mean()),
                                   'log_loss': float(log_loss(recent.home_win, np.full(len(recent), home_rate), labels=[0, 1]))}
    accepted = measurements['candidate']['log_loss'] <= measurements['incumbent']['log_loss'] + RECENT_LOG_LOSS_TOLERANCE
    return {'checked': True, 'accepted': bool(accepted), 'games': int(len(recent)),
            'first_date': str(recent.date_time_GMT.min())[:10], 'last_date': str(recent.date_time_GMT.max())[:10],
            'measurements': measurements, 'log_loss_tolerance': RECENT_LOG_LOSS_TOLERANCE}


def train_and_evaluate(data, model_out=PROJECT_DIR / 'nhl_model_final.joblib', *, incumbent=None, template=None):
    """Tune on the second-latest season, test once on the latest, refit on everything and save the bundle.

    `template` (optional, with no incumbent) fixes the estimator recipe instead of choosing among
    model_selection's candidates; used once by adopt_context_win_model.py for the walk-forward-tested recipe.
    """
    if template is not None and incumbent is not None:
        raise ValueError('Choose either a fixed template or an incumbent, not both.')
    data, feat_cols = model_inputs(data)
    if incumbent is not None and (incumbent['feat_cols'] != feat_cols or incumbent.get('scaler') is not None
            or incumbent.get('feature_version') != data.attrs.get('feature_version', FEATURE_VERSION)):
        raise ValueError('Incumbent refit requires the same feature recipe and preprocessing pipeline.')

    # Tune on the second-latest season, then evaluate exactly once on the latest season.
    season_counts = data.groupby('season').size()
    seasons = sorted(season_counts[(season_counts >= 500) & (season_counts.index < current_season())].index)
    if len(seasons) < 3:
        raise ValueError('At least three seasons are required for chronological tuning and testing.')
    validation_season, test_season = seasons[-2:]
    train_mask = data['season'] < validation_season
    validation_mask = data['season'] == validation_season
    test_mask = data['season'] == test_season
    X_train, y_train = data.loc[train_mask, feat_cols], data.loc[train_mask, 'home_win']
    X_validation = data.loc[validation_mask, feat_cols]
    y_validation = data.loc[validation_mask, 'home_win']
    X_test, y_test = data.loc[test_mask, feat_cols], data.loc[test_mask, 'home_win']
    if not (data.loc[train_mask, 'date_time_GMT'].max() < data.loc[validation_mask, 'date_time_GMT'].min()
            and data.loc[validation_mask, 'date_time_GMT'].max() < data.loc[test_mask, 'date_time_GMT'].min()):
        raise ValueError('Training, validation and test dates must be strictly separated.')

    print(f'Train: {len(X_train)} games through {seasons[-3]} | '
          f'Validation: {len(X_validation)} games ({validation_season}) | '
          f'Test: {len(X_test)} games ({test_season})')

    if template is None:
        selected, comparison = select_models(X_train, y_train, X_validation, y_validation, X_test, y_test,
                                             incumbent=incumbent['model'] if incumbent else None)
    else:
        selected = template
        fitted = clone(template).fit(X_train, y_train)
        rows = {part: score_probabilities('fixed template', y, predict_probabilities(fitted, None, X))
                for part, X, y in (('training', X_train, y_train), ('validation', X_validation, y_validation))}
        comparison = {'selected_members': [template_name(template)], 'selection': 'fixed walk-forward-tested template',
                      'selected_validation_log_loss': rows['validation']['log_loss'],
                      'individual_models': [{'model': template_name(template), **rows}], 'test_used_for_selection': False}
    model_name = (incumbent['model_name'] if comparison['selected_members'] == ['incumbent'] else
                  ' + '.join(comparison['selected_members']))
    if comparison['selected_members'] == ['incumbent']:
        comparison['selected_members'] = incumbent['comparison']['selected_members']
    validation_loss = comparison['selected_validation_log_loss']
    fit_diagnostics = [{'model': row['model'], 'setting': None, 'training_games': len(X_train),
        'validation_games': len(X_validation), 'training_accuracy': row['training']['accuracy'],
        'training_log_loss': row['training']['log_loss'], 'validation_accuracy': row['validation']['accuracy'],
        'validation_log_loss': row['validation']['log_loss']} for row in comparison['individual_models']]
    train_validation_mask = data['season'] <= validation_season
    X_train_validation = data.loc[train_validation_mask, feat_cols]
    y_train_validation = data.loc[train_validation_mask, 'home_win']
    evaluated_model = clone(selected).fit(X_train_validation, y_train_validation)
    refit_training_metrics = score_probabilities(model_name, y_train_validation,
        predict_probabilities(evaluated_model, None, X_train_validation))
    home_prior = pd.Series(y_train_validation.mean(), index=y_test.index)
    elo_probability = 1 / (1 + 10 ** (-(data.loc[test_mask, 'diff_elo'] + ELO_HOME_ADVANTAGE) / 400))
    score_probabilities('Home-win-rate baseline', y_test, home_prior)
    score_probabilities('Pregame Elo baseline', y_test, elo_probability)
    test_metrics = score_probabilities(model_name, y_test,
        predict_probabilities(evaluated_model, None, X_test))
    current_mask = data['season'] > test_season
    if current_mask.any():
        previous = data['season'] <= test_season
        current_model = clone(selected).fit(data.loc[previous, feat_cols], data.loc[previous, 'home_win'])
        score_probabilities(model_name, data.loc[current_mask, 'home_win'],
            predict_probabilities(current_model, None, data.loc[current_mask, feat_cols]))
    final_model, final_scaler = clone(selected).fit(data[feat_cols], data['home_win']), None

    model_out = Path(model_out)
    model_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({'model': final_model, 'model_name': model_name, 'scaler': final_scaler,
                 'feat_cols': feat_cols, 'base_stats': BASE_STATS,
                 'trained_through': str(data['date_time_GMT'].max()),
                 'goalie_profile': 'latest_known_before_start_v1',
                 'feature_version': data.attrs.get('feature_version', FEATURE_VERSION),
                 'selection_metric': 'earlier_validation_log_loss',
                 'comparison': comparison, 'training_games': len(data),
                 'fit_diagnostics': fit_diagnostics,
                 'refit_training_games': len(X_train_validation),
                 'refit_training_metrics': refit_training_metrics,
                 'validation_season': int(validation_season),
                 'validation_log_loss': float(validation_loss),
                 'test_season': int(test_season), 'test_metrics': test_metrics}, model_out)
    model_out.chmod(0o600)
    digest = hashlib.sha256(model_out.read_bytes()).hexdigest()
    model_out.with_suffix(model_out.suffix + '.sha256').write_text(f'{digest}\n')
    model_out.with_suffix(model_out.suffix + '.sha256').chmod(0o600)
    print(f"Saved {model_name} refit on all {len(data)} games to {model_out}")
    return final_model, final_scaler, feat_cols


# =========================================================
# STEP 6: PREDICT A MATCHUP (uses each team's most recent known form)
# =========================================================
def template_name(template):
    """Readable name of a fixed template, e.g. 'logistic_C0.03' for a scaled logistic regression."""
    last = template.steps[-1][1] if hasattr(template, 'steps') else template
    return f'logistic_C{last.C:g}' if hasattr(last, 'C') else type(last).__name__


def predict_matchup(home_abbr, away_abbr, model, scaler, feat_cols, teams_stats, starters,
                    team_info, game_date, verbose=True, context=None, adaptive=None):
    game_date = pd.Timestamp(game_date)
    game_date = game_date.tz_localize('UTC') if game_date.tzinfo is None else game_date.tz_convert('UTC')
    # Apply the same information cutoff used for historical training, including CLI calls.
    teams_stats = teams_stats[teams_stats['date_time_GMT'] < game_date]
    starters = starters[starters['date_time_GMT'] < game_date]

    def team_id_from_abbr(abbr):
        # Franchises can reuse an abbreviation under a new NHL ID. UTA, for example,
        # moved from Utah Hockey Club (59) to Utah Mammoth (68). Select the ID with
        # the newest recorded game rather than whichever row happens to appear first.
        return resolve_team_id(abbr, team_info, teams_stats)

    def latest_team_profile(team_id):
        sub = teams_stats[teams_stats['team_id'] == team_id].sort_values('date_time_GMT')
        if len(sub) < 3:
            return None
        year = game_date.year if game_date.month >= 7 else game_date.year - 1
        target_season = year * 10000 + year + 1
        profile = pd.Series({f'roll_{c}': sub[c].tail(ROLL_WINDOW).mean() for c in BASE_STATS})
        current = sub.loc[sub['season'] == target_season, 'won']
        profile['season_win_pct'] = current.mean() if len(current) else sub['won'].tail(82).mean()
        profile['days_rest'] = min(max((game_date - sub.iloc[-1]['date_time_GMT']).total_seconds() / 86400, 0), 14)
        profile['pregame_elo'] = sub.iloc[-1]['postgame_elo']
        return profile[TEAM_FORM_FEATURES]

    def latest_goalie_save_pct(team_id):
        team_starts = starters[starters['team_id'] == team_id].sort_values('date_time_GMT')
        if team_starts.empty:
            return None, None
        goalie_id = team_starts.iloc[-1]['goalie_id']
        recent = starters[starters['goalie_id'] == goalie_id].sort_values('date_time_GMT').tail(10)
        return recent['savePercentage'].mean(), recent['evenStrengthSavePercentage'].mean()

    home_id, away_id = team_id_from_abbr(home_abbr), team_id_from_abbr(away_abbr)
    if home_id is None or away_id is None:
        if verbose:
            print(f"Unknown team abbreviation(s): checked '{home_abbr}' and '{away_abbr}'. "
                  f"Valid options: {sorted(team_info['abbreviation'].tolist())}")
        return

    hp, ap = latest_team_profile(home_id), latest_team_profile(away_id)
    if hp is None or ap is None:
        missing = home_abbr if hp is None else away_abbr
        if verbose:
            print(f"Can't predict this matchup: '{missing}' doesn't have enough game history yet "
                  f"(needs at least 3 prior games with recorded stats). This can happen for a "
                  f"brand-new team or a very early-season team.")
        return
    h_sv, h_esv = latest_goalie_save_pct(home_id)
    a_sv, a_esv = latest_goalie_save_pct(away_id)
    goalie_values = [h_sv, h_esv, a_sv, a_esv]
    if any(pd.isna(value) for value in goalie_values):
        if verbose:
            print("Note: no goalie history available for one team — using league-average save% "
                  "as a neutral placeholder instead of a hard-coded 0.")
        league_avg_save_pct = starters['savePercentage'].mean()
        league_avg_even_save_pct = starters['evenStrengthSavePercentage'].mean()
        h_sv = league_avg_save_pct if pd.isna(h_sv) else h_sv
        a_sv = league_avg_save_pct if pd.isna(a_sv) else a_sv
        h_esv = league_avg_even_save_pct if pd.isna(h_esv) else h_esv
        a_esv = league_avg_even_save_pct if pd.isna(a_esv) else a_esv

    row = {}
    for c in BASE_STATS:
        row[f'diff_{c}'] = hp[f'roll_{c}'] - ap[f'roll_{c}']
    row['diff_season_win_pct'] = hp['season_win_pct'] - ap['season_win_pct']
    row['diff_save_pct'] = h_sv - a_sv
    row['diff_even_save_pct'] = h_esv - a_esv
    row['diff_days_rest'] = hp['days_rest'] - ap['days_rest']
    row['diff_elo'] = hp['pregame_elo'] - ap['pregame_elo']
    if context is not None:  # nhl_context_features.ServingContext for context-input bundles
        row.update(context.row(home_id, away_id, game_date))
    if adaptive is not None:  # nhl_win_adaptive.AdaptiveServing for adaptive-input bundles
        row.update(adaptive.row(home_id, away_id, game_date))

    X = pd.DataFrame([row])[feat_cols]
    model_input = scaler.transform(X) if scaler is not None else X
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
        proba_home = model.predict_proba(model_input)[0][1]

    home_name = team_info.loc[team_info.team_id == home_id, 'teamName'].iloc[0]
    away_name = team_info.loc[team_info.team_id == away_id, 'teamName'].iloc[0]
    if verbose:
        print(f"\n{away_name} @ {home_name}")
        print(f"  {home_name} win probability: {proba_home*100:.1f}%")
        print(f"  {away_name} win probability: {(1-proba_home)*100:.1f}%")
        print(f"  --> Predicted winner: {home_name if proba_home >= 0.5 else away_name}")
    return {'home_team': home_abbr.upper(), 'away_team': away_abbr.upper(),
            'home_win_probability': proba_home,
            'predicted_winner': home_abbr.upper() if proba_home >= 0.5 else away_abbr.upper()}


def parse_args():
    parser = argparse.ArgumentParser(description='Train and evaluate the NHL outcome predictor.')
    parser.add_argument('--home', help='Home team abbreviation, for example COL')
    parser.add_argument('--away', help='Away team abbreviation, for example VGK')
    parser.add_argument('--game-date', default=str(pd.Timestamp.now(tz='UTC').date()),
                        help='Scheduled game date in YYYY-MM-DD format (defaults to today UTC)')
    parser.add_argument('--schedule-date',
                        help='Predict every not-yet-started regular-season game on YYYY-MM-DD')
    parser.add_argument('--data-dir', type=Path, default=PROJECT_DIR,
                        help='Folder containing the four required CSV files')
    parser.add_argument('--model-out', type=Path, default=PROJECT_DIR / 'nhl_model_final.joblib',
                        help='Where to save the fitted model bundle')
    args = parser.parse_args()
    if bool(args.home) != bool(args.away):
        parser.error('--home and --away must be supplied together')
    if args.schedule_date and args.home:
        parser.error('--schedule-date cannot be combined with --home/--away')
    try:
        args.game_date = pd.Timestamp(args.game_date)
        args.schedule_date = pd.Timestamp(args.schedule_date) if args.schedule_date else None
    except ValueError:
        parser.error('dates must be valid values such as 2026-10-07')
    return args


# =========================================================
# RUN FULL PIPELINE
# =========================================================
if __name__ == '__main__':
    args = parse_args()
    game, teams_stats, goalie_stats, team_info = load_and_clean(args.data_dir)
    teams_stats = build_team_features(game, teams_stats)
    goalie_feat = build_goalie_features(game, goalie_stats)
    dataset = assemble_dataset(game, teams_stats, goalie_feat)
    model, scaler, feat_cols = train_and_evaluate(dataset, args.model_out)

    print("\n" + "=" * 50)
    latest_date = game['date_time_GMT'].max().date()
    print(f"DATA CUTOFF: completed games through {latest_date}. Run update_data.py before live use.")
    if args.home:
        predict_matchup(args.home, args.away, model, scaler, feat_cols,
                        teams_stats, goalie_feat, team_info, args.game_date + pd.Timedelta(hours=12))
    elif args.schedule_date is not None:
        if (args.schedule_date.date() - latest_date).days > 3:
            print(f'WARNING: using the last verified history through {latest_date}; refresh data when available.')
        games = [game for game in fetch_schedule(args.schedule_date)
                 if pd.Timestamp(game['startTimeUTC']) > pd.Timestamp.now(tz='UTC')]
        print(f"Upcoming regular-season games on {args.schedule_date.date()}: {len(games)}")
        for scheduled in games:
            print(f"\nStart: {scheduled['startTimeUTC']} | Game ID: {scheduled['id']}")
            predict_matchup(scheduled['homeTeam']['abbrev'], scheduled['awayTeam']['abbrev'],
                            model, scaler, feat_cols, teams_stats, goalie_feat, team_info,
                            scheduled['startTimeUTC'])
    else:
        print("No matchup requested. Use --home/--away or --schedule-date YYYY-MM-DD.")
