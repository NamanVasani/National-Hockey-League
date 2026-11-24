"""NHL statistics reports are read in sorted 100-row pages (API cap since 2026-11-20)."""
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import update_data


def fake_api(total, page_cap=100):
    rows = [{'gameId': 2026020000 + i // 2, 'teamId': i % 2 + 1, 'playerId': 8470000 + i % 2} for i in range(total)]
    calls = []

    def fetch(url, timeout=30):
        query = parse_qs(urlsplit(url).query)
        start, limit = int(query['start'][0]), int(query['limit'][0])
        calls.append((start, limit))
        size = page_cap if limit < 0 else min(limit, page_cap)
        return {'data': rows[start:start + size], 'total': total}
    return fetch, calls


class ReportPageChecks(unittest.TestCase):
    def test_reads_every_page(self):
        fetch, calls = fake_api(716)
        with patch.object(update_data, '_fetch_json_once', fetch):
            rows = update_data.fetch_report('team/summary', 20262027)
        self.assertEqual(len(rows), 716)
        self.assertEqual([c[0] for c in calls], list(range(0, 716, 100)))

    def test_short_or_changing_total_is_rejected(self):
        def fetch(url, timeout=30):
            start = int(parse_qs(urlsplit(url).query)['start'][0])
            return {'data': [] if start else [{'gameId': 1, 'teamId': 1}], 'total': 5}
        with patch.object(update_data, '_fetch_json_once', fetch):
            with self.assertRaises(RuntimeError):
                update_data.fetch_report('team/summary', 20262027)


class TransparentPageChecks(unittest.TestCase):
    def test_limit_minus_one_goalie_request_is_completed(self):
        fetch, calls = fake_api(754)
        with patch.object(update_data, '_fetch_json_once', fetch):
            payload = update_data.fetch_json(update_data.API_BASE + '/goalie/summary?isGame=true&start=0&limit=-1&cayenneExp=seasonId%3D20262027')
        self.assertEqual(len(payload['data']), 754)

    def test_other_hosts_are_untouched(self):
        fetch, calls = fake_api(754)
        with patch.object(update_data, '_fetch_json_once', fetch):
            payload = update_data.fetch_json('https://api-web.nhle.com/v1/schedule/2026-11-20?limit=-1&start=0')
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
