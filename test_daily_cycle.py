"""Offline end-to-end checks for daily gating, releases and both login callbacks."""

from datetime import date, datetime, timezone
from io import BytesIO
from html.parser import HTMLParser
import json
from pathlib import Path
import threading
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlparse

import pandas as pd

import app
from NHL import BASE_STATS
import auth
from production import WSGIHandler
from update_data import atomic_csv, atomic_json
import update_data


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 6, 12, tzinfo=timezone.utc)


class OvernightClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 7, 1, 30, tzinfo=timezone.utc)


def check_daily_gate():
    assert app.current_game_day(datetime(2026, 10, 7, 1, 30, tzinfo=timezone.utc)) == date(2026, 10, 6)
    assert app.current_game_day(datetime(2026, 10, 7, 4, tzinfo=timezone.utc)) == date(2026, 10, 7)
    assert app.current_game_day(datetime(2026, 1, 7, 4, 30, tzinfo=timezone.utc)) == date(2026, 1, 6)
    assert app.current_game_day(datetime(2026, 1, 7, 5, tzinfo=timezone.utc)) == date(2026, 1, 7)
    boards = {
        date(2026, 10, 5): [{'id': 1, 'gameState': 'OFF'}, {'id': 2, 'gameState': 'OFF'}],
        date(2026, 10, 6): [{'id': 3, 'gameState': 'LIVE'}],
    }
    predictor = SimpleNamespace(game_ids={1}, game_count=1, refreshed_at=None,
        data_cutoff=date(2026, 10, 5), scoreboard=lambda day: boards.get(day, []),
        scheduled_predictions=Mock(return_value=[]), live_predictions=Mock(return_value=[]))
    predictor.prediction_coverage = Mock(return_value={'missing_game_ids': []})
    server = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
    server.maybe_learn = Mock()
    server.maybe_learn_live = Mock()
    server.prediction_scores = Mock()
    try:
        with patch.object(app, 'datetime', FixedClock):
            server.daily_cycle()
            assert predictor.scheduled_predictions.called  # learning never blocks pregame capture
            predictor.live_predictions.assert_called_with(date(2026, 10, 6), forecasts_ready=False)
            assert {row['game_id'] for row in server.maybe_learn.call_args[0][0]} == {1, 2}
            assert 'verified model' in server.require_forecast_ready('2026-10-06')
            predictor.game_ids.add(2)
            server.daily_cycle()
            assert {call.args[0] for call in predictor.scheduled_predictions.call_args_list} == {date(2026, 10, 6), date(2026, 10, 7)}
            with patch.object(app, 'datetime', OvernightClock):
                assert app.parse_live_date('2026-10-06') == date(2026, 10, 6)
                server.daily_cycle()
                assert predictor.scheduled_predictions.call_args_list[-2].args[0] == date(2026, 10, 6)
                try:
                    server.require_forecast_ready('2026-10-07')
                    raise AssertionError('UTC midnight unlocked the next NHL day')
                except ValueError as error:
                    assert 'Future-day predictions' in str(error)
            boards[date(2026, 10, 6)][0]['gameState'] = 'FINAL'
            server.daily_cycle()
            assert predictor.scheduled_predictions.call_args_list[-2].args[0] == date(2026, 10, 6)
            boards[date(2026, 10, 5)].append({'id': 4, 'gameState': 'LIVE'})
            assert 'unfinished' in server.require_forecast_ready('2026-10-06')
            boards[date(2026, 10, 5)].pop()
            predictor.game_ids.add(3)
            server.daily_cycle()
            assert predictor.scheduled_predictions.call_args_list[-2].args[0] == date(2026, 10, 6)
            try:
                first_target = '2026-10-07'
                server.require_forecast_ready(first_target)
                raise AssertionError('Future-day forecasts were released early')
            except ValueError as error:
                assert 'Future-day predictions' in str(error)
    finally:
        server.server_close()

    first_start = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
    first_start.maybe_learn_live = Mock()
    try:
        with patch.object(app.time, 'monotonic', return_value=0), patch.object(app.threading, 'Thread') as thread:
            first_start.maybe_learn([{'game_id': 999, 'state': 'OFF'}])
            assert thread.return_value.start.called  # no ten-minute delay on a fresh process
    finally:
        first_start.server_close()


def check_private_daily_evaluation():
    predictor = SimpleNamespace(game_ids=set(), game_count=0, refreshed_at=None,
        data_cutoff=date(2026, 10, 5), scoreboard=lambda day: [],
        scheduled_predictions=Mock(return_value=[]))
    predictor.prediction_coverage = Mock(return_value={'missing_game_ids': []})
    server = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
    server.prediction_scores = Mock(return_value={'total': {'scored': 4, 'pending': 1}})
    try:
        with patch.object(app, 'datetime', FixedClock), patch.object(app, 'write_prospective_report') as writer:
            server.daily_cycle()
            server.daily_cycle()
            assert writer.call_count == 1  # counters/date unchanged; no per-poll rewrite
            assert all(not call.kwargs['refresh_snapshots'] for call in predictor.scheduled_predictions.call_args_list)
            server._prepared_dates.clear()
            server._refresh_after_learning = True
            server.daily_cycle()
            assert predictor.scheduled_predictions.call_args.kwargs['refresh_snapshots']
            server.daily_cycle()
            assert not predictor.scheduled_predictions.call_args.kwargs['refresh_snapshots']
            server.prediction_scores.return_value['total']['scored'] = 5
            server.prediction_scores.return_value['total']['pending'] = 0
            writer.side_effect = OSError('disk temporarily unavailable')
            with patch.object(app.logging, 'getLogger') as logger:
                server.daily_cycle()
                assert logger.return_value.exception.called
            writer.side_effect = None
            server.daily_cycle()
            assert writer.call_count == 3  # failed report did not suppress the retry
            predictor.scheduled_predictions.reset_mock()
            def failed_results(_):
                assert predictor.scheduled_predictions.call_count == 2  # capture precedes result I/O
                raise RuntimeError('results unavailable')
            predictor.scoreboard = Mock(side_effect=failed_results)
            with patch.object(app.logging, 'getLogger'):
                server.daily_cycle()
            assert predictor.scheduled_predictions.called  # schedule capture survives a results-feed outage
            predictor.scheduled_predictions.reset_mock()
            def failed_schedule(day, **_):
                if day == date(2026, 10, 6):
                    raise RuntimeError('today schedule unavailable')
                return []
            predictor.scheduled_predictions.side_effect = failed_schedule
            predictor.scoreboard = lambda _: []
            server.prediction_scores.reset_mock()
            with patch.object(app.logging, 'getLogger'):
                server.daily_cycle()
            assert predictor.scheduled_predictions.call_args.args[0] == date(2026, 10, 7)
            assert server.prediction_scores.called  # a schedule outage cannot block result reconciliation
    finally:
        server.server_close()


def check_background_cycle_without_browser():
    predictor = SimpleNamespace(game_ids=set(), game_count=0, refreshed_at=None,
        data_cutoff=date(2026, 10, 5), scoreboard=lambda day: [])
    server = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
    generated, scored = threading.Event(), threading.Event()
    predictor.scheduled_predictions = Mock(side_effect=lambda *args, **kwargs: generated.set())
    predictor.prediction_coverage = Mock(return_value={'missing_game_ids': []})
    server.prediction_scores = Mock(side_effect=lambda: scored.set())
    predictor.collect_pregame_inputs = Mock(return_value={'observed': 0})
    goal_started = threading.Event()
    server.goals.cycle = Mock(side_effect=lambda stop, **kwargs: goal_started.set())
    server.goals.training_cycle = Mock()
    try:
        with patch.object(app, 'datetime', FixedClock), patch('nhl_starter_model.refresh_current', return_value={'state': 'not_trained'}):
            server.start_worker()
            assert generated.wait(2), 'Background worker did not generate picks without a browser request'
            assert scored.wait(2), 'Background worker did not update performance without a browser request'
            assert goal_started.wait(2), 'Goal worker did not start independently of browser requests'
            assert 'goals' in server._worker_threads, 'Goal worker must be registered for health monitoring'
            assert 'goals-training' in server._worker_threads and 'goals-other' not in server._worker_threads
            assert [(call.args[0], call.kwargs['refresh_snapshots']) for call in
                    predictor.scheduled_predictions.call_args_list] == [
                        (date(2026, 10, 6), False), (date(2026, 10, 7), False)]
    finally:
        server.server_close()


def check_release_and_partial_statistics():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        data_dir = root / 'data' / 'processed'
        data_dir.mkdir(parents=True)
        old = SimpleNamespace(data_dir=data_dir, model_path=root / 'old.joblib',
                              game_ids={1, 2}, game_count=2, refreshed_at=None)
        old.model_path.write_bytes(b'old-test-artifact')
        atomic_csv(pd.DataFrame({'game_id': [1, 2]}), data_dir / 'game.csv')
        server = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, old, False)
        published = [1, 2, 3, 4]

        def download(start, end, staging, source):
            assert source == data_dir  # preserve all processed historical seasons
            atomic_csv(pd.DataFrame({'game_id': published, 'type': ['R'] * len(published),
                'date_time_GMT': ['2026-10-05T12:00:00Z'] * len(published)}), staging / 'game.csv')
            team_rows = [{'game_id': game, 'team_id': team, 'HoA': side,
                **{column: 1 for column in BASE_STATS}, 'won': team == 1,
                'faceOffWinPercentage': 50} for game in published
                for team, side in ((1, 'home'), (2, 'away'))]
            goalie_rows = [{'game_id': game, 'team_id': team, 'player_id': team+10,
                'shots': 10, 'saves': 9, 'evenShotsAgainst': 10,
                'powerPlayShotsAgainst': 0, 'shortHandedShotsAgainst': 0,
                'savePercentage': 90, 'evenStrengthSavePercentage': 90,
                'powerPlaySavePercentage': float('nan')} for game in published for team in (1, 2)]
            atomic_csv(pd.DataFrame(team_rows), staging / 'game_teams_stats.csv')
            atomic_csv(pd.DataFrame(goalie_rows), staging / 'game_goalie_stats.csv')
            atomic_csv(pd.DataFrame({'team_id': [1]}), staging / 'team_info.csv')
            atomic_json({}, staging / 'metadata.json')

        def train(dataset, model, *, incumbent):
            assert set(dataset['game_id']) == {1, 2, 3}  # exclude partial current-day result 4
            assert incumbent == {}
            model.write_bytes(b'test-artifact')

        def candidate(data, model):
            if not model.is_file():
                raise RuntimeError('Model is missing')
            ids = set(pd.read_csv(data / 'game.csv')['game_id'])
            return SimpleNamespace(data_dir=data, model_path=model, game_ids=ids, game_count=len(ids))

        try:
            with patch.object(app, 'PROJECT_DIR', root), patch.object(app, 'update', download), \
                    patch.object(app, 'build_team_features', lambda game, teams: teams), \
                    patch.object(app, 'build_goalie_features', lambda game, goalies: goalies), \
                    patch.object(app, 'assemble_dataset', lambda game, teams, goalies: game), \
                    patch.object(app, 'train_and_evaluate', train), patch.object(app, 'Predictor', candidate), \
                    patch.object(app, 'verified_model_bundle', return_value=({}, 'test')), \
                    patch.object(app, 'promotion_quality', return_value={'accepted': True}), \
                    patch.object(app, 'recent_quality', return_value={'checked': True, 'accepted': True, 'games': 150}):
                published[:] = [1, 2, 4]
                server._learn([3])
                assert server.predictor is old
                assert not (root / 'data' / 'active_model.json').exists()
                published[:] = [1, 2, 3, 4]
                with patch.object(app, 'promotion_quality', return_value={'accepted': False}):
                    server._learn([3])
                    assert server.predictor is old and not (root / 'data' / 'active_model.json').exists()
                    assert list((root / 'data' / 'releases').glob('rejected-*/promotion.json'))
                    assert app.learning_history(path=root / 'data' / 'operations' / 'learning_history.jsonl')[0]['accepted'] is False
                server._learn([3])
                assert server.predictor.game_ids == {1, 2, 3}
                release = json.loads((root / 'data' / 'active_model.json').read_text())
                assert (root / release['model']).is_file()
                assert app.configured_predictor().game_ids == {1, 2, 3}
                assert release['previous_model'] == 'old.joblib'
                current_model = root / release['model']
                current_model.rename(current_model.with_suffix('.unavailable'))
                assert app.configured_predictor().game_ids == {1, 2}  # verified prior release fallback
        finally:
            server.server_close()


def check_wsgi_accounts_and_social_callbacks():
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'accounts.sqlite3'):
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=0, refreshed_at=None, data_cutoff=date(2026, 10, 5),
                active_teams=[], archive_seasons=Mock(return_value=[{'season': 20252026, 'label': '2025–26 season'},
                    {'season': 20262027, 'label': '2026–27 season'}]),
                game_archive=Mock(return_value={'season': 20252026, 'games': [], 'total_games': 0})), False)
        service.server_port = 8000

        def request(method, path, body=b'', cookie='', origin=None, content_type='application/json', host='127.0.0.1:8000'):
            route = urlparse(path)
            env = {'REQUEST_METHOD': method, 'PATH_INFO': route.path, 'QUERY_STRING': route.query,
                   'HTTP_HOST': host, 'HTTP_COOKIE': cookie, 'CONTENT_TYPE': content_type,
                   'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body)}
            if origin:
                env['HTTP_ORIGIN'] = origin
            return WSGIHandler(env, service)

        try:
            assert request('GET', '/health').status.startswith('200')
            assert request('GET', '/health', host='evil.test').status.startswith('421')
            assert request('GET', '/api/archive?season=20252026').status.startswith('401')
            credentials = json.dumps({'email': 'fan@example.test', 'password': 'Strong-password-123'}).encode()
            assert request('POST', '/api/auth/signup', credentials, origin='https://evil.test').status.startswith('403')
            signup = request('POST', '/api/auth/signup', credentials)
            assert signup.status.startswith('200')
            cookie = next(value.split(';')[0] for name, value in signup.response_headers if name == 'Set-Cookie')
            for route, (key, title, _heading, _description) in app.PAGE_ROUTES.items():
                assert request('GET', route).status.startswith('303')
                response = request('GET', route, cookie=cookie)
                assert response.status.startswith('200')
                html = response.body.decode()
                assert f'data-page="{key}"' in html and f'<title>{title} — IceEdge NHL</title>' in html
                assert html.count('aria-current="page"') == 1
                assert '<!-- page:' not in html and '{{PAGE_' not in html
            assert request('GET', '/not-a-page', cookie=cookie).status.startswith('404')
            service.predictor.scoreboard = Mock(side_effect=RuntimeError('provider temporarily unavailable'))
            service.predictor.predict = Mock(return_value={'home_probability': .6})
            with patch.object(app, 'datetime', FixedClock):
                prediction = request('POST', '/api/predict', json.dumps({
                    'home': 'DET', 'away': 'WPG', 'game_date': '2026-10-06'}).encode(), cookie=cookie)
                assert prediction.status.startswith('200')
                assert json.loads(prediction.body)['home_probability'] == .6
                assert 'Results check delayed' in json.loads(prediction.body)['forecast_message']
                future = request('POST', '/api/predict', json.dumps({
                    'home': 'DET', 'away': 'WPG', 'game_date': '2026-10-07'}).encode(), cookie=cookie)
                assert future.status.startswith('400')
                service.predictor.predict.assert_called_once()
            service.predictor.live_predictions = Mock(return_value=[])
            service.predictor.prediction_coverage = Mock(return_value={'scheduled': 0, 'predicted': 0})
            with patch.object(app, 'current_game_day', return_value=date(2026, 11, 20)):
                assert request('GET', '/api/estimates?date=2026-10-07', cookie=cookie).status.startswith('400')
                assert not service.predictor.live_predictions.called
                assert request('GET', '/api/estimates?date=2026-10-08', cookie=cookie).status.startswith('200')
                service.predictor.live_predictions.assert_called_once_with(date(2026, 10, 8), True)
                assert request('GET', '/api/live?date=2026-10-08', cookie=cookie).status.startswith('400')
            status = request('GET', '/api/status', cookie=cookie)
            assert json.loads(status.body)['archive_seasons'][0]['season'] == 20252026
            archive = request('GET', '/api/archive?season=20252026', cookie=cookie)
            assert archive.status.startswith('200') and json.loads(archive.body)['season'] == 20252026
            service.predictor.game_archive.assert_called_once_with('20252026')
            for query in ('', '?date=2026-10-05', '?season=20252026&season=20262027',
                          '?season=20252026&date=2026-10-05'):
                assert request('GET', '/api/archive' + query, cookie=cookie).status.startswith('400')
            assert service.predictor.game_archive.call_count == 1
            assert request('POST', '/api/auth/logout', cookie=cookie).status.startswith('200')
            assert request('GET', '/', cookie=cookie).status.startswith('303')
            assert request('POST', '/api/auth/login', credentials).status.startswith('200')

            with patch.dict('os.environ', {'ICEEDGE_PUBLIC_ORIGIN': 'https://iceedge.example',
                    'GOOGLE_CLIENT_ID': 'google-test', 'GOOGLE_CLIENT_SECRET': 'test-secret',
                    'GOOGLE_REDIRECT_URI': 'https://iceedge.example/api/auth/google/callback',
                    'APPLE_CLIENT_ID': 'apple-test', 'APPLE_CLIENT_SECRET': 'test-secret',
                    'APPLE_REDIRECT_URI': 'https://iceedge.example/api/auth/apple/callback'}):
                # Localhost requests keep their own base URL, so OAuth checks use the public host.
                PUBLIC_HOST = 'iceedge.example'
                for provider in ('google', 'apple'):
                    redirect = request('GET', f'/api/auth/{provider}', host=PUBLIC_HOST)
                    location = next(value for name, value in redirect.response_headers if name == 'Location')
                    query = parse_qs(urlparse(location).query)
                    assert query.get('prompt') == ['select_account'] if provider == 'google' else query.get('response_mode') == ['form_post']
                    state_cookie = next(value.split(';')[0] for name, value in redirect.response_headers if name == 'Set-Cookie')
                    callback = f'/api/auth/{provider}/callback'
                    params = urlencode({'state': query['state'][0], 'code': 'provider-test-code'})
                    with patch.object(auth, 'verified_profile', return_value={
                            'email': f'{provider}@example.test', 'subject': 'provider-test-id'}) as verified:
                        response = (request('GET', callback + '?' + params, cookie=state_cookie, host=PUBLIC_HOST)
                                    if provider == 'google' else
                                    request('POST', callback, params.encode(), cookie=state_cookie,
                                            content_type='application/x-www-form-urlencoded', host=PUBLIC_HOST))
                        assert response.status.startswith('303')
                        assert ('Location', '/') in response.response_headers
                        assert verified.call_args.args[0] == provider
                        assert any('ie_session=' in value and 'Secure' in value
                                   for name, value in response.response_headers if name == 'Set-Cookie')
                assert ('Location', '/') not in request('GET', '/api/auth/google/callback?state=wrong&code=x', host=PUBLIC_HOST).response_headers
            live_pick = {'game_date': '2026-10-06', 'away': 'DET', 'home': 'WPG',
                         'away_name': 'Detroit', 'home_name': 'Winnipeg', 'winner': 'WPG',
                         'winner_name': 'Winnipeg', 'home_probability': .6}
            auth.record_prediction(1, live_pick, 'LIVE')
            assert auth.finalize_prediction(1, 'WPG')['correct'] is None
            assert auth.prediction_scoreboard()['total']['scored'] == 0
        finally:
            service.server_close()


def check_game_archive():
    predictor = object.__new__(app.Predictor)
    predictor._cache_lock = threading.Lock()
    predictor._feed_lock = app.defaultdict(threading.RLock)
    predictor._feed_retry = {}
    predictor._archive_cache = {}
    predictor.latest_season = 20262027
    predictor.names_by_id = {4: 'Philadelphia Flyers', 14: 'Tampa Bay Lightning', 9: 'Ottawa Senators',
                            6: 'Boston Bruins', 52: 'Winnipeg Jets', 5: 'Pittsburgh Penguins',
                            28: 'San Jose Sharks', 25: 'Dallas Stars'}
    predictor.abbreviations_by_id = {4: 'PHI', 14: 'TBL', 9: 'OTT', 6: 'BOS', 52: 'WPG', 5: 'PIT', 28: 'SJS', 25: 'DAL'}

    def fixture(index, away, home, away_score, home_score, state=7, game_type=2):
        return {'id': index, 'season': 20262027, 'gameDate': '2026-10-05',
                'gameStateId': state, 'gameType': game_type,
                'visitingTeamId': away, 'homeTeamId': home,
                'visitingScore': away_score, 'homeScore': home_score}

    records = [fixture(1, 4, 14, 1, 4), fixture(2, 9, 6, 4, 1),
               fixture(3, 52, 5, 3, 2), fixture(4, 28, 25, 0, 5)]
    with patch.object(app, 'datetime', FixedClock), patch.object(app, 'fetch_season_games', return_value=records) as registry, \
         patch.object(app, 'fetch_scores', return_value=[]) as today_scores, \
         patch.object(auth, 'record_prediction') as record, patch.object(auth, 'finalize_prediction') as finalize:
        archive = predictor.game_archive('20262027')
        assert archive['total_games'] == 4 and archive['completed_games'] == 4
        assert archive['total_goals'] == 20 and archive['season_label'] == '2026–27 season'
        by_id = {game['game_id']: game for game in archive['games']}
        assert by_id[1]['winner_name'] == 'Tampa Bay Lightning'
        assert by_id[2]['winner_name'] == 'Ottawa Senators'
        assert by_id[3]['winner_name'] == 'Winnipeg Jets'
        assert by_id[4]['winner_name'] == 'Dallas Stars'
        assert by_id[1]['away']['result'] == 'LOSS' and by_id[1]['home']['result'] == 'WIN'
        predictor.game_archive('20262027')
        assert registry.call_count == 1 and today_scores.call_count == 1
        assert not record.called and not finalize.called
        for invalid in ('20242025', '20272028', '2026', 'bad-season'):
            try:
                predictor.game_archive(invalid)
            except ValueError:
                continue
            raise AssertionError('Accepted an out-of-scope season')
        predictor._archive_cache.clear()
        registry.return_value = [fixture(5, 4, 14, 2, 1, game_type=1),
                                 fixture(6, 9, 6, 2, 1, game_type=3),
                                 fixture(7, 52, 5, None, None, state=1)]
        games = predictor.game_archive('20262027')['games']
        assert len(games) == 2 and {game['game_type'] for game in games} == {'Preseason', 'Playoffs'}
        predictor._archive_cache.clear()
        today_scores.return_value = [{'id': 99, 'season': 20262027, 'gameDate': '2026-10-06',
            'gameState': 'LIVE', 'gameType': 2,
            'awayTeam': {'id': 4, 'abbrev': 'PHI', 'score': 2},
            'homeTeam': {'id': 14, 'abbrev': 'TBL', 'score': 3}}]
        live = predictor.game_archive('20262027')['games'][0]
        assert live['state'] == 'LIVE' and live['winner_name'] is None
        assert live['away']['result'] is None and live['home']['result'] is None
        predictor._archive_cache.clear()
        today_scores.return_value = []
        registry.return_value = [fixture(8, 4, 14, 2, None)]
        try:
            predictor.game_archive('20262027')
        except RuntimeError:
            pass
        else:
            raise AssertionError('Invented a missing final score')
    class NextSeasonClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 9, 21, 12, tzinfo=timezone.utc)
    with patch.object(app, 'datetime', NextSeasonClock), patch.object(predictor, '_archive_today', return_value=[
        {'season': 20272028, 'gameState': 'FUT'}]):
        assert [row['season'] for row in predictor.archive_seasons()] == [20252026, 20262027]
    with patch.object(app, 'datetime', NextSeasonClock), patch.object(predictor, '_archive_today', return_value=[
        {'season': 20272028, 'gameState': 'LIVE'}]):
        assert predictor.archive_seasons()[-1]['label'] == '2027–28 season'
    with patch.object(update_data, 'fetch_json', return_value={'data': records, 'total': 4}):
        assert len(update_data.fetch_season_games(20262027)) == 4
    with patch.object(update_data, 'fetch_json', return_value={'data': records, 'total': 5}):
        try:
            update_data.fetch_season_games(20262027)
        except RuntimeError:
            pass
        else:
            raise AssertionError('Accepted an incomplete full-season registry')
    score_game = {'id': 55, 'gameType': 1, 'gameState': 'FINAL', 'startTimeUTC': '2026-10-05T20:00:00Z',
                  'awayTeam': {'abbrev': 'PHI'}, 'homeTeam': {'abbrev': 'TBL'}}
    with patch.object(update_data, 'fetch_json', return_value={'games': [score_game]}):
        assert update_data.fetch_scores('2026-10-05') == []
        assert len(update_data.fetch_scores('2026-10-05', regular_season_only=False)) == 1


def check_pending_final_scores():
    class PerformanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 9, 1, 30, tzinfo=timezone.utc)

    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'test.sqlite3'):
        for game_id in (1, 2, 3):
            auth.record_prediction(game_id, {'game_date': '2026-10-08', 'away': 'AAA', 'home': 'BBB',
                'away_name': 'Away Team', 'home_name': 'Home Team', 'winner': 'BBB',
                'winner_name': 'Home Team', 'home_probability': .6}, 'FUT')
        predictor = SimpleNamespace(game_count=0, refreshed_at=None, scoreboard=lambda _day: games)
        server = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
        games = [{'id': i, 'gameState': 'FINAL', 'awayTeam': {'abbrev': 'AAA', 'score': away},
            'homeTeam': {'abbrev': 'BBB', 'score': home}} for i, away, home in
            ((1, None, 3), (2, 2, 2), (3, 1, 3))]
        try:
            with patch.object(app, 'datetime', PerformanceClock), patch.object(app, 'fetch_scores', return_value=games):
                scores = server.prediction_scores()
            assert scores['total']['scored'] == 1 and scores['total']['pending'] == 2
            assert scores['total']['accuracy'] == 1
            assert auth.prediction_snapshot(1)['actual_winner'] is None
            assert auth.prediction_snapshot(2)['actual_winner'] is None
            assert app.final_game_winner(games[0]) is None and app.final_game_winner(games[1]) is None
            predictor = object.__new__(app.Predictor)
            predictor._cache_lock, predictor._live_cache = threading.Lock(), {}
            predictor._feed_lock, predictor._feed_retry = app.defaultdict(threading.RLock), {}
            predictor.scoreboard = Mock(return_value=[games[0]])
            try:
                predictor.live_predictions(date(2026, 10, 8))
                raise AssertionError('Missing final score became a result in the estimate endpoint')
            except RuntimeError as error:
                assert 'final scores' in str(error)
            assert auth.prediction_snapshot(1)['actual_winner'] is None
            games[0]['awayTeam']['score'] = 1
            with patch.object(app, 'datetime', PerformanceClock), patch.object(app.time, 'monotonic', return_value=server._score_cache[0] + 16):
                updated = server.prediction_scores()
            assert updated['total']['scored'] == 2 and updated['total']['pending'] == 1
        finally:
            server.server_close()


def check_video_ranges():
    for filename in ('ice-motion.mp4', 'ice-goal.mp4', 'iceedge-cinematic.mp4'):
        check_video_file(filename)


def check_video_file(filename):
    handler = object.__new__(WSGIHandler)
    handler._send_bytes = Mock()
    video = (app.WEB_DIR / filename).read_bytes()
    for requested, expected_status, expected_body in [
        (None, 200, video), ('bytes=0-1', 206, video[:2]),
        ('bytes=-8', 206, video[-8:]), ('bytes=8-', 206, video[8:]),
        (f'bytes={len(video)}-', 416, b''), ('bytes=-0', 416, b''),
        ('bytes=9-2', 416, b''), ('bytes=0-1,8-9', 416, b''),
        ('bytes=bad', 416, b''),
    ]:
        handler.headers = {} if requested is None else {'Range': requested}
        handler._video(filename)
        status, body, content_type, headers = handler._send_bytes.call_args.args
        assert status == expected_status and body == expected_body
        assert content_type == 'video/mp4' and ('Accept-Ranges', 'bytes') in headers
        if expected_status == 206:
            assert any(name == 'Content-Range' for name, _value in headers)


def check_dashboard_markup():
    import re

    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = []

        def handle_starttag(self, _tag, attributes):
            self.ids.extend(value for name, value in attributes if name == 'id')

    all_ids = set()
    page_controls = {'/live': 'live-games', '/predictions': 'prediction-games',
                     '/my-team': 'prediction-form',
                     '/schedule': 'schedule-form', '/performance': 'prediction-ledger-body',
                     '/archive': 'archive-seasons', '/teams': 'history-form', '/account': 'account-email',
                     '/guide': 'guide-iceedge'}
    for route, expected in page_controls.items():
        page = Page()
        page.feed(app.render_page(route))
        assert len(page.ids) == len(set(page.ids)), f'Duplicate IDs on {route}'
        assert expected in page.ids
        assert not (set(page_controls.values()) - {expected}) & set(page.ids), f'Mixed modules on {route}'
        all_ids.update(page.ids)
    script = (app.WEB_DIR / 'app.js').read_text()
    requested = re.findall(r"\$\(['\"]#([\w-]+)['\"]\)", script)
    assert set(requested) <= all_ids, f'Missing page controls: {set(requested) - all_ids}'
    for page_name, script_name in [('login.html', 'login.js')]:
        page = Page()
        page.feed((app.WEB_DIR / page_name).read_text())
        assert len(page.ids) == len(set(page.ids)), f'Duplicate IDs in {page_name}'
        script = (app.WEB_DIR / script_name).read_text()
        requested = re.findall(r"\$\(['\"]#([\w-]+)['\"]\)", script)
        assert requested, f'No controls checked in {script_name}'
        assert set(requested) <= set(page.ids), f'Missing controls: {set(requested) - set(page.ids)}'

    html = (app.WEB_DIR / 'index.html').read_text()
    assert '/motion.js' in html and '/arena.js' not in html and '<video' not in html
    assert 'class="module-grid"' not in app.render_page('/live') and 'class="featured-match"' not in html
    assert '/iceedge-mark.svg' in html and 'brand-disc' not in html
    # The dashboard was removed (owner request, 26 Dec 2026); Live scores is home and carries the NHL introduction.
    assert 'id="arena-canvas"' not in html and 'id="dash-picks"' not in html and 'id="nhl-intro-title"' in html
    assert 'prefers-reduced-motion' in (app.WEB_DIR / 'motion.js').read_text()
    from xml.etree import ElementTree
    mark = ElementTree.parse(app.WEB_DIR / 'iceedge-mark.svg').getroot()
    assert mark.attrib['viewBox'] == '0 0 96 104'
    assert not any('href' in key for element in mark.iter() for key in element.attrib)
    assert 'id="archive-seasons"' in html and 'id="archive-games"' in html
    assert 'id="archive-date"' not in html and 'id="archive-form"' not in html
    css = (app.WEB_DIR / 'app.css').read_text()
    assert '--ink: #090c12' in css and '--cyan: #69c1ff' in css
    assert 'width:64px; height:68px' in css  # prominent archive badges


if __name__ == '__main__':
    check_background_cycle_without_browser()
    check_private_daily_evaluation()
    check_daily_gate()
    check_release_and_partial_statistics()
    check_wsgi_accounts_and_social_callbacks()
    check_game_archive()
    check_video_ranges()
    check_pending_final_scores()
    check_dashboard_markup()
    print('daily cycle, model releases, accounts and OAuth route checks: OK')
