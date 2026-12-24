"""Permanently selected, user-authorized experimental NHL pair; no automatic refits."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
import threading
import time
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, score_day
from goal_performance import nhl_match_success
from goal_prediction import baseline, estimate
import nhl_goal_model
import nhl_goal_model_v2
from nhl_five_hour import identity, moment
from operations import safe_path
from research_nhl_combined import combined_decision
from update_data import PROJECT_DIR

LOG = logging.getLogger(__name__)
# 2026-12-24 deadline fix: the team-strength goal model only needs finished results, so a score-feature history up to
# this many days old is still usable (the strict 3-day limit made every forecast fail while daily training was
# blocked, and those games ended as missed_deadline). The match day itself must never be in the history.
GOAL_MODEL_MAX_HISTORY_AGE_DAYS = 7

SOURCES = ('nhl_fixed_pair.py', 'research_nhl_combined.py', 'goal_features.py',
           'goal_performance.py', 'nhl_distribution.py', 'goal_prediction.py', 'nhl_goal_model.py', 'nhl_goal_model_v2.py')


GOAL_MODELS = (nhl_goal_model.POLICY, nhl_goal_model_v2.POLICY)


def page_html():
    return '''<section class="panel goal-center">
      <p id="fixed-model" class="goal-fixture-meta"></p>
      <div class="goal-performance-controls">
        <label><span>NHL game day · New York</span><input id="fixed-date" type="date" required></label>
        <button id="fixed-prev" class="secondary-button">← Previous day</button>
        <button id="fixed-today" class="secondary-button">Today</button>
        <button id="fixed-next" class="secondary-button">Next day →</button>
      </div>
      <p id="fixed-status" class="message" role="status"></p>
      <div id="fixed-summary" class="goal-count-strip"></div>
      <div id="fixed-games" class="live-games" aria-live="polite"></div>
      <details><summary>Previous frozen trial</summary><div id="fixed-history"></div></details>
    </section>'''


def fingerprints():
    return {name: hashlib.sha256((PROJECT_DIR/name).read_bytes()).hexdigest() for name in SOURCES}


class FixedPair:
    def __init__(self, service):
        self.service = service
        self.path = service.root/'fixed-pair.json'
        self.checked, self.error = None, None
        self._runtime = None
        self._lock = threading.Lock()

    @property
    def enabled(self):
        return self.path.is_file()

    def runtime(self):
        raw = self.path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if self.path.with_suffix('.json.sha256').read_text().strip() != digest:
            raise ValueError('Fixed model configuration checksum failed.')
        config = json.loads(raw)
        if config['code_sha256'] != fingerprints() or config['qualified'] is not False:
            raise ValueError('Fixed model source changed; forecasts withheld.')
        artifact = safe_path(PROJECT_DIR, config['model'])
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != config['model_sha256']:
            raise ValueError('Fixed model weights changed; forecasts withheld.')
        with self._lock:
            if self._runtime is None:
                self._runtime = (digest, joblib.load(artifact))
            if self._runtime[0] != digest:
                raise ValueError('Permanent model selection changed; restart requires explicit review.')
            return config, self._runtime[1]

    def table(self, connection):
        connection.execute('''CREATE TABLE IF NOT EXISTS fixed_pair_picks (
            release TEXT, game_id TEXT, game_date TEXT NOT NULL, fixture TEXT NOT NULL,
            prediction TEXT, captured_at TEXT, status TEXT NOT NULL, reason TEXT,
            actual TEXT, checked_at TEXT NOT NULL, PRIMARY KEY(release,game_id))''')
        connection.execute('CREATE INDEX IF NOT EXISTS fixed_pair_days ON fixed_pair_picks(release,game_date)')

    def verify(self, game):
        games, stale = self.service.nhl_predictor().fixtures_with_freshness(game['game_date'])
        fresh = next((g for g in games if str(g['game_id']) == str(game['game_id'])), None)
        if (stale or fresh is None or identity(fresh) != identity(game)
                or fresh.get('time_confirmed') is not True or not fresh.get('model_eligible', True)
                or fresh['state'] not in ('FUT', 'PRE')):
            raise ValueError('Fresh confirmed pregame fixture unavailable.')

    def forecast(self, game, config, bundle):
        loaded = self.service.load('nhl', 'nhl')
        if loaded is None:
            raise ValueError('Verified NHL feature history unavailable.')
        _, report, _, features = loaded
        day = score_day(game, 'nhl')
        cutoff = datetime.fromisoformat(report['data_cutoff']).date()
        team_strength = config.get('goal_model') in GOAL_MODELS
        if not 0 < (day-cutoff).days <= (GOAL_MODEL_MAX_HISTORY_AGE_DAYS if team_strength else 3):
            raise ValueError(f'NHL input history is stale or includes this match day (cut-off {cutoff}, match day {day}).')
        values, samples = features(game)
        if min(samples.values()) < MIN_SAMPLES and not team_strength:
            raise ValueError('At least 30 prior games per team are required.')
        values = np.asarray([values])
        extra = {}
        if config.get('goal_model') == nhl_goal_model_v2.POLICY:
            # v2 (2026-12-24): v1 Poisson + goalie form + owner-rule score pick that follows the winner pick.
            params = self.goal_model(day, config)
            extra = nhl_goal_model_v2.forecast(params, game, home_win_probability=self.winner_probability(game))
            rates = np.asarray(extra['expected'])
            score = extra['score']
        elif config.get('goal_model') == nhl_goal_model.POLICY:
            # Team attack/defence Poisson with home ice and rest (2026-12): realistic, matchup-specific scores.
            params = self.goal_model(day)
            extra = nhl_goal_model.predict_game(params, game)
            rates = np.asarray(extra['expected'])
            score = extra['score']
        else:
            with threadpool_limits(limits=1):
                rates = (.5*baseline(values)+.5*estimate(bundle['weighted_poisson'], values[:, bundle['columns']]))[0]
            score = combined_decision(rates)
        return {**extra, 'home': game['home'], 'away': game['away'], 'score': score,
                'expected': rates.tolist(), 'model_version': config['release'], 'samples': samples,
                'feature_values': [float(v) if np.isfinite(v) else None for v in values[0]],
                'feature_date': day.isoformat(), 'data_cutoff': report['data_cutoff'],
                'history_age_days': (day-cutoff).days,
                'feature_source_release': report['version'], 'experimental': True, 'qualified': False}

    def goal_model(self, day=None, config=None):
        """Current goal-model fit from the verified daily history; refitted when a newer day or result arrives."""
        loaded = self.service.load('nhl', 'nhl')
        if loaded is None:
            raise ValueError('Verified NHL feature history unavailable.')
        report, history = loaded[1], loaded[2]
        as_of = datetime.fromisoformat(report['data_cutoff']).date() + timedelta(days=1)
        if day is not None and as_of > day:
            raise ValueError('Goal model history includes this match day.')
        if config is not None and config.get('goal_model') == nhl_goal_model_v2.POLICY:
            with_shots = [{**g, 'home_shots': (g.get('home_stats') or {}).get('shots'),
                           'away_shots': (g.get('away_stats') or {}).get('shots')} for g in history]
            return nhl_goal_model_v2.fit(with_shots, as_of, half_life=float(config.get('goal_half_life_days', 120)),
                                         goalie_weight=float(config.get('goal_goalie_weight', 0)))
        return nhl_goal_model.refresh(history, self.service.root, as_of)

    def winner_probability(self, game):
        """Home-win probability of the live winner model for this fixture, or None (score then picks its own winner)."""
        try:
            probability = self.service.nhl_predictor().predict(game['home'], game['away'],
                                                               game['game_date'])['home_probability']
        except Exception as exc:  # the goal pick must not be lost because the winner model is busy or retraining
            LOG.warning('Winner probability unavailable for %s: %s', game.get('game_id'), str(exc)[:160])
            return None
        return float(probability) if probability is not None and 0 < float(probability) < 1 else None

    def observe(self, games, stale, config, bundle):
        for game in games:
            if game.get('game_type') != 'Regular season':
                continue
            start = moment(game['start_time_utc'])
            deadline = start-timedelta(hours=5)
            now = datetime.now(timezone.utc)
            key = config['release'], str(game['game_id'])
            with self.service.ledger() as db:
                self.table(db)
                db.execute('BEGIN IMMEDIATE')
                old = db.execute('SELECT * FROM fixed_pair_picks WHERE release=? AND game_id=?', key).fetchone()
                if old is None and (game['state'] not in ('FUT', 'PRE') or deadline < moment(config['enabled_at'])):
                    continue
                db.execute('INSERT OR IGNORE INTO fixed_pair_picks VALUES (?,?,?,?,NULL,NULL,?,NULL,NULL,?)',
                           (*key, game['game_date'], json.dumps(game), 'scheduled', now.isoformat()))
                old = db.execute('SELECT * FROM fixed_pair_picks WHERE release=? AND game_id=?', key).fetchone()
                if stale:
                    if old['captured_at'] is None and old['status'] not in ('excluded', 'missed_deadline'):
                        db.execute('UPDATE fixed_pair_picks SET status=?,reason=? WHERE release=? AND game_id=?',
                                   ('stale_feed', 'Feed delayed', *key))
                    continue
                invalid = (identity(json.loads(old['fixture'])) != identity(game)
                           or game.get('time_confirmed') is not True or not game.get('model_eligible', True)
                           or game['state'] in ('CANCELLED', 'DELAYED') or game['home'] == game['away'])
                if invalid:
                    db.execute('UPDATE fixed_pair_picks SET status=?,reason=? WHERE release=? AND game_id=?',
                               ('excluded', 'Fixture or confirmed timing changed', *key))
                    continue
                if old['status'] in ('excluded', 'missed_deadline'):
                    continue
                if old['captured_at']:
                    if game['state'] == 'OFF':
                        actual = [game['home_score'], game['away_score']]
                        if any(type(v) is not int or v < 0 for v in actual) or actual[0] == actual[1]:
                            raise ValueError('Invalid official NHL final.')
                        result = nhl_match_success([actual], [json.loads(old['prediction'])['score']])
                        status = 'exact' if result['exact_correct'] else 'near_correct' if result['near_correct'] else 'missed'
                        db.execute('UPDATE fixed_pair_picks SET status=?,actual=?,checked_at=? WHERE release=? AND game_id=?',
                                   (status, json.dumps(actual), now.isoformat(), *key))
                    continue
                if old['status'] == 'stale_feed' and now <= deadline:
                    db.execute('UPDATE fixed_pair_picks SET status=?,reason=NULL,checked_at=? WHERE release=? AND game_id=?',
                               ('scheduled', now.isoformat(), *key))
                if now > deadline:
                    # Keep WHY it was not captured (the last inference error), so a miss can be diagnosed later.
                    reason = 'No capture before five-hour deadline'
                    if old['status'] in ('inference_failure', 'stale_feed') and old['reason']:
                        reason += f"; last {old['status']}: {old['reason']}"
                    db.execute('UPDATE fixed_pair_picks SET status=?,reason=? WHERE release=? AND game_id=?',
                               ('missed_deadline', reason[:300], *key))
                    LOG.warning('Goal pick missed deadline for %s: %s', key[1], reason[:300])
                    continue
            # User-approved 2026-11-23: save any time in the configured window ending at the five-hour deadline
            # (was a fixed 120 s, which lost games whenever the Mac slept). Model and decision are unchanged.
            window = timedelta(seconds=int(config.get('capture_window_seconds', 120)))
            if not deadline-window <= now <= deadline:
                continue
            try:
                payload = self.forecast(game, config, bundle)
                self.verify(game)
                self.runtime()
                with self.service.ledger() as db:
                    db.execute('BEGIN IMMEDIATE')
                    self.verify(game)
                    self.runtime()
                    captured = datetime.now(timezone.utc)
                    if not max(moment(config['enabled_at']), deadline-window) <= captured <= deadline:
                        raise ValueError('Inference or write-lock wait crossed five-hour deadline.')
                    db.execute('UPDATE fixed_pair_picks SET prediction=?,captured_at=?,status=?,reason=NULL,checked_at=? '
                               'WHERE release=? AND game_id=? AND captured_at IS NULL AND status NOT IN (?,?)',
                               (json.dumps(payload, allow_nan=False), captured.isoformat(), 'captured', captured.isoformat(),
                                *key, 'excluded', 'missed_deadline'))
                    if datetime.now(timezone.utc) > deadline:
                        raise ValueError('Forecast write crossed five-hour deadline.')
            except (OSError, ValueError, RuntimeError) as exc:
                LOG.warning('Goal pick capture failed for %s (will retry until the deadline): %s', key[1], str(exc)[:200])
                with self.service.ledger() as db:
                    db.execute('UPDATE fixed_pair_picks SET status=?,reason=? WHERE release=? AND game_id=? '
                               'AND captured_at IS NULL AND status NOT IN (?,?)',
                               ('inference_failure', str(exc)[:200], *key, 'excluded', 'missed_deadline'))

    def poll(self):
        config, bundle = self.runtime()
        today = datetime.now(ZoneInfo('America/New_York')).date()
        days = {today.isoformat(), (today+timedelta(days=1)).isoformat()}
        with self.service.ledger() as db:
            self.table(db)
            days.update(row[0] for row in db.execute('SELECT DISTINCT game_date FROM fixed_pair_picks WHERE release=? AND status=?',
                                                   (config['release'], 'captured')))
        errors = []
        for day in sorted(days):
            try:
                games, stale = self.service.nhl_predictor().fixtures_with_freshness(day)
                self.observe(games, stale, config, bundle)
                if not stale:
                    with self.service.ledger() as db:
                        expected = {row[0] for row in db.execute('SELECT game_id FROM fixed_pair_picks WHERE release=? AND game_date=? AND status=?',
                                                               (config['release'], day, 'captured'))}
                    if expected - {str(game['game_id']) for game in games}:
                        errors.append(day+': pending fixture missing from official feed')
                if stale:
                    errors.append(day+': feed delayed')
            except (OSError, RuntimeError, ValueError) as exc:
                errors.append(day+': '+str(exc)[:160])
        if errors:
            raise ValueError('; '.join(errors))

    def cycle(self, stop):
        while not stop.is_set():
            try:
                self.poll()
                self.error = None
            except Exception as exc:
                self.error = str(exc)[:240]
            finally:
                self.checked = time.monotonic()
            stop.wait(15)

    def progress(self, day=None):
        if not self.enabled:
            return None
        config, _ = self.runtime()
        with self.service.ledger() as db:
            self.table(db)
            counts = dict(db.execute('SELECT status,count(*) FROM fixed_pair_picks WHERE release=? GROUP BY status', (config['release'],)))
            if day:
                records = db.execute('SELECT * FROM fixed_pair_picks WHERE release=? AND game_date=? ORDER BY game_id', (config['release'], day)).fetchall()
            else:
                records = db.execute('SELECT * FROM fixed_pair_picks WHERE release=? ORDER BY game_date DESC,game_id DESC LIMIT 200', (config['release'],)).fetchall()
        settled = sum(counts.get(key, 0) for key in ('exact', 'near_correct', 'missed'))
        return {'name': config['name'], 'release': config['release'], 'qualified': False, 'permanent': True,
                'trained_through': config['data_cutoff'], 'error': self.error,
                'summary': {**counts, 'settled': settled, 'successful': counts.get('exact', 0)+counts.get('near_correct', 0),
                            'success_rate': (counts.get('exact', 0)+counts.get('near_correct', 0))/settled if settled else None},
                'records': [{**json.loads(row['fixture']), 'prediction': json.loads(row['prediction']) if row['prediction'] else None,
                             'captured_at': row['captured_at'], 'result': row['status'], 'reason': row['reason'],
                             'actual': json.loads(row['actual']) if row['actual'] else None} for row in records]}
