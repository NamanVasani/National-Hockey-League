"""Choose the published final-score pick for the user's goal-prediction rule (non-NHL sports only).

The user's success rule (2026-11-19): a pick is correct when the team we predict to score more actually wins and
  1.1 one team's score is exact, or
  1.2 both teams are within ±1 of the pick, or
  1.3 both scores are exact.
A predicted draw is correct only when the match is drawn within the same tolerance.

The score models estimate scoring rates; the match-winner models pick the winner more accurately than the score
models do (live picks to 2026-11-19: tennis 68% vs 44%, football 59% vs 39% three-way, basketball 70% vs 63%).
So the published pick:
  * football: maximises the probability of passing the rule over a Poisson grid of the score model's rates, with
    the home/draw/away mass blended 50/50 with the winner model, among the 3 most likely scorelines
    (backtest on 143 settled picks: 32% → 51%);
  * tennis, volleyball, table tennis: keeps the legal set score but gives the win to the winner model's pick (for
    set scores the rule reduces to "the predicted winner wins");
  * basketball, rugby: keeps the score model's total but puts the higher score on the winner model's pick.
The score model's own pick is kept as `model_score`. NHL is never touched (fixed user-authorised model).
"""
import math
import re

LIMITED = re.compile(r'Insufficient history|need historical scores|prior matches per participant', re.I)

POLICY = 'user_rule_decision_v2'
SET_SPORTS = ('tennis', 'volleyball', 'table-tennis')


# Basketball points: one goal of hockey/football is about a tenth of a team's score, so the rule is translated as
# "exact" = within ±5 points and "±1" = within ±10 points (user-approved translation, 2026-11-19).
RULE_TOLERANCE = {'basketball': (5, 10)}


def rule_success(pick, actual, tolerance=1, sport=None):
    ph, pa = (int(value) for value in pick)
    ah, aa = (int(value) for value in actual)
    exact, near = RULE_TOLERANCE.get(sport, (0, tolerance))
    if abs(ph - ah) <= exact and abs(pa - aa) <= exact and (ph > pa) == (ah > aa) and (ph == pa) == (ah == aa):
        return True
    if ph == pa:
        return ah == aa and abs(ph - ah) <= near
    if ah == aa or (ph > pa) != (ah > aa):
        return False
    return abs(ph - ah) <= exact or abs(pa - aa) <= exact or (abs(ph - ah) <= near and abs(pa - aa) <= near)


def _poisson(rate, limit):
    rate = max(float(rate), .05)
    values, term = [], math.exp(-rate)
    for goals in range(limit):
        values.append(term)
        term *= rate / (goals + 1)
    total = sum(values)
    return [value / total for value in values]


def football_pick(expected, winner_probabilities=None, weight=.5, limit=13, candidates=7, realistic=3):
    home, away = _poisson(expected[0], limit), _poisson(expected[1], limit)
    grid = [[home[h] * away[a] for a in range(limit)] for h in range(limit)]
    if winner_probabilities:
        sides = {'home': lambda h, a: h > a, 'away': lambda h, a: h < a, 'draw': lambda h, a: h == a}
        for side, test in sides.items():
            current = sum(grid[h][a] for h in range(limit) for a in range(limit) if test(h, a))
            target = (1 - weight) * current + weight * float(winner_probabilities.get(side) or 0)
            if current > 0:
                for h in range(limit):
                    for a in range(limit):
                        if test(h, a):
                            grid[h][a] *= target / current
        total = sum(map(sum, grid))
        grid = [[value / total for value in row] for row in grid]
    # Only realistic scorelines: the three most likely exact scores (lopsided 3–0 picks pass the rule more often
    # but look wrong; the restriction costs about one point of backtest accuracy, 52% → 51%).
    likely = sorted(((h, a) for h in range(candidates) for a in range(candidates)), key=lambda c: -grid[c[0]][c[1]])[:realistic]
    best = None
    for ph, pa in likely:
        chance = sum(grid[h][a] for h in range(limit) for a in range(limit) if rule_success((ph, pa), (h, a)))
        if best is None or chance > best[0] + 1e-12:
            best = (chance, [ph, pa])
    return best[1], best[0]


def winner_side(prediction):
    return prediction.get('winner') if prediction else None


def aligned_pick(sport, score, winner):
    """Give the higher score to the winner model's pick, keeping a legal score."""
    home, away = int(score[0]), int(score[1])
    if winner not in ('home', 'away') or home == away and sport not in SET_SPORTS:
        return [home, away]
    current = 'home' if home > away else 'away' if away > home else None
    if current == winner:
        return [home, away]
    if sport in SET_SPORTS:
        return [away, home]
    total, gap = home + away, max(1, abs(home - away))
    high = (total + gap) // 2 + (1 if (total + gap) % 2 else 0)
    low = total - high
    if high <= low:
        high, low = low + 1, low
    return [high, low] if winner == 'home' else [low, high]


def decide(sport, prediction, winner_prediction):
    """Return the payload with the rule-optimised `score`, or the payload unchanged when no decision applies."""
    if sport == 'nhl' or not prediction.get('score'):
        return prediction
    score = [int(value) for value in prediction['score']]
    if sport == 'football' and prediction.get('expected'):
        probabilities = None
        if winner_prediction:
            probabilities = {'home': winner_prediction.get('home_probability'), 'away': winner_prediction.get('away_probability'),
                             'draw': winner_prediction.get('draw_probability') or 0}
        pick, chance = football_pick(prediction['expected'], probabilities)
        decision = {'rule_probability': round(chance, 4)}
    elif sport in SET_SPORTS or sport in ('basketball', 'rugby'):
        pick = aligned_pick(sport, score, winner_side(winner_prediction))
        decision = {}
    else:
        return prediction
    return {**prediction, 'score': pick, 'model_score': score, 'decision_policy': POLICY,
            'winner_model_pick': winner_side(winner_prediction), **decision}


def participant_samples(reason):
    found = re.search(r'home has (\d+), away has (\d+)', reason)
    return {'home': int(found.group(1)), 'away': int(found.group(2))} if found else None


def _tolerance(sport):
    from goal_prediction import TOLERANCE
    return TOLERANCE[sport]


def decision_goal_prediction(base):
    """Subclass the score engine so non-NHL picks pass through `decide`; pinned NHL sources stay unchanged."""

    class DecisionGoalPrediction(base):
        def record(self, sport, competition, games):
            super().record(sport, competition, games)
            if sport != 'nhl':
                self._repick_rescheduled(sport, competition, games)

        def _repick_rescheduled(self, sport, competition, games):
            """A saved pick is voided when its fixture moves to another date or to before the capture time. The user
            requires a pick for every fixture, so make a fresh pregame pick for the new time while the match is still
            in the future. The voided pick stays in score_pick_revisions; settled results are never touched."""
            import json
            import logging
            from datetime import datetime, timedelta, timezone
            now = datetime.now(timezone.utc)
            with self.ledger() as db:
                voided = {row['game_id']: row for row in db.execute(
                    'SELECT * FROM score_picks WHERE sport=? AND competition=? AND actual LIKE ?',
                    (sport, competition, '%timing changed%'))}
            for game in games:
                row = voided.get(str(game['game_id']))
                if (row is None or game.get('state') not in ('FUT', 'PRE') or game.get('time_confirmed') is False
                        or not game.get('model_eligible', True) or game.get('history_only')):
                    continue
                start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
                if start <= now + timedelta(minutes=2):
                    continue
                try:
                    prediction = self.predict(sport, competition, str(game['home']), str(game['away']),
                                              game['start_time_utc'][:10], game.get('neutral'), fixture=game)
                except (RuntimeError, ValueError) as error:
                    logging.getLogger(__name__).warning('Re-pick %s/%s %s skipped: %s', sport, competition, game['game_id'], error)
                    continue
                with self.ledger() as db:
                    db.execute('BEGIN IMMEDIATE')
                    stamp = datetime.now(timezone.utc)
                    if start <= stamp:
                        db.rollback()
                        continue
                    key = (sport, competition, str(game['game_id']), row['actual'])
                    db.execute('INSERT INTO score_pick_revisions SELECT *,? FROM score_picks '
                               'WHERE sport=? AND competition=? AND game_id=? AND actual=?', (stamp.isoformat(), *key))
                    db.execute('UPDATE score_picks SET captured_at=?,start_time=?,payload=?,actual=NULL '
                               'WHERE sport=? AND competition=? AND game_id=? AND actual=?',
                               (stamp.isoformat(), start.isoformat(), json.dumps({**prediction, 'repicked_after_reschedule': True}), *key))
                    db.commit()

        def _predict_reference(self, sport, competition, home, away, day, neutral=None, fixture=None):
            try:
                prediction = super()._predict_reference(sport, competition, home, away, day, neutral, fixture)
            except (RuntimeError, ValueError) as error:
                # The user requires a goal pick for every fixture, every day. When a participant has fewer than
                # 30 prior matches (or none in this competition), publish a clearly labelled limited-history pick.
                if sport == 'nhl' or self.hub is None or not LIMITED.search(str(error)):
                    raise
                prediction = self._limited_history(sport, competition, home, away, day, fixture, str(error))
            if sport == 'nhl' or self.hub is None:
                return prediction
            winner = None
            day_of = (fixture or {}).get('game_date') or prediction['feature_date']
            for verified in ((fixture or None), None):  # the verified fixture first, then a plain matchup
                try:
                    winner = self.hub.predict(sport, competition, home, away, day_of, bool(neutral), fixture=verified)
                    break
                except Exception:  # no winner model or unknown participant: keep the score model's own winner
                    continue
            return decide(sport, prediction, winner)

        def _limited_history(self, sport, competition, home, away, day, fixture, reason):
            loaded = self.load(sport, competition)
            if loaded is None:
                raise RuntimeError(reason)
            _, report, history, _ = loaded
            fixture = fixture or {}
            names = {str(game[side]): game[side + '_name'] for game in history for side in ('home', 'away')}
            names[str(fixture.get('home'))] = fixture.get('home_name', names.get(home, home))
            names[str(fixture.get('away'))] = fixture.get('away_name', names.get(away, away))
            recent = [game for game in history if game.get('state', 'OFF') == 'OFF'][-2000:]
            if not recent:
                raise RuntimeError(reason)
            mean = [sum(game[side + '_score'] for game in recent) / len(recent) for side in ('home', 'away')]
            best_of = fixture.get('best_of')
            if sport in SET_SPORTS:
                best_of = best_of or (5 if sport == 'volleyball' else 3)
                target = int(best_of) // 2 + 1
                losers = [min(game['home_score'], game['away_score']) for game in recent
                          if max(game['home_score'], game['away_score']) == target]
                loser = max(set(losers), key=losers.count) if losers else 0
                score = [target, loser]
            else:
                score = [int(round(mean[0])), int(round(mean[1]))]
                if sport in ('basketball',) and score[0] == score[1]:
                    score[0] += 1
            feature_day = fixture.get('game_date') or day
            return {'home': home, 'away': away, 'home_name': names.get(home, home), 'away_name': names.get(away, away),
                    'date': day, 'feature_date': feature_day, 'expected': [float(value) for value in mean],
                    'rounded': [int(round(value)) for value in mean], 'score': score, 'kind': 'pregame', 'best_of': best_of,
                    'unit': report.get('unit'), 'samples': {'home': len(recent), 'away': len(recent)},
                    'samples_basis': 'competition_average', 'participant_samples': participant_samples(reason), 'window': report.get('window'),
                    'model_version': report['version'], 'model_policy': report['policy'], 'model_name': 'limited_history_average',
                    'data_cutoff': report['data_cutoff'], 'tolerance': _tolerance(sport),
                    'minimum_samples': report.get('minimum_samples'), 'limited_history': True, 'limited_reason': reason[:200],
                    'prior_rate': [float(value) for value in mean], 'baseline_score': score, 'baseline_policy': 'competition_average_v1',
                    'unavailable_features': report.get('unavailable_features', []), 'history_stats_samples': {'home': 0, 'away': 0}}

    DecisionGoalPrediction.__name__ = base.__name__
    return DecisionGoalPrediction
