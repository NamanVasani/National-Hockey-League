"""26 Dec 2026 winner data-feed fix (docs/DATA_FEED_FIX_2026_12.md): shootout winners, venue time zones, starting
goalies saved before puck drop. The goal model and the live adaptive_v1 winner model must not change."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'deploy'))
import nhl_context_features as cf  # noqa: E402
import nhl_win_adaptive as wa  # noqa: E402
import nhl_winner_feed as wf  # noqa: E402
from test_live_model_switch import synthetic, training  # noqa: E402


def schedule_game(gid, season=20252026, state='OFF', home=3, away=2, period='SO', offset='-05:00',
                  zone='America/Chicago', start='2025-11-02T00:00:00Z'):
    return {'id': gid, 'season': season, 'gameType': 2, 'gameState': state, 'startTimeUTC': start,
            'venueUTCOffset': offset, 'venueTimezone': zone, 'neutralSite': False,
            'gameOutcome': {'lastPeriodType': period}, 'homeTeam': {'id': 1, 'score': home},
            'awayTeam': {'id': 2, 'score': away}}


def with_shootouts(game, teams, every=6):
    """Store every 6th game like the real API-era history does for shootouts: tied score, correct winner flag."""
    game, teams = game.copy(), teams.copy()
    so = game.game_id[game.index % every == 3]
    for gid in so:
        g = game.game_id == gid
        low = int(min(game.loc[g, 'home_goals'].iloc[0], game.loc[g, 'away_goals'].iloc[0]))
        game.loc[g, ['home_goals', 'away_goals']] = [low, low]
        teams.loc[teams.game_id == gid, 'goals'] = low
    return game, teams, set(so)


def feed_from(game, teams):
    rows = wf.stored_rows(game, teams)
    for r in rows:
        r.update(source='api-web.nhle.com', venue_utc_offset=-5.0 - (r['game_id'] % 3), venue_timezone='America/New_York')
    return wf.merge(None, rows)


class ScheduleRows(unittest.TestCase):
    def test_shootout_final_offset_and_unplayed(self):
        rows = wf.rows_from_schedule([schedule_game(1), schedule_game(2, state='FUT', offset='+01:00'),
                                      {**schedule_game(3), 'gameType': 3}])
        self.assertEqual(len(rows), 2)  # playoff game skipped
        self.assertEqual((rows[0]['home_score_final'], rows[0]['away_score_final'], rows[0]['last_period_type']),
                         (3.0, 2.0, 'SO'))
        self.assertEqual(rows[0]['venue_utc_offset'], -5.0)
        self.assertTrue(np.isnan(rows[1]['home_score_final']))  # no result for a game not played
        self.assertEqual(rows[1]['last_period_type'], '')
        self.assertEqual(rows[1]['venue_utc_offset'], 1.0)
        self.assertEqual(wf._offset_hours('+05:30'), 5.5)
        self.assertTrue(np.isnan(wf._offset_hours(None)))

    def test_stored_fallback_skips_genuine_ties(self):
        game = pd.DataFrame([{'game_id': 1, 'season': 20212022, 'home_goals': 2, 'away_goals': 2},
                             {'game_id': 2, 'season': 20002001, 'home_goals': 1, 'away_goals': 1},
                             {'game_id': 3, 'season': 20212022, 'home_goals': 4, 'away_goals': 1}])
        teams = pd.DataFrame([{'game_id': 1, 'HoA': 'home', 'won': False}, {'game_id': 1, 'HoA': 'away', 'won': True},
                              {'game_id': 2, 'HoA': 'home', 'won': False}, {'game_id': 2, 'HoA': 'away', 'won': False},
                              {'game_id': 3, 'HoA': 'home', 'won': True}, {'game_id': 3, 'HoA': 'away', 'won': False}])
        rows = wf.stored_rows(game, teams)
        self.assertEqual([(r['game_id'], r['home_score_final'], r['away_score_final']) for r in rows], [(1, 2.0, 3.0)])

    def test_api_rows_beat_fallback_rows(self):
        api = wf.rows_from_schedule([schedule_game(1)])
        fallback = [{**api[0], 'home_score_final': 0.0, 'source': 'stored winner flag'}]
        self.assertEqual(wf.merge(api, fallback).iloc[0]['home_score_final'], 3.0)
        self.assertEqual(wf.merge(fallback, api).iloc[0]['home_score_final'], 3.0)


class CleanHistory(unittest.TestCase):
    def setUp(self):
        game, self.teams = synthetic()
        game['venue_time_zone_offset'] = np.nan
        self.game, self.teams, self.so = with_shootouts(game, self.teams)
        self.feed = feed_from(self.game, self.teams)

    def test_copy_only_and_corrections(self):
        before = self.game.copy()
        clean = wf.clean_history(self.game, self.feed)
        pd.testing.assert_frame_equal(self.game, before)  # the input frame is never modified
        self.assertEqual(clean.attrs['clean_shootouts'], len(self.so))
        so = clean.game_id.isin(self.so)
        self.assertTrue((clean.loc[so, 'home_goals'] != clean.loc[so, 'away_goals']).all())
        self.assertTrue(((clean.loc[so, 'home_goals'] - before.loc[so, 'home_goals']).abs()
                         + (clean.loc[so, 'away_goals'] - before.loc[so, 'away_goals']).abs() == 1).all())
        pd.testing.assert_frame_equal(clean.loc[~so, ['home_goals', 'away_goals']], before.loc[~so, ['home_goals', 'away_goals']])
        winner_home = clean.loc[so, 'home_goals'] > clean.loc[so, 'away_goals']
        flag = self.teams[self.teams.HoA == 'home'].set_index('game_id').won
        self.assertTrue((winner_home.to_numpy() == clean.loc[so, 'game_id'].map(flag).to_numpy()).all())
        self.assertEqual(int(clean.venue_time_zone_offset.notna().sum()), len(self.so))
        pd.testing.assert_series_equal(clean.date_time_GMT, before.date_time_GMT)  # start times untouched

    def test_conflicting_scores_are_ignored(self):
        feed = self.feed.copy()
        feed['home_score_final'] = feed['home_score_final'] + 5
        clean = wf.clean_history(self.game, feed)
        pd.testing.assert_frame_equal(clean[['home_goals', 'away_goals']], self.game[['home_goals', 'away_goals']])

    def test_leak_is_gone_and_clean_serving_equals_clean_training(self):
        raw = training(self.game, self.teams)
        so_ids = [g for g in self.so if g > 5020]
        self.assertTrue((raw.loc[so_ids, 'diff_elo_fast'].isna() | (raw.loc[so_ids, 'diff_elo_fast'] == 0)).all())
        clean_game = wf.clean_history(self.game, self.feed)
        full = training(clean_game, self.teams)
        self.assertTrue((full.loc[so_ids, 'diff_elo_fast'] != 0).all())  # real pregame value, as the server gives
        days = pd.to_datetime(clean_game.date_time_GMT).dt.tz_convert('America/New_York').dt.date
        checked = 0
        for row, day in zip(clean_game.itertuples(), days):
            # The synthetic fixture can give a team two games on one New York day; only its first game of each
            # 3-game block is a clean comparison (as in test_live_model_switch). Real NHL teams play once a day.
            if row.game_id not in so_ids or row.Index % 3:
                continue
            history = clean_game[days < day]
            served = wa.AdaptiveServing(history, self.teams[self.teams.game_id.isin(set(history.game_id))]).row(
                row.home_team_id, row.away_team_id, row.date_time_GMT, season=row.season)
            for column in wa.ALL_COLUMNS:
                self.assertAlmostEqual(served[column], float(full.loc[row.game_id, column]), places=9,
                                       msg=f'{row.game_id} {column}')
            checked += 1
        self.assertGreater(checked, 20)


class VenueTimeZones(unittest.TestCase):
    def test_daylight_saving_aware_offset(self):
        self.assertEqual(wf.venue_offset_at('America/New_York', '2026-01-10T00:00:00Z'), -5.0)
        self.assertEqual(wf.venue_offset_at('America/New_York', '2026-10-20T23:00:00Z'), -4.0)
        self.assertEqual(wf.venue_offset_at('America/Phoenix', '2026-10-20T23:00:00Z'), -7.0)
        self.assertTrue(np.isnan(wf.venue_offset_at('Not/AZone', '2026-01-10')))

    def test_home_zones_skip_neutral_sites(self):
        game = pd.DataFrame({'game_id': [1, 2], 'home_team_id': [7, 7],
                             'date_time_GMT': pd.to_datetime(['2026-10-01', '2026-11-01'], utc=True)})
        feed = pd.DataFrame({'game_id': [1, 2], 'venue_timezone': ['America/Denver', 'Europe/Stockholm'],
                             'neutral_site': [False, True]})
        self.assertEqual(wf.home_time_zones(game, feed), {7: 'America/Denver'})

    def test_context_serving_unchanged_without_zones(self):
        source = (ROOT / 'nhl_context_features.py').read_text()
        self.assertIn('self.venue_time_zones = {}', source)  # default: today's behaviour for every existing bundle
        self.assertIn('if venue_offset is None and home_id in self.venue_time_zones', source)


class StartingGoalies(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.now = datetime(2026, 12, 27, 18, 30, tzinfo=timezone.utc)

    def tearDown(self):
        self.folder.cleanup()

    @staticmethod
    def game(gid, minutes, now, state='FUT'):
        return {'game_id': gid, 'season': 20262027, 'state': state, 'home': 'CHI', 'away': 'PHI',
                'game_date': '2026-12-27', 'start_time_utc': (now + timedelta(minutes=minutes)).isoformat()}

    @staticmethod
    def roster(game, home='Commesso', away='Vladar'):
        return {'evidence': {'home': {'starting_goalie': {'number': 40, 'name': home}},
                             'away': {'starting_goalie': {'number': 80, 'name': away}}}}

    def test_only_pregame_captures_are_saved_once_per_change(self):
        games = [self.game(1, 45, self.now), self.game(2, -5, self.now, 'LIVE'), self.game(3, 600, self.now),
                 self.game(4, 30, self.now)]
        fetch = lambda g: None if g['game_id'] == 4 else self.roster(g)  # noqa: E731 - report not published yet
        status = wf.capture_starting_goalies(games, self.root, fetch_roster=fetch, now=self.now)
        self.assertEqual((status['saved'], status['started'], status['too_early'], status['not_published']), (1, 1, 1, 1))
        again = wf.capture_starting_goalies(games, self.root, fetch_roster=fetch, now=self.now)
        self.assertEqual(again['saved'], 0)  # unchanged starter: not written twice
        changed = wf.capture_starting_goalies(games, self.root, fetch_roster=lambda g: self.roster(g, home='Knight'),
                                              now=self.now + timedelta(minutes=10))
        self.assertEqual(changed['saved'], 2)  # game 1 changed starter, game 4 now published
        lines = [json.loads(x) for x in wf.goalie_path(self.root).read_text().splitlines()]
        self.assertTrue(all(pd.Timestamp(x['captured_at']) < pd.Timestamp(x['start_time_utc']) for x in lines))
        self.assertFalse(any(x['used_by_model'] for x in lines))
        start = games[0]['start_time_utc']
        self.assertEqual(wf.pregame_goalies(self.root, 1, start)['home_goalie']['name'], 'Knight')
        self.assertEqual(wf.pregame_goalies(self.root, 1, self.now.isoformat()), None)  # nothing before that time

    def test_errors_are_counted_not_raised(self):
        def broken(game):
            raise RuntimeError('NHL roster source is unavailable.')
        status = wf.capture_starting_goalies([self.game(1, 45, self.now)], self.root, fetch_roster=broken, now=self.now)
        self.assertEqual((status['errors'], status['saved']), (1, 0))


def tree_hashes(root, skip=None):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob('*')) if p.is_file() and (skip is None or skip not in p.parts)}


class PipelineStepAndGoalModelUnchanged(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        game, teams = synthetic()
        game['venue_time_zone_offset'] = np.nan
        self.game, self.teams, _ = with_shootouts(game, teams)
        self.game['season'] = 20202021 + 10001 * (self.game.index // 80)
        release = self.root / 'releases' / 'r1'
        release.mkdir(parents=True)
        self.game.to_csv(release / 'game.csv', index=False)
        self.teams.to_csv(release / 'game_teams_stats.csv', index=False)
        for name in ('goals/api-history/nhl.csv', 'goals/fixed-pair.json', 'goals/goal-model/model.json',
                     'processed/game.csv'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'goal model file {name}\n')
        self.info = pd.DataFrame({'team_id': range(1, 7), 'abbreviation': ['AAA', 'BBB', 'CCC', 'DDD', 'EEE', 'FFF']})
        self.calls = []

    def tearDown(self):
        self.folder.cleanup()

    def fetch(self, abbreviation, season):
        self.calls.append((abbreviation, season))
        return [schedule_game(int(season // 10000) * 1000000 + i, season=season, offset='-07:00', zone='America/Denver')
                for i in range(3)]

    def test_backfill_then_daily_refresh_and_goal_files_byte_identical(self):
        before = tree_hashes(self.root)
        frame_before = pd.read_csv(self.root / 'releases' / 'r1' / 'game.csv')
        now = datetime(2026, 12, 27, 15, tzinfo=timezone.utc)
        current = 20222023
        self.game.loc[self.game.season == current, 'season'] = current  # three stored seasons
        result = wf.pipeline_step(self.root, self.game, self.info, current, [], fetch=self.fetch,
                                  fetch_roster=lambda g: None, now=now, delay=0,
                                  current_clubs=lambda s: list(self.info.abbreviation))
        self.assertEqual(sorted(result['feed']['seasons']), ['20202021', '20212022', '20222023'])
        self.assertEqual(result['feed']['failures'], [])
        self.assertEqual(len({s for _, s in self.calls}), 3)
        self.calls.clear()
        later = wf.pipeline_step(self.root, self.game, self.info, current, [], fetch=self.fetch,
                                 fetch_roster=lambda g: None, now=now + timedelta(hours=2), delay=0,
                                 current_clubs=lambda s: list(self.info.abbreviation))
        self.assertEqual((later['feed'], self.calls), ('fresh', []))  # no requests until the next day
        wf.pipeline_step(self.root, self.game, self.info, current, [], fetch=self.fetch, fetch_roster=lambda g: None,
                         now=now + timedelta(hours=21), delay=0,
                         current_clubs=lambda s: list(self.info.abbreviation))
        self.assertEqual({s for _, s in self.calls}, {current})
        # Nothing outside data/winner_feed changed: the goal model's files and game.csv are byte-identical.
        self.assertEqual(tree_hashes(self.root, skip=wf.FEED_DIR), before)
        pd.testing.assert_frame_equal(pd.read_csv(self.root / 'releases' / 'r1' / 'game.csv'), frame_before)
        self.assertTrue(wf.feed_path(self.root).is_file())

    def test_a_failing_club_keeps_the_old_feed(self):
        def flaky(abbreviation, season):
            if abbreviation == 'CCC':
                raise RuntimeError('HTTP 503')
            return self.fetch(abbreviation, season)
        result = wf.pipeline_step(self.root, self.game, self.info, 20202021, [], fetch=flaky,
                                  fetch_roster=lambda g: None, delay=0, current_clubs=lambda s: list(self.info.abbreviation))
        self.assertTrue(result['feed']['failures'])
        self.assertEqual(len(wf.load(self.root)), 0)
        self.assertNotIn('refreshed_at', json.loads((self.root / wf.FEED_DIR / wf.STATUS_FILE).read_text()))

    def test_goal_model_code_never_reads_the_winner_feed(self):
        for name in ('goal_live.py', 'goal_prediction.py', 'goal_features.py', 'goal_performance.py',
                     'nhl_goal_model.py', 'nhl_goal_model_v2.py', 'nhl_goal_history.py', 'nhl_fixed_pair.py',
                     'enable_goal_model_v2.py', 'nhl_goal_rule.py', 'NHL.py', 'update_data.py'):
            source = (ROOT / name).read_text()
            self.assertNotIn('winner_feed', source, name)
            self.assertNotIn('clean_history', source, name)

    def test_live_adaptive_model_is_not_switched(self):
        self.assertFalse(wf.uses_clean('tie_aware_elo_v2+context_v1+adaptive_v1'))
        self.assertTrue(wf.uses_clean(wf.with_clean('tie_aware_elo_v2')))
        self.assertTrue(cf.uses_context(cf.with_context(wf.with_clean('tie_aware_elo_v2'))))
        app = (ROOT / 'app.py').read_text()
        self.assertIn('if uses_clean(version):', app)  # the feed is read only for a clean_v1 bundle
        self.assertNotIn('clean_v1', (ROOT / 'adopt_adaptive_win_model.py').read_text())

    def test_state_carries_the_feed(self):
        import actions_state
        for name in (wf.FEED_FILE, wf.GOALIE_FILE, wf.STATUS_FILE):
            self.assertIn(f'{wf.FEED_DIR}/{name}', actions_state.EXTRA)
        job = (ROOT / 'deploy' / 'actions_job.py').read_text()
        self.assertLess(job.index("step('inputs'"), job.index("step('winner_feed'"))
        self.assertLess(job.index("step('winner_feed'"), job.index("step('results_and_learning'"))


if __name__ == '__main__':
    unittest.main()
