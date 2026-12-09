"""Offline checks for sport isolation, no-hindsight forecasts and shared pages."""

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

import app
from sports import SPORTS, SportsHub, selection, normalize, train, probabilities, feature_rows, download, source_link, FEATURE_VERSION
from update_data import atomic_json


def match(index=0, sport='football'):
    day = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=index)
    home, away = str(index % 8), str((index + 3) % 8)
    winner = ['home', 'away', 'draw'][index % 3] if sport == 'football' else ['home', 'away'][index % 2]
    return {'game_id': str(index), 'start_time_utc': day.isoformat(), 'game_date': day.date().isoformat(),
            'season': day.year, 'state': 'OFF', 'home': home, 'away': away,
            'home_name': 'Team ' + home, 'away_name': 'Team ' + away,
            'home_participant': {'id': home, 'name': 'Team ' + home, 'logo': None},
            'away_participant': {'id': away, 'name': 'Team ' + away, 'logo': None},
            'home_score': 2 if winner == 'home' else 1,
            'away_score': 2 if winner == 'away' else 1,
            'winner': winner, 'neutral': sport == 'tennis', 'model_eligible': True}


class SportsChecks(unittest.TestCase):
    def test_no_sport_shows_a_video_film(self):
        """The user asked for live animations only (2026-11-24): even with film files present, every sport dashboard
        keeps its canvas animation and the film URLs are not served."""
        from io import BytesIO
        from types import SimpleNamespace
        from production import WSGIHandler
        self.assertEqual(app.SPORT_FILMS, ())
        template = (app.WEB_DIR / 'index.html').read_bytes()
        with TemporaryDirectory() as directory, patch.object(app, 'WEB_DIR', Path(directory)):
            root = Path(directory)
            (root / 'index.html').write_bytes(template)
            films = root / 'sport-films'
            films.mkdir()
            for sport in ('football', 'basketball', 'tennis', 'volleyball'):
                (films / f'{sport}.mp4').write_bytes(b'0123456789')
                (films / f'{sport}.jpg').write_bytes(b'poster')
                html = app.render_page('/', sport)
                self.assertNotIn('<video', html)
                self.assertNotIn('/sport-video.js', html)
                self.assertNotIn('id="arena-canvas"', html)
                self.assertNotIn('motion.js', html)
            service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
                                      SimpleNamespace(game_count=1, refreshed_at=None), False)
            service.server_port = 8000
            try:
                env = {'REQUEST_METHOD': 'GET', 'PATH_INFO': '/sport-films/football.mp4',
                       'HTTP_HOST': '127.0.0.1:8000', 'REMOTE_ADDR': '127.0.0.1', 'wsgi.input': BytesIO(b'')}
                self.assertTrue(WSGIHandler(env, service).status.startswith('404'))
            finally:
                service.server_close()

    def test_source_links_reject_untrusted_hosts(self):
        self.assertIsNone(source_link({'links': [{'href': 'javascript:alert(1)'}, {'href': 'https://evil.example/match'}]}, {}))
        self.assertEqual(source_link({'links': [{'href': 'https://www.espn.com/soccer/match/_/gameId/123'}]}, {}),
                         'https://www.espn.com/soccer/match/_/gameId/123')

    def test_intraday_results_are_excluded_like_serving(self):
        games = [match(0), match(1), match(2)]
        games[2]['home'] = games[0]['home']
        games[1].update(start_time_utc='2024-01-01T18:00:00+00:00', game_date='2024-01-01', home=games[0]['home'])
        rows, _, _, _ = feature_rows(games, 'football')
        changed = deepcopy(games); changed[0].update(home_score=100, winner='away')
        other, _, _, _ = feature_rows(changed, 'football')
        np.testing.assert_allclose(rows[:2], other[:2])
        self.assertFalse(np.allclose(rows[2:], other[2:]))

    def test_new_fixture_participants_get_labeled_cold_start_forecasts(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            games = [match(i) for i in range(140)]
            with patch('model_selection.candidates', return_value=[('logistic', LogisticRegression())]), \
                 patch('sports.V4_COMPETITIONS', {('football', 'ger.1')}):
                hub.fit('football', 'ger.1', games)
            path = hub.directory('football', 'ger.1')
            atomic_json(games, path / 'history.json')
            future = match(); future.update(home='new-club', home_name='New club',
                home_participant={'id': 'new-club', 'name': 'New club'}, state='FUT',
                game_date=date.today().isoformat(), start_time_utc=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
            prediction = hub.predict('football', 'ger.1', future['home'], future['away'], future['game_date'], fixture=future)
            self.assertTrue(prediction['limited_history'])
            self.assertEqual(prediction['participant_history']['home'], 0)
            self.assertAlmostEqual(sum(prediction[side + '_probability'] for side in ('home', 'away', 'draw')), 1)
            self.assertEqual(hub.model('football', 'ger.1')['feature_version'], FEATURE_VERSION)
            with self.assertRaises(ValueError):
                hub.predict('football', 'ger.1', 'injected', future['away'], future['game_date'], fixture=future)

    def test_v4_features_only_offered_to_held_out_winners(self):
        games = [match(i) for i in range(140)]
        with patch('model_selection.candidates', return_value=[('logistic', LogisticRegression())]), \
             patch('sports.V4_COMPETITIONS', {('football', 'ger.1')}):
            v3, _ = train(games, 'football', competition='eng.1')
            v4, _ = train(games, 'football', competition='ger.1')
        self.assertEqual((v3['feature_version'], len(v3['features'])), ('sport_context_v3', 10))
        self.assertEqual((v4['feature_version'], len(v4['features'])), ('sport_context_v4', 14))

    def test_v4_limited_to_clear_held_out_gains(self):
        import sports
        self.assertEqual(sports.V4_COMPETITIONS, {('tennis', 'wta'), ('volleyball', 'womens-college-volleyball')})

    def test_capture_runs_without_training_or_existing_history(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            with patch.object(hub, 'estimates', return_value=([], False)) as estimates, patch.object(hub, 'refresh') as refresh, \
                 patch.dict(os.environ, {'ICEEDGE_AUTO_LEARN': '0'}):
                hub.capture_competition('football', 'eng.1')
            self.assertEqual([call.args[2] for call in estimates.call_args_list],
                [datetime.now(timezone.utc).date().isoformat(), (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()])
            refresh.assert_not_called()

    def test_missing_forecasts_are_persisted_with_reasons_and_retried(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            future = match(); future.update(state='FUT', game_date=date.today().isoformat(),
                start_time_utc=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
            with patch.object(hub, 'board', return_value=([future], False)), patch.object(hub, 'predict', side_effect=RuntimeError('Model training in progress')):
                games, _ = hub.estimates('football', 'eng.1', future['game_date'])
            coverage = hub.coverage('football', 'eng.1', future['game_date'])
            self.assertEqual(coverage['predicted'], 0)
            self.assertEqual(coverage['missing'][0]['reason'], 'Model training in progress')
            prediction = {'winner': 'home', 'winner_name': 'Original pick', 'model_version': 'verified'}
            with patch.object(hub, 'board', return_value=([future], False)), patch.object(hub, 'predict', return_value=prediction):
                hub.estimates('football', 'eng.1', future['game_date'])
            self.assertEqual(hub.coverage('football', 'eng.1', future['game_date'])['predicted'], 1)
            self.assertEqual(hub.coverage('football', 'esp.1', future['game_date'])['scheduled'], 0)

    def test_tbd_draw_slots_are_never_forecast_or_scored(self):
        from sports import result_policy, pick_matches_fixture
        tbd = match(sport='tennis'); tbd.update(away='-4', away_name='TBD')
        policy = result_policy(tbd, 'tennis')
        self.assertFalse(policy['model_eligible'])
        self.assertIn('TBD', policy['exclusion_reason'])
        self.assertTrue(result_policy(match(sport='tennis'), 'tennis')['model_eligible'])
        real = match(sport='tennis')
        self.assertFalse(pick_matches_fixture({'home': real['home'], 'away': '-4', 'away_name': 'TBD'}, dict(real, away='-4'), real['game_date']))
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            now = datetime.now(timezone.utc)
            future = match(sport='tennis'); future.update(state='FUT', game_date=now.date().isoformat(),
                start_time_utc=(now + timedelta(hours=2)).isoformat())
            stale_pick = {'home': future['home'], 'away': '-3', 'home_name': 'A', 'away_name': 'TBD', 'winner': 'home'}
            with hub.ledger() as connection:
                connection.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)', ('tennis', 'atp', future['game_id'],
                    future['game_date'], json.dumps(stale_pick), None, now.isoformat()))
            fresh = {'home': future['home'], 'away': future['away'], 'home_name': 'A', 'away_name': 'B', 'winner': 'away'}
            with patch.object(hub, 'board', return_value=([future], False)), patch.object(hub, 'predict', return_value=fresh):
                games, _ = hub.estimates('tennis', 'atp', future['game_date'])
            self.assertEqual(games[0]['pregame']['away'], future['away'])
            # A TBD pick that was already graded stays visible as excluded, never counted as a hit or miss.
            with hub.ledger() as connection:
                connection.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)', ('tennis', 'atp', 'old', future['game_date'],
                    json.dumps(stale_pick), 'home', now.isoformat()))
            scores = hub.scores('tennis', 'atp')
            self.assertEqual(scores['excluded_placeholder'], 1)
            self.assertEqual(scores['summary']['scored'], 0)

    def test_prediction_finishing_after_start_is_never_saved_as_pregame(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            now = datetime.now(timezone.utc)
            future = match(); future.update(state='FUT', game_date=now.date().isoformat(), start_time_utc=(now + timedelta(seconds=1)).isoformat())
            with patch.object(hub, 'board', return_value=([future], False)), patch.object(hub, 'predict', return_value={'winner': 'home'}), \
                 patch('sports.datetime', wraps=datetime) as clock:
                clock.now.side_effect = [now, now + timedelta(seconds=2), now + timedelta(seconds=3)]
                games, _ = hub.estimates('football', 'eng.1', future['game_date'])
            self.assertIn('started before forecast generation finished', games[0]['prediction_error'])
            self.assertEqual(hub.coverage('football', 'eng.1', future['game_date'])['predicted'], 0)

    def test_nhl_history_uses_only_frozen_picks_without_reprediction(self):
        snapshots = [{'game_id': i, 'captured_state': state, 'correct': correct,
                      'excluded_from_performance': excluded, 'predicted_winner_name': 'Original pick'}
                     for i, state, correct, excluded in [(1, 'FUT', 1, 0), (2, 'FUT', 0, 0),
                        (3, 'FUT', None, 0), (4, 'OFF', None, 0), (5, 'FUT', 1, 1)]]
        payload = {'games': [{'game_id': i} for i in range(1, 7)], 'season': 20262027}
        original = deepcopy(payload)
        with patch.object(app.auth, 'prediction_history', return_value=snapshots) as history:
            records = app.recorded_predictions(payload)
        history.assert_called_once_with(None)
        self.assertEqual(payload, original)
        self.assertEqual([game['pregame_result'] for game in records['games']],
                         ['true', 'false', 'pending', 'not_scored', 'not_scored', 'not_scored'])
        self.assertEqual(records['games'][0]['pregame']['predicted_winner_name'], 'Original pick')
        self.assertIsNone(records['games'][3]['pregame'])
        self.assertIsNone(records['games'][5]['pregame'])

    def test_archives_and_team_history_join_isolated_saved_picks(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            games = [match(i) for i in range(5)]
            original = deepcopy(games)
            prediction = {'winner': 'home', 'winner_name': 'Original pick', 'home_probability': .6,
                          'away_probability': .3, 'draw_probability': .1, 'model_version': 'original'}
            with hub.ledger() as connection:
                for i, result in [(0, 'home'), (1, 'away'), (2, None), (3, 'excluded')]:
                    connection.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',
                        ('football', 'eng.1', str(i), games[i]['game_date'], json.dumps(prediction), result, '2024-01-01'))
                connection.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',
                    ('football', 'esp.1', '4', games[4]['game_date'], json.dumps(prediction), 'home', '2024-01-01'))
            with patch.object(hub, 'history', return_value=games), patch.object(hub, 'predict') as predict:
                archive = hub.request('football', 'eng.1', 'archive', {'season': ['2024']})
                team = hub.request('football', 'eng.1', 'history', {'team': [games[0]['home']]})
            predict.assert_not_called()
            self.assertEqual(games, original)
            self.assertEqual([game['pregame_result'] for game in archive['games']],
                             ['true', 'false', 'pending', 'not_scored', 'not_scored'])
            self.assertEqual(team['games'][0]['pregame']['model_version'], 'original')
            self.assertIsNone(archive['games'][4]['pregame'])
            with hub.ledger() as connection:
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM picks').fetchone()[0], 5)

    def test_render_every_sport_and_module(self):
        for sport in SPORTS:
            for route, meta in app.PAGE_ROUTES.items():
                html = app.render_page(route, sport)
                self.assertNotIn('{{', html)
                self.assertIn(f'data-sport="{sport}"', html)
                self.assertEqual('id="arena-canvas"' in html, route == '/' and sport == 'nhl')  # only NHL keeps an animation
                self.assertEqual('/sport-app.js' in html, sport != 'nhl' and not route.startswith('/goal-'))
                # NHL goal routes use the permanent fixed-model client when its config exists.
                fixed = sport == 'nhl' and route.startswith('/goal-') and (app.PROJECT_DIR/'data/goals/fixed-pair.json').is_file()
                self.assertEqual('/goal-app.js' in html, route.startswith('/goal-') and not fixed)
                self.assertEqual('/fixed-goals.js' in html, fixed)
                if sport != 'nhl':
                    self.assertNotIn('/app.js', html)
                    self.assertNotIn('NHL game day', html)
                    self.assertNotIn('Live NHL intelligence', html)
                    self.assertNotIn('32 verified clubs', html)
                    self.assertNotIn('Find an NHL team', html)
                    self.assertNotIn('Official league feed', html)
                    self.assertIn('?sport=' + sport, html)
        self.assertIn('data-sport="nhl"', app.render_page('/'))
        for sport, competition in [('football', 'nba'), ('../football', 'eng.1'), ('cricket', None), ('rugby', '282')]:
            with self.assertRaises(ValueError): selection(sport, competition)

    def test_normalization_draws_missing_scores_and_no_cross_tour(self):
        competitor = lambda side, identity: {'id': identity, 'type': 'team', 'homeAway': side,
            'score': '1', 'team': {'displayName': identity, 'logo': 'https://evil.example/track.png'}}
        payload = {'leagues': [{'slug': 'eng.1'}], 'events': [{'season': {'year': 2025}, 'competitions': [{'id': '123',
            'date': '2025-01-01T12:00Z', 'status': {'type': {'completed': True}},
            'competitors': [competitor('home', '1'), competitor('away', '2')]}]}]}
        wrong = deepcopy(payload); wrong['leagues'][0]['slug'] = 'nba'
        with self.assertRaises(ValueError): normalize(wrong, 'football', 'eng.1')
        game = normalize(payload, 'football', 'eng.1')[0]
        self.assertEqual(game['winner'], 'draw')
        self.assertIsNone(game['home_participant']['logo'])
        extra = deepcopy(payload)
        extra['events'][0]['competitions'][0]['status']['period'] = 4
        extra['events'][0]['competitions'][0]['competitors'][0].update(score='3', winner=True)
        extra['events'][0]['competitions'][0]['competitors'][1]['score'] = '2'
        extra_game = normalize(extra, 'football', 'eng.1')[0]
        self.assertEqual(extra_game['winner'], 'draw')
        self.assertTrue(extra_game['model_eligible'])
        invalid = deepcopy(payload); invalid['events'][0]['competitions'][0]['competitors'][0].pop('score')
        with self.assertRaises(ValueError): normalize(invalid, 'football', 'eng.1')
        invalid = deepcopy(payload); invalid['events'][0]['competitions'][0]['competitors'][0]['score'] = 'nan'
        with self.assertRaises(ValueError): normalize(invalid, 'football', 'eng.1')
        match_item = payload['events'][0]['competitions'][0]
        tennis = {'leagues': [{'slug': 'atp'}], 'events': [{'groupings': [{'grouping': {'slug': 'womens-singles'}, 'competitions': [match_item]}]}]}
        self.assertEqual(normalize(tennis, 'tennis', 'atp'), [])
        with self.assertRaises(ValueError): download('https://evil.example/api')
        with self.assertRaises(ValueError): download('http://site.api.espn.com/api')

    def test_automatic_prefers_live_competitions_in_every_connected_new_sport(self):
        now = datetime(2026, 10, 18, 12, tzinfo=timezone.utc)
        for sport, config in SPORTS.items():
            if not config.get('feed'): continue
            first, second = [row[0] for row in config['competitions'][:2]]
            with TemporaryDirectory() as directory:
                hub = SportsHub(directory)
                live = match(); live.update(state='LIVE', start_time_utc=(now - timedelta(hours=1)).isoformat())
                future = {**live, 'state': 'FUT', 'start_time_utc': (now + timedelta(hours=1)).isoformat()}
                def board(s, comp, day):
                    if day != now.date().isoformat(): return [], False
                    return ([future] if comp == first else [live, {**live, 'game_id': 'simultaneous'}] if comp == second else []), False
                with patch.object(hub, 'board', side_effect=board):
                    selected = hub.discover_current(sport, now)
                self.assertEqual(selected['competition'], second, sport)
                self.assertEqual(selected['state'], 'live')
        with self.assertRaises(ValueError): SportsHub().current('table-tennis')  # retired 2026-11-19
        self.assertIn('rugby', SPORTS)  # rugby re-enabled in round 2 (2026-12-09)
        with self.assertRaises(ValueError): SportsHub().current('nhl')

    def test_automatic_rolls_to_next_real_fixture_after_competition_finishes(self):
        now = datetime(2026, 10, 18, 12, tzinfo=timezone.utc)
        today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()
        later = (now.date() + timedelta(days=3)).isoformat()
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            hub._calendars = {('basketball', 'wnba'): [tomorrow], ('basketball', 'nba'): [later]}
            finished = match(); finished.update(start_time_utc=now.isoformat(), state='OFF')
            scheduled = {**finished, 'state': 'FUT', 'start_time_utc': later + 'T18:00:00+00:00'}
            def board(sport, comp, day):
                return ([finished] if comp == 'wnba' and day == today else [scheduled] if comp == 'nba' and day == later else []), False
            with patch.object(hub, 'board', side_effect=board):
                result = hub.discover_current('basketball', now)
            self.assertEqual(result['competition'], 'nba')
            self.assertEqual(result['state'], 'upcoming')
            self.assertEqual(result['start_time_utc'], scheduled['start_time_utc'])
            # A calendar entry with no actual fixture must not become an active tournament.
            with patch.object(hub, 'board', return_value=([], False)):
                self.assertEqual(hub.discover_current('basketball', now)['state'], 'recent')

    def test_automatic_keeps_matches_playing_across_midnight(self):
        now = datetime(2026, 10, 18, 0, 30, tzinfo=timezone.utc)
        yesterday = (now.date() - timedelta(days=1)).isoformat()
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            live = match(); live.update(state='LIVE', start_time_utc=(now - timedelta(hours=1)).isoformat())
            def board(sport, comp, day): return ([live] if comp == 'wnba' and day == yesterday else []), False
            with patch.object(hub, 'board', side_effect=board):
                self.assertEqual(hub.discover_current('basketball', now)['competition'], 'wnba')

    def test_automatic_does_not_use_a_delayed_live_feed(self):
        now = datetime(2026, 10, 18, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            live = match(); live.update(state='LIVE', start_time_utc=(now - timedelta(hours=1)).isoformat())
            future = {**live, 'state': 'FUT', 'start_time_utc': (now + timedelta(hours=1)).isoformat()}
            def board(sport, comp, day):
                if day != now.date().isoformat(): return [], False
                return ([live], True) if comp == 'wnba' else ([future], False)
            with patch.object(hub, 'board', side_effect=board):
                self.assertEqual(hub.discover_current('basketball', now)['competition'], 'nba')

    def test_current_discovery_is_coalesced_and_cached(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            started, release = threading.Event(), threading.Event()
            def discover(sport):
                started.set(); self.assertTrue(release.wait(2))
                return {'competition': 'wnba', 'message': 'Playing now', 'state': 'live'}
            with patch.object(hub, 'discover_current', side_effect=discover) as request:
                self.assertTrue(hub.current('basketball')['checking'])
                self.assertTrue(started.wait(1))
                for _ in range(10): self.assertTrue(hub.current('basketball')['checking'])
                release.set()
                deadline = time.monotonic() + 2
                while (result := hub.current('basketball'))['checking'] and time.monotonic() < deadline:
                    time.sleep(.001)
                self.assertFalse(result['checking'])
                self.assertEqual(result['competition'], 'wnba')
                self.assertEqual(request.call_count, 1)

    def test_automatic_navigation_and_nhl_are_separate(self):
        for sport, config in SPORTS.items():
            if sport == 'nhl': continue
            comp = config['competitions'][-1][0]
            for route in app.PAGE_ROUTES:
                automatic = app.render_page(route, sport, comp, True, {'message': 'Playing now'})
                manual = app.render_page(route, sport, comp)
                self.assertIn('data-auto-competition="true"', automatic)
                self.assertIn('value="auto" selected', automatic)
                self.assertIn('competition=auto', automatic)
                self.assertIn('data-auto-competition="false"', manual)
                self.assertIn('competition=' + comp, manual)
        for route in app.PAGE_ROUTES:
            self.assertEqual(app.render_page(route), app.render_page(route, 'nhl', 'nhl', True))

    def test_features_do_not_see_current_result(self):
        games = [match(i) for i in range(140)]
        rows, labels, dates, _ = feature_rows(games, 'football')
        changed = deepcopy(games); changed[80]['home_score'] = 100; changed[80]['winner'] = 'home'
        other, _, _, _ = feature_rows(changed, 'football')
        np.testing.assert_allclose(rows[80], other[80])
        self.assertFalse(np.allclose(rows[81:], other[81:]))
        bundle, fitted = train(games, 'football')
        self.assertLess(dates[bundle['report']['training_games'] - 1][:10], bundle['report']['test_start'][:10])
        from model_selection import predicted
        p = dict(zip(fitted.classes_, predicted(fitted, [rows[-1]])[0]))
        self.assertAlmostEqual(sum(p.values()), 1)
        self.assertEqual(set(p), {'home', 'away', 'draw'})
        same_time = [match(0), match(1)]
        same_time[1]['start_time_utc'] = same_time[0]['start_time_utc']
        same_time[1]['home'] = same_time[0]['home']
        simultaneous, _, _, _ = feature_rows(same_time, 'football')
        changed = deepcopy(same_time)
        changed[0]['home_score'] = 100
        changed[0]['winner'] = 'away'
        other, _, _, _ = feature_rows(changed, 'football')
        np.testing.assert_allclose(simultaneous, other)

    def test_unknown_individual_results_are_not_draws(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            path = hub.directory('tennis', 'atp'); path.mkdir(parents=True)
            game = match(0, 'tennis'); game.update(winner='draw', home_score=0, away_score=0)
            atomic_json([game], path / 'history.json')
            cleaned = hub.history('tennis', 'atp')[0]
            self.assertFalse(cleaned['model_eligible'])
            self.assertIsNone(cleaned['winner'])

    def test_test_outcomes_do_not_choose_members(self):
        from model_selection import select_models
        x = np.linspace(-3, 3, 180).reshape(-1, 1)
        y = (x[:, 0] > 0).astype(int)
        order = np.random.default_rng(42).permutation(len(x))
        x, y = x[order], y[order]
        candidates = [('small', LogisticRegression(C=.01)), ('large', LogisticRegression(C=1))]
        with patch('model_selection.candidates', return_value=candidates):
            _, first = select_models(x[:100], y[:100], x[100:140], y[100:140], x[140:], y[140:])
            _, second = select_models(x[:100], y[:100], x[100:140], y[100:140], x[140:], 1 - y[140:])
        self.assertEqual(first['selected_members'], second['selected_members'])

    def test_json_inference_matches_sklearn(self):
        rng = np.random.default_rng(42)
        for classes in (['away', 'home'], ['away', 'draw', 'home']):
            x = rng.normal(size=(150, 5)); y = np.asarray(classes * (150 // len(classes)))
            scaler = StandardScaler().fit(x); model = LogisticRegression(C=.1).fit(scaler.transform(x), y)
            bundle = {'classes': model.classes_.tolist(), 'mean': scaler.mean_.tolist(), 'scale': scaler.scale_.tolist(),
                      'coefficients': model.coef_.tolist(), 'intercept': model.intercept_.tolist()}
            expected = model.predict_proba(scaler.transform(x[:1]))[0]
            np.testing.assert_allclose(list(probabilities(bundle, x[0]).values()), expected)

    def test_player_side_symmetry(self):
        from model_selection import predicted
        bundle, fitted = train([match(i, 'tennis') for i in range(150)], 'tennis')
        row = [.3, .2, 1.5, -1, 0] + [0] * (len(bundle['features']) - 5)
        p = dict(zip(fitted.classes_, predicted(fitted, [row], True)[0]))
        flipped = dict(zip(fitted.classes_, predicted(fitted, [-np.asarray(row)], True)[0]))
        self.assertAlmostEqual(p['home'], flipped['away'])

    def test_ledger_freezes_and_separates_competitions(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            upcoming = match(); upcoming.update(state='FUT', game_date=date.today().isoformat(),
                start_time_utc=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
            prediction = {'winner': 'home', 'home_probability': .6, 'away_probability': .3, 'draw_probability': .1, 'model_version': 'a'}
            with patch.object(hub, 'board', return_value=([upcoming], False)), patch.object(hub, 'predict', return_value=prediction):
                hub.estimates('football', 'eng.1', upcoming['game_date'])
                hub.estimates('football', 'esp.1', upcoming['game_date'])
            altered = {**prediction, 'winner': 'away', 'model_version': 'b'}
            with patch.object(hub, 'board', return_value=([upcoming], False)), patch.object(hub, 'predict', return_value=altered):
                games, _ = hub.estimates('football', 'eng.1', upcoming['game_date'])
                self.assertEqual(games[0]['pregame']['model_version'], 'a')
            final = {**upcoming, 'state': 'OFF', 'winner': 'home'}
            with patch.object(hub, 'board', return_value=([final], False)):
                hub.estimates('football', 'eng.1', upcoming['game_date'])
            self.assertEqual(hub.scores('football', 'eng.1')['days'][0]['success_points'], 1)
            self.assertEqual(hub.scores('football', 'esp.1')['days'][0]['pending'], 1)
            final['game_id'] = 'never-recorded'
            with patch.object(hub, 'board', return_value=([final], False)):
                games, _ = hub.estimates('football', 'eng.1', upcoming['game_date'])
                self.assertEqual(games[0]['pregame_result'], 'not_scored')

    def test_pick_transactions_finish_before_next_model_prediction(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            upcoming = match(); upcoming.update(state='FUT', game_date=date.today().isoformat(),
                start_time_utc=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
            calls = []
            def predict(*args, **kwargs):
                if calls:
                    with sqlite3.connect(hub.root / 'predictions.sqlite3', timeout=0) as connection:
                        self.assertEqual(connection.execute('SELECT COUNT(*) FROM picks').fetchone()[0], 1)
                        connection.execute("UPDATE picks SET result=result")
                calls.append(args)
                return {'winner': 'home', 'model_version': 'verified'}
            with patch.object(hub, 'board', return_value=([upcoming, {**upcoming, 'game_id': 'second'}], False)), patch.object(hub, 'predict', side_effect=predict):
                hub.estimates('football', 'eng.1', upcoming['game_date'])
            self.assertEqual(len(calls), 2)

    def test_frozen_release_prediction_survives_promotion(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            path = hub.directory('football', 'eng.1'); path.mkdir(parents=True)
            atomic_json([match(i) for i in range(140)], path / 'history.json')
            with patch('model_selection.candidates', return_value=[('logistic', LogisticRegression())]):
                hub.fit('football', 'eng.1')
                original = hub.model('football', 'eng.1')
                hub.fit('football', 'eng.1')
            with patch.object(hub, 'model', return_value=original):
                result = hub.predict('football', 'eng.1', '0', '3', date.today().isoformat())
                self.assertEqual(result['model_version'], original['version'])
            hub._fitted_cache.clear()
            artifact = path / 'releases' / original['_release'] / 'model.joblib'
            artifact.write_bytes(b'tampered')
            with patch.object(hub, 'model', return_value=original), self.assertRaises(RuntimeError):
                hub.predict('football', 'eng.1', '0', '3', date.today().isoformat())

    def test_missing_and_corrupt_models_fail_closed(self):
        with TemporaryDirectory() as directory:
            hub = SportsHub(directory)
            with self.assertRaises(RuntimeError): hub.predict('football', 'eng.1', '1', '2', date.today().isoformat())
            path = hub.directory('football', 'eng.1'); path.mkdir(parents=True)
            bundle, _ = train([match(i) for i in range(140)], 'football')
            bundle['version'] = hashlib.sha256(json.dumps(bundle, sort_keys=True).encode()).hexdigest()
            atomic_json(bundle, path / 'model.json'); self.assertIsNotNone(hub.model('football', 'eng.1'))
            bundle['trained_games'] += 1; atomic_json(bundle, path / 'model.json')
            with self.assertRaises(RuntimeError): hub.model('football', 'eng.1')
            with self.assertRaises(ValueError): hub.request('football', 'eng.1', 'status', {'url': ['https://evil.example']})


if __name__ == '__main__':
    unittest.main()
