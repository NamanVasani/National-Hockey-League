"""Prior-game score context and legal integer final scores."""
from collections import defaultdict, deque
from datetime import date, datetime
from itertools import groupby, product
from zoneinfo import ZoneInfo

import numpy as np
from scipy.stats import poisson

from update_data import current_season

WINDOW, MIN_SAMPLES = 35, 30
STAT_KEYS = ('shots', 'shots_against', 'pp_goals', 'pp_chances', 'pp_goals_against',
             'pp_chances_against', 'saves', 'goalie_shots', 'hits', 'blocked', 'pim',
             'faceoffs', 'giveaways', 'takeaways', 'scored_goals')
BASE_NAMES = ['home_goals_for', 'home_goals_against', 'home_rest_days', 'home_samples',
              'away_goals_for', 'away_goals_against', 'away_rest_days', 'away_samples',
              'non_neutral', 'league_goals']
SIDE_NAMES = ['weighted_goals_for', 'weighted_goals_against', 'goals_for_sd', 'goals_against_sd',
    'venue_goals_for', 'venue_goals_against', 'shots_for', 'shots_against', 'power_play_rate',
    'opponent_power_play_rate', 'save_rate', 'shooting_rate', 'hits', 'blocked', 'pim',
    'faceoffs', 'giveaways', 'takeaways', 'games_last_7_days', 'games_last_14_days',
    'back_to_back', 'away_games_last_14_days', 'venue_change', 'utc_offset_change',
    'current_season_fraction', 'opponent_adjusted_goal_margin', 'stats_samples']
FEATURE_NAMES = BASE_NAMES + [side + '_' + name for side in ('home', 'away') for name in SIDE_NAMES] + [
    'home_elo', 'away_elo', 'elo_difference', 'season_year', 'season_sin', 'season_cos']


def nhl_season_masks(days, supported):
    """Reserve the latest two completed seasons; current results only enter serving refits."""
    seasons = np.array([current_season(date.fromisoformat(str(day))) for day in days])
    complete = sorted(set(seasons[supported & (seasons < current_season())]))
    if len(complete) < 3:
        raise RuntimeError('NHL evaluation needs at least three completed supported seasons.')
    validation, test = complete[-2:]
    return ((seasons < validation) & supported, (seasons == validation) & supported,
            (seasons == test) & supported)


def score_day(game, sport=None):
    if sport == 'nhl':
        if game.get('game_date'):
            return date.fromisoformat(game['game_date'])
        moment = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
        # Statistics dates use noon UTC; legacy rows retain actual starts.
        if game.get('history_only') and (moment.hour, moment.minute, moment.second) == (12, 0, 0):
            return moment.date()
        return moment.astimezone(ZoneInfo('America/New_York')).date()
    return date.fromisoformat(game['start_time_utc'][:10])


def score_features(games, sport=None):
    forms = defaultdict(lambda: deque(maxlen=WINDOW))
    league, ratings = deque(maxlen=1000), {}
    def average(rows, key):
        values = np.asarray([row[key] for row in rows])
        values = values[np.isfinite(values)]
        return float(np.mean(values)) if values.size else np.nan
    def ratio(rows, numerator, denominator):
        pairs = np.asarray([(r[numerator], r[denominator]) for r in rows]).reshape(-1, 2)
        pairs = pairs[np.isfinite(pairs).all(axis=1)]
        total = sum(pairs[:, 1])
        return sum(pairs[:, 0]) / total if total > 0 else np.nan
    def features(game):
        day = score_day(game, sport)
        mean = float(np.mean(league)) if league else 0.
        values, samples = [], {}
        for side in ('home', 'away'):
            form = list(forms[str(game[side])])
            rest = (day - form[-1]['day']).days if form else 7
            values += [average(form, 'for') if form else mean,
                       average(form, 'against') if form else mean, min(365, rest), len(form)]
            samples[side] = len(form)
        neutral = game.get('neutral')
        values += [float(not neutral) if isinstance(neutral, bool) else np.nan, mean]
        for side in ('home', 'away'):
            form = list(forms[str(game[side])])
            scored = np.array([[r['for'], r['against']] for r in form])
            weighted = np.average(scored, axis=0, weights=np.arange(1, len(form) + 1)) if form else [mean, mean]
            deviation = scored.std(axis=0) if form else [0., 0.]
            venue = [r for r in form if r['role'] == side]
            last14 = [r for r in form if (day - r['day']).days <= 14]
            last = form[-1] if form else None
            offset = game.get('venue_utc_offset', np.nan)
            values += [*weighted, *deviation,
                average(venue, 'for') if len(venue) >= 3 else mean,
                average(venue, 'against') if len(venue) >= 3 else mean,
                average(form, 'shots'), average(form, 'shots_against'),
                ratio(form, 'pp_goals', 'pp_chances'), ratio(form, 'pp_goals_against', 'pp_chances_against'),
                ratio(form, 'saves', 'goalie_shots'), ratio(form, 'scored_goals', 'shots'),
                *[average(form, key) for key in ('hits', 'blocked', 'pim', 'faceoffs', 'giveaways', 'takeaways')],
                sum((day - r['day']).days <= 7 for r in form), len(last14),
                int(bool(last) and (day - last['day']).days <= 1), sum(r['role'] == 'away' for r in last14),
                float(last['host'] != str(game['home'])) if last else np.nan,
                offset - last['offset'] if last and np.isfinite(offset) and np.isfinite(last['offset']) else np.nan,
                sum(r['season'] == game.get('season', day.year) for r in form) / len(form) if form else 0.,
                average(form, 'adjusted_margin'), sum(np.isfinite(r['shots']) for r in form)]
        home, away = ratings.get(str(game['home']), 1500.), ratings.get(str(game['away']), 1500.)
        angle = 2 * np.pi * day.timetuple().tm_yday / 365.25
        values += [home, away, home - away, day.year - 2000, np.sin(angle), np.cos(angle)]
        assert len(values) == len(FEATURE_NAMES)
        return values, samples
    rows, actual, ordered = [], [], []
    for _, batch in groupby(sorted(games, key=lambda game: score_day(game, sport)), key=lambda game: score_day(game, sport)):
        batch = list(batch)
        before = ratings.copy()
        for game in batch:
            rows.append(features(game)[0])
            actual.append([game['home_score'], game['away_score']])
            ordered.append(game)
        for game in batch:
            day = score_day(game, sport)
            home, away = str(game['home']), str(game['away'])
            rh, ra = before.get(home, 1500.), before.get(away, 1500.)
            margin = game['home_score'] - game['away_score']
            outcome = 1. if margin > 0 else 0. if margin < 0 else .5
            advantage = 0 if game.get('neutral') is True else 35
            change = 20 * (outcome - 1 / (1 + 10 ** (-(rh - ra + advantage) / 400)))
            ratings[home] = ratings.get(home, 1500.) + change
            ratings[away] = ratings.get(away, 1500.) - change
            for side, other in (('home', 'away'), ('away', 'home')):
                stats = game.get(side + '_stats') or {}
                row = {key: stats.get(key, np.nan) for key in STAT_KEYS}
                row.update({'for': game[side + '_score'], 'against': game[other + '_score'], 'day': day,
                    'role': side, 'host': home, 'offset': game.get('venue_utc_offset', np.nan),
                    'season': game.get('season', day.year),
                    'adjusted_margin': game[side + '_score'] - game[other + '_score'] +
                        ((ra - rh) if side == 'home' else (rh - ra)) / 400})
                forms[str(game[side])].append(row)
                league.append(game[side + '_score'])
    return np.asarray(rows), np.asarray(actual), ordered, features


def final_scores(expected, sport, history=(), best_of=None, current=None):
    """Choose the joint Poisson mode from legal pairs, not rounded separate means."""
    expected = np.asarray(expected, dtype=float)
    if expected.ndim != 2 or expected.shape[1] != 2 or not np.isfinite(expected).all() or (expected < 0).any():
        raise ValueError('Final-score rates must be finite non-negative pairs.')
    lower = np.zeros_like(expected, dtype=int) if current is None else np.broadcast_to(current, expected.shape).astype(int)
    if sport in ('tennis', 'volleyball', 'table-tennis'):
        formats = np.broadcast_to(5 if sport == 'volleyball' and best_of is None else best_of, (len(expected),))
        valid_formats = (3, 5) if sport == 'tennis' else (3, 5, 7)
        if any(not isinstance(value, (int, np.integer)) or isinstance(value, (bool, np.bool_))
               or value not in valid_formats for value in formats):
            raise ValueError('Waiting for a verified best-of match format.')
        targets = formats.astype(int) // 2 + 1
        if (lower.max(axis=1) >= targets).any():
            raise ValueError('The winning set score is reached; waiting for the confirmed final result.')
        # All legal results exist even when a rare result has not appeared in history.
        pairs = np.array([(target, loser) for target in (2, 3, 4) for loser in range(target)] +
                         [(loser, target) for target in (2, 3, 4) for loser in range(target)])
        choices = np.broadcast_to(pairs, (len(expected), len(pairs), 2)).copy()
    else:
        offsets = np.array(list(product((-1, 0, 1), repeat=2)))
        choices = np.maximum(0, np.floor(expected).astype(int)[:, None, :] + offsets[None, :, :])
        choices = np.maximum(choices, lower[:, None, :])
        if current is not None:
            choices = np.concatenate((choices, lower[:, None, :] + np.array([[1, 0], [0, 1]])[None, :, :]), axis=1)
    allowed = (choices >= lower[:, None, :]).all(axis=2)
    if sport in ('tennis', 'volleyball', 'table-tennis'):
        allowed &= choices.max(axis=2) == targets[:, None]
    if sport in ('nhl', 'basketball', 'tennis', 'volleyball', 'table-tennis'):
        allowed &= choices[:, :, 0] != choices[:, :, 1]
    if not allowed.any(axis=1).all():
        raise ValueError('No legal final score above the current score.')
    # Set models estimate final sets; current completed sets restrict legal outcomes.
    scored = np.zeros_like(lower) if sport in ('tennis', 'volleyball', 'table-tennis') else lower
    remaining = np.maximum(expected - scored, 0)
    likelihood = poisson.logpmf(choices - scored[:, None, :], np.maximum(remaining[:, None, :], 1e-8)).sum(axis=2)
    likelihood[~allowed] = -np.inf
    return choices[np.arange(len(expected)), likelihood.argmax(axis=1)].astype(int)
