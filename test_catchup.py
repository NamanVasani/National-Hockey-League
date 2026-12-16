"""Sleep-friendly catch-up: gaps of hours/days trigger one ordered, non-duplicated, honest catch-up."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest.mock import patch

import auth
import catchup
from catchup import CatchUp

T0 = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)  # 22:00 New York, 9 Dec game day


def game(game_id, start):
    return {'game_id': game_id, 'game_type': 'Regular season', 'start_time_utc': start.isoformat()}


def make(root, fixtures, saved=()):
    calls = []
    predictor = SimpleNamespace(fixtures=lambda day: fixtures.get(str(day), []))
    server = SimpleNamespace(predictor=predictor,
                             capture_cycle=lambda: calls.append('capture'),
                             daily_cycle=lambda capture=True: calls.append(('results', capture)))
    clock = {'now': T0}
    job = CatchUp(server, root, clock=lambda: clock['now'])
    history = [{'game_id': gid, 'captured_state': 'FUT', 'excluded_from_performance': 0} for gid in saved]
    return job, calls, clock, patch.object(auth, 'prediction_history', lambda _user: history)


def test_no_gap_no_catchup():
    with TemporaryDirectory() as d:
        job, calls, clock, hist = make(d, {})
        with hist:
            assert job.check() is None  # first start: just a heartbeat
            clock['now'] += timedelta(seconds=90)
            assert job.check() is None
        assert calls == [] and not job.history()


def test_overnight_gap_runs_in_order_and_marks_missed_without_backfill():
    with TemporaryDirectory() as d:
        fixtures = {
            '2026-12-10': [game(1, T0 + timedelta(hours=21)),   # started while asleep, no pick -> missed
                           game(2, T0 + timedelta(hours=22)),   # started while asleep, pick saved -> fine
                           game(3, T0 + timedelta(hours=40))],  # still upcoming -> capture handles it
        }
        job, calls, clock, hist = make(d, fixtures, saved={2})
        with hist:
            job.check('app_start')
            clock['now'] = T0 + timedelta(hours=30)  # Mac slept 30 hours
            entry = job.check('wake')
        assert calls == ['capture', ('results', False)]  # picks first, then results + learning
        assert entry['missed_pregame_game_ids'] == [1] and entry['ok'] and entry['gap_hours'] == 30
        assert [json.loads(x)['game_id'] for x in Path(d, 'missed_pregame.jsonl').read_text().splitlines()] == [1]
        assert job.history()[0]['kind'] == 'catchup'


def test_multi_day_gap_and_no_duplicates():
    with TemporaryDirectory() as d:
        fixtures = {f'2026-12-{day}': [game(day, T0 + timedelta(days=day - 10, hours=21))] for day in range(10, 14)}
        job, calls, clock, hist = make(d, fixtures)
        with hist:
            job.beat(T0)
            clock['now'] = T0 + timedelta(days=4)
            first = job.check('wake')
            # A second gap overlapping the same window must not re-mark the same games.
            job.beat(T0)
            second = job.check('wake')
        assert first['missed_pregame_game_ids'] == [10, 11, 12, 13]
        assert second['missed_pregame_game_ids'] == []
        assert len(Path(d, 'missed_pregame.jsonl').read_text().splitlines()) == 4


def test_concurrent_trigger_is_skipped():
    with TemporaryDirectory() as d:
        job, calls, clock, hist = make(d, {})
        gate = threading.Event()
        job.server.capture_cycle = lambda: (calls.append('capture'), gate.wait(2))
        with hist:
            worker = threading.Thread(target=job.run, args=(T0, T0 + timedelta(hours=5), 'wake'))
            worker.start()
            while 'capture' not in calls:
                pass
            assert job.run(T0, T0 + timedelta(hours=5), 'wake') is None
            gate.set()
            worker.join()
        assert calls.count('capture') == 1


def test_failed_step_does_not_block_later_steps():
    with TemporaryDirectory() as d:
        job, calls, clock, hist = make(d, {})
        def broken():
            raise RuntimeError('feed down')
        job.server.capture_cycle = broken
        with hist:
            entry = job.run(T0, T0 + timedelta(hours=8), 'wake')
        assert entry['steps']['pregame_picks'].startswith('failed') and not entry['ok']
        assert calls == [('results', False)]


def test_keep_awake_is_opt_in():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop('ICEEDGE_KEEP_AWAKE', None)
        assert not catchup.keep_awake_enabled()
        os.environ['ICEEDGE_KEEP_AWAKE'] = '1'
        assert catchup.keep_awake_enabled()


if __name__ == '__main__':
    for name, check in list(globals().items()):
        if name.startswith('test_') and callable(check):
            check()
    print('Sleep-friendly catch-up: OK')
