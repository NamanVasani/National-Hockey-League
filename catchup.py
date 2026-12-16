"""Sleep-friendly catch-up: notice when the Mac slept (or the app was off) and redo missed work in order.

A heartbeat stores the wall-clock time every minute. When the next beat (or app start) finds a gap
bigger than GAP_SECONDS, one catch-up run does, in this order:
  1. save pregame picks for games that have NOT started yet (most urgent: they expire at puck drop);
  2. mark games that started during the gap without a pregame pick as "missed" (never back-filled,
     so the public track record stays honest);
  3. download missed results and run the normal learning/retrain step (it skips games already learned).
Only one run happens at a time; overlapping triggers are skipped, so nothing is done twice.
Each run is appended to data/operations/catchup_history.jsonl and written to the service log.
"""
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import threading

import pandas as pd

# A heartbeat late by more than 10 minutes means the Mac slept / app was off. GitHub Actions runs ~30 min apart,
# so deploy/actions_job.py sets ICEEDGE_CATCHUP_GAP_SECONDS=5400 (only missed runs trigger a catch-up there).
GAP_SECONDS = int(os.getenv('ICEEDGE_CATCHUP_GAP_SECONDS', '600'))
HEARTBEAT_SECONDS = 60
LOG = logging.getLogger('nhl.catchup')


def keep_awake_enabled():
    """Opt-in only: ICEEDGE_KEEP_AWAKE=1 restores the old caffeinate behaviour."""
    return os.getenv('ICEEDGE_KEEP_AWAKE', '0').strip().lower() in ('1', 'true', 'yes', 'on')


class CatchUp:
    def __init__(self, server, root, clock=None):
        self.server = server
        self.root = Path(root)
        self.state_path = self.root / 'catchup_state.json'
        self.history_path = self.root / 'catchup_history.jsonl'
        self.missed_path = self.root / 'missed_pregame.jsonl'
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self.last_run = None

    # --- heartbeat -------------------------------------------------------------------------------
    def last_seen(self):
        try:
            return datetime.fromisoformat(json.loads(self.state_path.read_text(encoding='utf-8'))['last_seen'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def beat(self, now=None):
        now = now or self.clock()
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'last_seen': now.isoformat(timespec='seconds')}), encoding='utf-8')
        tmp.replace(self.state_path)

    def check(self, reason='heartbeat'):
        """Run catch-up if the last heartbeat is older than GAP_SECONDS; always refresh the heartbeat."""
        now = self.clock()
        previous = self.last_seen()
        result = None
        if previous is not None and (now - previous).total_seconds() > GAP_SECONDS:
            result = self.run(previous, now, reason)
        self.beat(now)
        return result

    def loop(self, stop):
        self.check('app_start')
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                self.check('wake')
            except Exception:
                LOG.exception('Catch-up check will retry')

    # --- the catch-up run ------------------------------------------------------------------------
    def run(self, since, now, reason):
        if not self._lock.acquire(blocking=False):
            LOG.info('Catch-up already running; skipped duplicate trigger')
            return None
        try:
            gap_hours = round((now - since).total_seconds() / 3600, 2)
            LOG.warning('Catch-up started (%s): no activity from %s to %s (%.2f h)', reason,
                        since.isoformat(timespec='seconds'), now.isoformat(timespec='seconds'), gap_hours)
            steps = {}
            steps['pregame_picks'] = self._step(self.server.capture_cycle)
            missed = []
            steps['mark_missed'] = self._step(lambda: missed.extend(self.mark_missed(since, now)))
            steps['results_and_learning'] = self._step(lambda: self.server.daily_cycle(capture=False))
            entry = {'at': now.isoformat(timespec='seconds'), 'kind': 'catchup', 'reason': reason,
                     'gap_from': since.isoformat(timespec='seconds'), 'gap_hours': gap_hours,
                     'steps': steps, 'missed_pregame_game_ids': missed,
                     'ok': all(value == 'ok' for value in steps.values())}
            self.root.mkdir(parents=True, exist_ok=True)
            with self.history_path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(entry) + '\n')
            LOG.warning('Catch-up finished: steps=%s missed_pregame=%s', steps, missed)
            self.last_run = entry
            return entry
        finally:
            self._lock.release()

    @staticmethod
    def _step(action):
        try:
            action()
            return 'ok'
        except Exception as error:  # one failed step must not stop the later ones
            LOG.exception('Catch-up step failed; the normal worker will retry')
            return f'failed: {str(error)[:160]}'

    def missed_ids(self):
        if not self.missed_path.is_file():
            return set()
        ids = set()
        for line in self.missed_path.read_text(encoding='utf-8').splitlines():
            try:
                ids.add(int(json.loads(line)['game_id']))
            except (ValueError, KeyError, TypeError):
                continue
        return ids

    def mark_missed(self, since, now):
        """Games that started inside the gap with no pregame (FUT) pick saved: record them as missed."""
        import auth
        from app import current_game_day
        saved = {row['game_id'] for row in auth.prediction_history(None)
                 if row.get('captured_state') == 'FUT' and not row.get('excluded_from_performance')}
        already = self.missed_ids()
        first, last = current_game_day(since), current_game_day(now)
        found = []
        day = first
        while day <= last:
            for game in self.server.predictor.fixtures(day):
                if game.get('game_type') != 'Regular season':
                    continue
                start = pd.Timestamp(game['start_time_utc'])
                if not (pd.Timestamp(since) < start <= pd.Timestamp(now)):
                    continue
                if game['game_id'] in saved or game['game_id'] in already:
                    continue
                found.append({'game_id': game['game_id'], 'game_date': str(day),
                              'start_time_utc': game['start_time_utc'],
                              'marked_at': now.isoformat(timespec='seconds'),
                              'reason': 'Mac asleep or app off before puck drop; not back-filled'})
                already.add(game['game_id'])
            day += timedelta(days=1)
        if found:
            self.root.mkdir(parents=True, exist_ok=True)
            with self.missed_path.open('a', encoding='utf-8') as handle:
                for row in found:
                    handle.write(json.dumps(row) + '\n')
        return [row['game_id'] for row in found]

    def history(self, limit=10):
        if not self.history_path.is_file():
            return []
        rows = []
        for line in self.history_path.read_text(encoding='utf-8').splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows[::-1]
