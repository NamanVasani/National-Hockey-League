"""The slow daily job runs once a day even when an outside timer asks for it every 30 minutes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'deploy'))
import actions_job  # noqa: E402
import web_snapshots  # noqa: E402

NOW = datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)


def mode(requested='daily', event='workflow_dispatch', hours=None, error=None):
    finished = None if hours is None else (NOW - timedelta(hours=hours)).isoformat(timespec='seconds')
    with patch.object(web_snapshots, 'last_full_run', return_value=finished, side_effect=error):
        return actions_job.effective_mode(requested, event, NOW)


class DailyOnce(unittest.TestCase):
    def test_repeat_becomes_a_quick_cycle(self):
        self.assertEqual(mode(hours=0.5), 'cycle')
        self.assertEqual(mode(hours=19.9), 'cycle')

    def test_daily_still_runs_when_due_or_unknown(self):
        self.assertEqual(mode(hours=20), 'daily')
        self.assertEqual(mode(hours=None), 'daily')
        with self.assertLogs('actions_job', 'ERROR'):
            self.assertEqual(mode(error=RuntimeError('database asleep')), 'daily')

    def test_other_requests_are_untouched(self):
        self.assertEqual(mode(event='schedule', hours=1), 'daily')
        self.assertEqual(mode(requested='cycle', hours=99), 'cycle')
        self.assertEqual(mode(requested='publish', hours=1), 'publish')


if __name__ == '__main__':
    unittest.main()
