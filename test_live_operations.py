"""Offline checks for live learning, pure fixtures and private recovery."""

import hashlib
import gzip
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import joblib
import pandas as pd
from sklearn.dummy import DummyClassifier

import app
import auth
import live_model
import operations
import update_data
import backfill_live


def check_probe_names_our_readiness_issues():
    import io
    body = io.BytesIO(b'{"status":"unavailable","issues":["goals_check_overdue","pregame_inputs_unavailable"]}')
    healthy = Mock(status=200, headers={})
    healthy.__enter__ = Mock(return_value=healthy)
    healthy.__exit__ = Mock(return_value=False)
    healthy.read.return_value = b'{"status":"ok"}'
    with patch.object(operations, 'build_opener') as factory:
        factory.return_value.open.side_effect = [healthy, HTTPError('http://127.0.0.1:8000/ready', 503, 'Service Unavailable', {}, body)]
        try:
            operations.probe()
            raise AssertionError('Unready service was accepted')
        except RuntimeError as error:
            message = str(error)
    assert '/ready returned HTTP 503' in message and 'goals_check_overdue, pregame_inputs_unavailable' in message, message
    assert 'Our service' in message


def check_public_probe_contract():
    headers = {'Content-Security-Policy': "default-src 'self'", 'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store', 'Strict-Transport-Security': 'max-age=31536000'}
    response = Mock(status=200, headers=headers)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = b'{"status":"ok"}'
    with patch.object(operations, 'build_opener') as factory:
        opener = factory.return_value
        opener.open.side_effect = [response] * 5 + [HTTPError('https://iceedge.example/api/account', 401, '', {}, None)]
        assert operations.probe('https://iceedge.example')['scope'] == 'public_https'
        assert len(opener.open.call_args_list) == 6
        opener.open.side_effect = None
        opener.open.return_value = response
        headers.pop('Strict-Transport-Security')
        try:
            operations.probe('https://iceedge.example')
            raise AssertionError('Missing HTTPS header was accepted')
        except RuntimeError:
            pass
        for origin in ('http://example.test', 'https://user:password@example.test', 'https://example.test/path'):
            try:
                operations.probe(origin)
                raise AssertionError('Invalid public origin was accepted')
            except ValueError:
                pass
        try:
            operations.ProbeRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example')
            raise AssertionError('Probe redirect was accepted')
        except RuntimeError:
            pass


def check_live_states():
    payload = {'id': 1, 'season': 20262027, 'gameState': 'OFF', 'gameType': 2,
               'homeTeam': {'score': 2}, 'awayTeam': {'score': 1}, 'plays': []}
    for index in range(13):
        elapsed = index * 300
        period = min(3, elapsed // 1200 + 1)
        second = elapsed - (period - 1) * 1200
        payload['plays'].append({'sortOrder': index, 'periodDescriptor': {'number': period, 'periodType': 'REG'},
            'timeInPeriod': f'{second // 60:02d}:{second % 60:02d}', 'typeDescKey': 'faceoff'})
    states = live_model.modern_snapshots(payload)
    assert len(states) == 12 and states['score_diff'].eq(0).all()
    assert states['seconds_left'].gt(0).all()  # no final totals or completed-game states
    payload['plays'][4].update(typeDescKey='goal', details={'homeScore': 1, 'awayScore': 0})
    states = live_model.modern_snapshots(payload)
    assert states.iloc[3].score_diff == 0 and states.iloc[4].score_diff == 1
    payload['plays'][4]['details'] = {}
    try:
        live_model.modern_snapshots(payload)
        raise AssertionError('Accepted a goal without an event-time score')
    except RuntimeError:
        pass
    for invalid in ((-1, 0, 1, 1200), (1, 0, 0, 600), (1, 0, 1, float('nan'))):
        try:
            live_model.features(*invalid)
            raise AssertionError('Accepted invalid live state')
        except ValueError:
            pass


def check_verified_fallback_and_learning_retry():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        model = DummyClassifier(strategy='prior').fit(pd.DataFrame([[0, 0, 3600, 0], [1, 1, 1200, 0]],
                    columns=live_model.FEATURES), [0, 1])
        artifact = root / 'good.joblib'
        joblib.dump({'model': model, 'features': live_model.FEATURES}, artifact)
        artifact.with_suffix('.joblib.sha256').write_text(hashlib.sha256(artifact.read_bytes()).hexdigest())
        (root / 'active.json').write_text(json.dumps({'model': 'missing.joblib', 'previous_model': 'good.joblib', 'game_ids': [1]}))
        assert live_model.trained_probability(1, 0, 2, 600, root) == .5
        assert live_model.trained_probability(1, 0, 2, 600, root, include_version=True) == (
            .5, hashlib.sha256(artifact.read_bytes()).hexdigest())
        states = pd.DataFrame([{'game_id': 1, 'season': 20252026, 'bucket': 0, 'home_win': 1,
                                **dict(zip(live_model.FEATURES, [0, 0, 3600, 0]))}])
        states.to_csv(root / 'snapshots.csv', index=False)
        addition = states.assign(game_id=2)
        before = (root / 'active.json').read_bytes()
        with patch.object(live_model, 'fetch_json', return_value={}), \
                patch.object(live_model, 'modern_snapshots', return_value=addition), \
                patch.object(live_model, 'train', side_effect=RuntimeError('failed training')):
            try:
                live_model.refresh_completed_games([2], root)
                raise AssertionError('Training failure was swallowed')
            except RuntimeError:
                pass
        assert (root / 'active.json').read_bytes() == before
        assert set(pd.read_csv(root / 'snapshots.csv')['game_id']) == {1, 2}
        assert 2 not in live_model.completed_ids(root)


def check_daily_live_retry():
    service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
        SimpleNamespace(game_count=1, refreshed_at=None), False)
    games = [{'game_id': 1, 'state': 'OFF'}, {'game_id': 2, 'state': 'OFF'}]
    try:
        with patch.object(app.threading, 'Thread', side_effect=lambda **kwargs: SimpleNamespace(start=kwargs['target'])) as thread, \
                patch.object(app, 'live_completed_ids', return_value={1}) as known, \
                patch.object(app, 'refresh_live_model') as refresh, \
                patch.object(app.time, 'monotonic', return_value=0) as clock:
            service.maybe_learn_live(games)
            refresh.assert_called_once_with([2])
            assert not service._live_learning_running
            service.maybe_learn_live(games)
            assert thread.call_count == 1  # retry throttling
            known.return_value = {1, 2}
            clock.return_value = 600
            service.maybe_learn_live(games)
            assert refresh.call_count == 1  # already learned games are not refetched
            with patch.dict('os.environ', {'ICEEDGE_AUTO_LEARN': '0'}):
                clock.return_value = 1200
                service.maybe_learn_live(games)
                assert thread.call_count == 2
            known.return_value = {1}
            refresh.side_effect = RuntimeError('training unavailable')
            with patch.object(app.logging, 'getLogger') as logger:
                service.maybe_learn_live(games)
                assert logger.return_value.exception.called
            assert not service._live_learning_running
            refresh.side_effect = None
            clock.return_value = 1800
            service.maybe_learn_live(games)
            assert refresh.call_count == 3 and not service._live_learning_running
    finally:
        service.server_close()


def check_fixture_is_not_a_prediction():
    predictor = object.__new__(app.Predictor)
    predictor._cache_lock = threading.Lock()
    predictor._feed_lock = app.defaultdict(threading.RLock)
    predictor._feed_retry = {}
    predictor._fixture_cache = {}
    predictor.names = {'DET': 'Detroit Red Wings', 'WPG': 'Winnipeg Jets'}
    predictor.predict = Mock(side_effect=AssertionError('Fixture invoked prediction'))
    fixture = {'id': 55, 'gameType': 1, 'gameState': 'FINAL', 'startTimeUTC': '2026-10-05T20:00:00Z',
               'awayTeam': {'abbrev': 'DET', 'score': 2}, 'homeTeam': {'abbrev': 'WPG', 'score': 3}}
    with patch.object(app, 'fetch_schedule', return_value=[fixture]) as schedule, \
            patch.object(app, 'fetch_scores', return_value=[fixture]) as scores, \
            patch.object(auth, 'record_prediction') as record:
        game = predictor.fixtures('2026-10-05')[0]
        assert game['home_score'] == 3 and game['game_type'] == 'Preseason'
        assert game['season'] == 20262027
        assert not {'winner', 'home_probability', 'predicted_winner'} & game.keys()
        predictor.fixtures('2026-10-05')
        assert schedule.call_count == 1
        assert predictor.fixtures('2026-10-05', live=True)[0]['state'] == 'OFF'
        assert scores.call_args.kwargs['regular_season_only'] is False
        assert not record.called and not predictor.predict.called
        predictor._fixture_cache.clear()
        fixture['gameScheduleState'] = 'PPD'
        uncertain = predictor.fixtures('2026-10-05')[0]
        assert not uncertain['model_eligible'] and not uncertain['time_confirmed']
        fixture['gameScheduleState'] = 'OK'
        predictor._fixture_cache.clear()
        del fixture['homeTeam']['score']
        try:
            predictor.fixtures('2026-10-05')
            raise AssertionError('Invented a missing final score')
        except RuntimeError:
            pass
    fixture['homeTeam']['score'] = 3
    upcoming = {**fixture, 'id': 56, 'gameType': 2, 'gameState': 'FUT'}
    schedule_payload = {'gameWeek': [{'date': '2026-10-05', 'games': [fixture, upcoming]}]}
    with patch.object(update_data, 'fetch_json', return_value=schedule_payload):
        assert update_data.fetch_schedule('2026-10-05') == [upcoming]
        assert update_data.fetch_schedule('2026-10-05', regular_season_only=False) == [fixture, upcoming]
        upcoming['gameState'] = 'PRE'
        assert update_data.fetch_schedule('2026-10-05') == [upcoming]
        try:
            update_data.fetch_schedule('2026-10-06')
            raise AssertionError('Missing feed date was mistaken for an empty schedule')
        except RuntimeError as error:
            assert 'requested date' in str(error)


def check_interrupted_nhl_downloads():
    for error in (RemoteDisconnected('provider closed connection'), ConnectionResetError('reset'),
                  IncompleteRead(b'partial', 100)):
        with patch.object(update_data, 'build_opener') as factory:
            factory.return_value.open.side_effect = error
            try:
                update_data.fetch_json('https://api-web.nhle.com/v1/score/2026-10-22')
                raise AssertionError('Interrupted download bypassed the feed retry contract')
            except RuntimeError as wrapped:
                assert wrapped.__cause__ is error


def check_schedule_prediction_retry():
    predictor = object.__new__(app.Predictor)
    predictor.home_prior = .52
    predictor._cache_lock, predictor._schedule_cache = threading.Lock(), {}
    today = app.current_game_day()
    predictor.data_cutoff = today
    start = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    games = [{'id': number, 'gameState': state, 'startTimeUTC': start,
              'homeTeam': {'abbrev': 'DET'}, 'awayTeam': {'abbrev': 'WPG'}}
             for number, state in ((1, 'FUT'), (2, 'PRE'))]
    pick = {'game_date': today.isoformat(), 'away': 'WPG', 'home': 'DET',
            'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
            'winner_name': 'Detroit', 'home_probability': .6}
    predictor.predict = Mock(side_effect=[ValueError('temporary missing history'), pick.copy()])
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'), \
            patch.object(app, 'fetch_schedule', return_value=games), patch.object(app.logging, 'getLogger'):
        assert [row['game_id'] for row in predictor.scheduled_predictions(today)] == [2]
        assert auth.prediction_snapshot(2)['captured_state'] == 'FUT'
        assert not predictor._schedule_cache  # retry the missing pick on the next worker tick
        predictor.predict.side_effect = lambda *_: pick.copy()
        assert len(predictor.scheduled_predictions(today)) == 2
        assert auth.prediction_snapshot(1)['captured_state'] == 'FUT'
        assert predictor._schedule_cache
        predictor._schedule_cache.clear()
        def crossed_start(*_):
            games[0]['startTimeUTC'] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            return {**pick, 'home_probability': .9}
        predictor.predict.side_effect = crossed_start
        predictor.scheduled_predictions(today, refresh_snapshots=True)
        assert auth.prediction_snapshot(1)['home_probability'] == .6
        predictor._schedule_cache.clear()
        for game in games:
            game['startTimeUTC'] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        predictor.predict.reset_mock()
        assert predictor.scheduled_predictions(today) == []
        assert not predictor.predict.called  # stale FUT/PRE never creates a post-start pregame pick


def check_live_prediction_coverage():
    predictor = object.__new__(app.Predictor)
    predictor._cache_lock, predictor._live_cache = threading.Lock(), {}
    predictor._feed_lock, predictor._feed_retry = app.defaultdict(threading.RLock), {}
    predictor.names = {'DET': 'Detroit', 'WPG': 'Winnipeg'}
    today = app.current_game_day()
    start = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    games = [{'id': number, 'gameState': 'PRE', 'gameDate': str(today), 'startTimeUTC': start,
              'homeTeam': {'abbrev': 'DET'}, 'awayTeam': {'abbrev': 'WPG'}} for number in (1, 2)]
    predictor.scoreboard = Mock(return_value=games)
    pick = {'game_date': str(today), 'away': 'WPG', 'home': 'DET',
            'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
            'winner_name': 'Detroit', 'home_probability': .6}
    predictor.predict = Mock(side_effect=[ValueError('missing team history'), pick])
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'), \
            patch.object(app.logging, 'getLogger'):
        result = predictor.live_predictions(today)
        assert len(result) == 2 and not result[0]['forecasts_ready']
        assert result[0]['prediction_error'] == 'missing team history'
        assert result[1]['pregame_recorded'] and result[1]['state'] == 'FUT'
        assert result[1]['estimate_kind'] == 'pregame'  # PRE is never a live estimate
        predictor._live_cache.clear()
        predictor.predict.reset_mock()
        result = predictor.live_predictions(today, forecasts_ready=False)
        assert not predictor.predict.called
        assert result[1]['pregame_recorded']  # pending learning cannot hide an already frozen pick


def check_missed_pregame_is_never_reconstructed():
    predictor = object.__new__(app.Predictor)
    predictor._cache_lock, predictor._live_cache = threading.Lock(), {}
    predictor._feed_lock, predictor._feed_retry = app.defaultdict(threading.RLock), {}
    predictor.names = {'DET': 'Detroit', 'WPG': 'Winnipeg'}
    today = app.current_game_day()
    past = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    games = [{'id': number, 'gameState': state, 'gameDate': str(today),
              'startTimeUTC': future if number == 4 else past,
              'homeTeam': {'abbrev': 'DET', 'score': 3},
              'awayTeam': {'abbrev': 'WPG', 'score': 1}}
             for number, state in ((1, 'OFF'), (2, 'LIVE'), (3, 'FUT'), (4, 'PRE'))]
    predictor.scoreboard = Mock(return_value=games)
    pick = {'game_date': str(today), 'away': 'WPG', 'home': 'DET',
            'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
            'winner_name': 'Detroit', 'home_probability': .6}
    predictor.predict = Mock(return_value=pick)
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'):
        legacy = auth.record_prediction(1, pick, 'OFF')
        rows = predictor.live_predictions(today)
        predictor.predict.assert_called_once()
        assert len(rows) == 4 and rows[3]['pregame_recorded']
        for row in rows[:3]:
            assert not row['pregame_recorded'] and not row['prediction_retryable']
            assert row['pregame_result'] == 'not_scored'
            assert 'home_probability' not in row and 'pregame_winner' not in row
        assert auth.prediction_snapshot(2) is None and auth.prediction_snapshot(3) is None
        settled = auth.prediction_snapshot(1)
        assert settled['actual_winner'] == 'DET' and settled['correct'] is None
        assert settled['captured_at'] == legacy['captured_at']


def check_coverage_uses_independent_schedule():
    predictor = object.__new__(app.Predictor)
    predictor._fixture_cache = {}
    today = app.current_game_day()
    future = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    predictor.fixtures = Mock(return_value=[{'game_id': number, 'game_type': kind,
        'state': 'FUT', 'start_time_utc': future} for number, kind in
        ((1, 'Regular season'), (2, 'Regular season'), (3, 'Preseason'))])
    pick = {'game_date': str(today), 'away': 'WPG', 'home': 'DET',
            'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
            'winner_name': 'Detroit', 'home_probability': .6, 'start_time_utc': future}
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'):
        auth.record_prediction(1, pick, 'FUT')
        coverage = predictor.prediction_coverage(today, [{'game_id': 1, 'pregame_recorded': True}])
        assert coverage['scheduled'] == 2 and coverage['predicted'] == 1
        assert coverage['missing_game_ids'] == coverage['retrying_game_ids'] == [2]
        assert coverage['missing_score_feed_game_ids'] == [2]
        auth.record_prediction(2, pick, 'FUT')
        coverage = predictor.prediction_coverage(today, [{'game_id': 1}])
        assert coverage['predicted'] == 2 and coverage['missing_score_feed_game_ids'] == [2]
        assert not coverage['missing_game_ids']  # ledger truth, independent of rendered row flags


def check_operational_readiness():
    from io import BytesIO
    from production import WSGIHandler
    today = app.current_game_day()
    predictor = SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=today)
    service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
    try:
        assert 'capture_worker_stopped' in service.operational_status()['issues']
        service._worker_threads = {name: SimpleNamespace(is_alive=lambda: True)
            for name in ('capture', 'results', 'inputs', 'sports', 'goals', 'goals-other', 'goals-training')}
        service._capture_checked = service._results_checked = service._inputs_checked = time.monotonic()
        service.goals._cycle_checked = time.monotonic()
        service.goals._training_checked = time.monotonic()
        service._capture_status = {str(day): {'missing_game_ids': []} for day in (today, today + timedelta(days=1))}
        assert service.operational_status()['status'] == 'ok'
        service._inputs_error = True
        assert 'pregame_inputs_unavailable' in service.operational_status()['issues']
        service._inputs_error = False
        service._inputs_checked -= 301
        assert 'inputs_check_overdue' in service.operational_status()['issues']
        service._inputs_checked += 301
        service.server_port = 8000
        with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'test.sqlite3'), \
                patch.object(app, 'trained_probability', return_value=.5):
            env = {'REQUEST_METHOD': 'GET', 'PATH_INFO': '/ready', 'HTTP_HOST': '127.0.0.1:8000',
                   'REMOTE_ADDR': '127.0.0.1', 'wsgi.input': BytesIO(b'')}
            assert WSGIHandler(env, service).status.startswith('200')
            with patch.object(service.goals, 'root', Path(directory)):
                exact = service.goals.exact_engine()
            exact.checked = time.monotonic()
            exact.status = {'state': 'collecting'}
            response = WSGIHandler(env, service)
            capability = json.loads(response.body)['exact_forecasts']
            assert response.status.startswith('200') and not capability['qualified_model_active']
            assert capability['model_state'] == 'unqualified_forecasts_withheld'
            exact.root.mkdir(parents=True)
            (exact.root / 'active.json').write_text('{}')
            response = WSGIHandler(env, service)
            assert response.status.startswith('503') and 'exact_model_invalid' in json.loads(response.body)['issues']
            assert not json.loads(response.body)['exact_forecasts']['qualified_model_active']
            assert WSGIHandler({**env, 'PATH_INFO': '/health'}, service).status.startswith('200')
            (exact.root / 'active.json').unlink()
            assert WSGIHandler(env, service).status.startswith('200')
            service._worker_threads['goals'] = SimpleNamespace(is_alive=lambda: False)
            response = WSGIHandler(env, service)
            assert response.status.startswith('503') and 'goals_worker_stopped' in json.loads(response.body)['issues']
            service._worker_threads['goals'] = SimpleNamespace(is_alive=lambda: True)
            service.goals._cycle_checked -= 301
            response = WSGIHandler(env, service)
            assert response.status.startswith('503') and 'goals_check_overdue' in json.loads(response.body)['issues']
            service.goals._cycle_checked += 301
            service.goals._cycle_error = 'failed goal update'
            response = WSGIHandler(env, service)
            assert response.status.startswith('503') and 'goals_cycle_failed' in json.loads(response.body)['issues']
            assert json.loads(response.body)['nhl_goal_error'] == 'failed goal update'
            service.goals._cycle_error = None
            for name in ('sports', 'goals-other', 'goals-training'):
                service._worker_threads[name] = SimpleNamespace(is_alive=lambda: False)
                assert name + '_worker_stopped' in service.operational_status()['issues']
                service._worker_threads[name] = SimpleNamespace(is_alive=lambda: True)
            service.goals._training_checked -= 301
            assert 'goals_training_check_overdue' in service.operational_status()['issues']
            service.goals._training_checked += 301
            service.goals._training_error = 'fit failed'
            assert 'goals_training_failed' in service.operational_status()['issues']
            assert service.operational_status()['nhl_training_error'] == 'fit failed'
            service.goals._training_error = None
            service._capture_checked -= 301
            response = WSGIHandler(env, service)
            assert response.status.startswith('503') and 'capture_check_overdue' in json.loads(response.body)['issues']
            assert WSGIHandler({**env, 'PATH_INFO': '/health'}, service).status.startswith('200')
            service._capture_checked += 301
        service._capture_status[str(today)]['missing_game_ids'] = [42]
        assert f'missing_pregame_picks:{today}' in service.operational_status()['issues']
        service._capture_checked -= 301
        assert 'capture_check_overdue' in service.operational_status()['issues']
        service._capture_status[str(today)] = {'error': 'feed offline'}
        assert f'schedule_unavailable:{today}' in service.operational_status()['issues']
    finally:
        service.server_close()


def check_resumable_live_backfill():
    game = {'id': 2020020001, 'season': 20202021, 'gameDate': '2021-01-13', 'gameType': 2,
            'gameStateId': 7, 'homeScore': 2, 'visitingScore': 1}
    frame = pd.DataFrame([{'game_id': game['id'], 'season': game['season'], 'bucket': bucket,
        'home_win': 1, 'score_diff': 0, 'total_goals': 0, 'seconds_left': 3600 - bucket * 300,
        'overtime': 0} for bucket in range(6)])
    with TemporaryDirectory() as directory, patch.object(backfill_live, 'fetch_season_games', return_value=[game]), \
            patch.object(backfill_live.live_model, 'PROJECT', Path(directory)), \
            patch.object(backfill_live, 'fetch_json', return_value={}) as download, \
            patch.object(backfill_live.live_model, 'modern_snapshots', return_value=frame), \
            patch.object(backfill_live.time, 'sleep'):
        root = Path(directory)
        assert backfill_live.collect([20202021], root)['complete']
        assert backfill_live.collect([20202021], root)['complete']
        assert download.call_count == 1  # completed game is verified and reused on restart
        assert not (root / 'active.json').exists()
        path = root / 'backfill' / str(game['season']) / f'{game["id"]}.csv'
        for contents in ('', frame.assign(home_win=0).to_csv(index=False)):
            path.write_text(contents)
            assert backfill_live.collect([20202021], root)['complete']
            pd.testing.assert_frame_equal(pd.read_csv(path)[frame.columns], frame)
        assert download.call_count == 3
        assert backfill_live.collect([20202021], root)['complete']
        assert download.call_count == 3
        original = frame.assign(home_win=0).to_csv(index=False)
        path.write_text(original)
        download.side_effect = RuntimeError('feed offline')
        progress = backfill_live.collect([20202021], root)
        assert not progress['complete']
        assert progress['seasons'][str(game['season'])]['failed_game_ids'] == [game['id']]
        assert path.read_text() == original
        cached = root / 'data/evaluations/live_cache' / str(game['season']) / path.name
        cached.parent.mkdir(parents=True)
        frame.to_csv(cached, index=False)
        calls = download.call_count
        assert backfill_live.collect([20202021], root)['complete']
        assert download.call_count == calls
        pd.testing.assert_frame_equal(pd.read_csv(path)[frame.columns], frame)
    try:
        backfill_live.validate_states(frame.assign(home_win=0), game)
        raise AssertionError('Backfill accepted labels disagreeing with official results')
    except ValueError:
        pass


def check_local_supervision_config():
    from deploy.local_service import documents
    project = Path('/tmp/test-nhl-project')
    configs = documents(project, project / '.venv/bin/python')
    assert configs['com.iceedge.nhl']['KeepAlive']
    assert configs['com.iceedge.nhl']['ProgramArguments'][-1] == str(project / 'app.py')
    assert configs['com.iceedge.nhl.probe']['StartInterval'] == 60
    assert configs['com.iceedge.nhl.probe']['ProgramArguments'][-1] == 'probe'
    assert configs['com.iceedge.nhl.backup']['StartCalendarInterval'] == {'Hour': 4, 'Minute': 30}
    assert configs['com.iceedge.nhl.backup']['ProgramArguments'][-1] == 'scheduled-backup'
    assert configs['com.iceedge.nhl.backup']['RunAtLoad'] is False
    assert 'com.iceedge.nhl.awake' not in configs  # the Mac may sleep by default
    with patch.dict(os.environ, {'ICEEDGE_KEEP_AWAKE': '1'}):
        awake = documents(project, project / '.venv/bin/python')['com.iceedge.nhl.awake']
    assert awake['KeepAlive'] and awake['RunAtLoad']
    assert awake['ProgramArguments'] == ['/usr/bin/caffeinate', '-is']


def check_database_wait_cannot_create_a_late_pregame_pick():
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'):
        pick = {'game_date': str(app.current_game_day()), 'away': 'WPG', 'home': 'DET',
                'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
                'winner_name': 'Detroit', 'home_probability': .6}
        auth.record_prediction(1, pick, 'FUT')
        pick['start_time_utc'] = (datetime.now(timezone.utc) + timedelta(seconds=.1)).isoformat()
        results, errors = [], []
        def capture():
            try:
                results.append(auth.record_prediction(2, pick, 'FUT'))
            except Exception as error:
                errors.append(error)
        with sqlite3.connect(auth.DB_PATH) as writer:
            writer.execute('BEGIN IMMEDIATE')
            worker = threading.Thread(target=capture)
            worker.start()
            time.sleep(.2)
            writer.rollback()
        worker.join(timeout=3)
        assert not worker.is_alive() and not errors and results
        assert results[0]['captured_state'] == 'AFTER_START'
        before = auth.prediction_snapshot(1)
        auth.refresh_pending_prediction(1, {**pick, 'home_probability': .9})
        assert auth.prediction_snapshot(1) == before
        for invalid in ('not-a-time', '2026-10-22T23:00:00'):
            try:
                auth.record_prediction(3, {**pick, 'start_time_utc': invalid}, 'FUT')
                raise AssertionError('Accepted an invalid fixture start time')
            except auth.AuthError:
                pass
        assert auth.prediction_snapshot(3) is None


def check_backup_recovery():
    with TemporaryDirectory() as directory:
        project = Path(directory)
        (project / 'data' / 'processed').mkdir(parents=True)
        database = project / 'data' / 'iceedge.sqlite3'
        connection = sqlite3.connect(database)
        connection.execute('CREATE TABLE sample (value TEXT)')
        connection.execute('INSERT INTO sample VALUES (?)', ('saved result',))
        connection.commit()
        connection.close()
        (project / 'nhl_model_final.joblib').write_bytes(b'private-test-artifact')
        (project / 'nhl_model_final.joblib.sha256').write_text(hashlib.sha256(b'private-test-artifact').hexdigest())
        (project / 'data' / 'processed' / 'game.csv').write_text('game_id\n1\n')
        for filename in ('game_teams_stats.csv', 'game_goalie_stats.csv', 'team_info.csv'):
            (project / 'data' / 'processed' / filename).write_text('test\n1\n')
        (project / '.env').write_text('PRIVATE_SECRET=must-not-back-up')
        sport = project / 'data' / 'sports' / 'basketball' / 'nba'
        release = sport / 'releases' / ('a' * 32)
        release.mkdir(parents=True)
        (release / 'model.joblib').write_bytes(b'sport-test-model')
        metadata = {'sport': 'basketball', 'artifact_sha256': hashlib.sha256(b'sport-test-model').hexdigest()}
        metadata['version'] = hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()
        (release / 'model.json').write_text(json.dumps(metadata))
        (sport / 'active.json').write_text(json.dumps({'release': 'a' * 32}))
        (sport / 'history.json').write_text('[]')
        with sqlite3.connect(project / 'data' / 'sports' / 'predictions.sqlite3') as ledger:
            ledger.execute('CREATE TABLE picks (prediction TEXT)')
            ledger.execute('INSERT INTO picks VALUES (?)', ('frozen sport pick',))
        score = project / 'data/goals/nhl/nhl'
        score_release = score / 'releases' / ('b' * 32)
        score_release.mkdir(parents=True)
        score_metadata = {'live_snapshot_sha256': hashlib.sha256(b'test live snapshots').hexdigest()}
        (score_release / 'live-snapshots.csv.gz').write_bytes(gzip.compress(b'test live snapshots'))
        for name, field in (('model.joblib', 'artifact_sha256'), ('history.json.gz', 'history_sha256')):
            (score_release / name).write_bytes(b'score-test')
            score_metadata[field] = hashlib.sha256(b'score-test').hexdigest()
        (score_release / 'report.json').write_text(json.dumps(score_metadata))
        (score_release / 'test-predictions.json.gz').write_bytes(b'checked-test-rows')
        (score / 'active.json').write_text(json.dumps({'release': 'b' * 32,
            'report_sha256': operations.digest(score_release / 'report.json')}))
        archived = score / 'releases' / ('c' * 32)
        revised = score / 'releases' / ('d' * 32)
        horizon_release = score / 'releases' / ('e' * 32)
        for folder in (archived, revised, horizon_release):
            shutil.copytree(score_release, folder)
        trial = project / 'data/goals/probability-trial.json'
        trial.write_text('{"fixed":"protocol"}')
        trial.with_suffix('.json.sha256').write_text(hashlib.sha256(trial.read_bytes()).hexdigest())
        five_hour = trial.with_name('five-hour-trial.json')
        five_hour.write_bytes(trial.read_bytes())
        five_hour.with_suffix('.json.sha256').write_text(hashlib.sha256(five_hour.read_bytes()).hexdigest())
        fixed=trial.with_name('fixed-pair.json');fixed.write_text('{"permanent":true}')
        fixed.with_suffix('.json.sha256').write_text(hashlib.sha256(fixed.read_bytes()).hexdigest())
        fixed_model=project/'data/goals/fixed-pair/model.joblib'
        fixed_model.parent.mkdir();fixed_model.write_bytes(b'fixed-model-weights')
        starter = project/'data/goals/starters'
        (starter/'seasons').mkdir(parents=True)
        (starter/'observed-sources').mkdir()
        (starter/'model.joblib').write_bytes(b'frozen-starter-model')
        (starter/'model.json').write_text('{"fixed":"starter"}')
        (starter/'model.json.sha256').write_text(hashlib.sha256((starter/'model.json').read_bytes()).hexdigest())
        (starter/'training-stats.json').write_text('{"rows":[]}')
        (starter/'seasons/20262027.json').write_text('{"payload":{}}')
        (starter/'observed-sources/source.json').write_text('{"payload":{}}')
        with sqlite3.connect(project / 'data/goals/predictions.sqlite3') as ledger:
            for table in ('score_picks', 'score_live', 'score_pick_revisions', 'score_horizons'):
                ledger.execute(f'CREATE TABLE {table} (sport TEXT, competition TEXT, payload TEXT)')
            ledger.execute('INSERT INTO score_picks VALUES (?,?,?)', ('nhl', 'nhl', json.dumps({'model_version': 'c' * 32})))
            ledger.execute('INSERT INTO score_live VALUES (?,?,?)', ('nhl', 'nhl', json.dumps({
                'model_version': 'b' * 32, 'pregame_model_version': 'c' * 32, 'live_model_version': 'b' * 32})))
            ledger.execute('INSERT INTO score_pick_revisions VALUES (?,?,?)', ('nhl', 'nhl', json.dumps({'model_version': 'd' * 32})))
            ledger.execute('INSERT INTO score_horizons VALUES (?,?,?)', ('nhl', 'nhl', json.dumps({'model_version': 'e' * 32})))
        saved = operations.backup(project)
        assert operations.recovery_check(saved)['recovery_verified']
        record = operations.verify_backup(saved)
        assert operations.backup_status(project)['status'] == 'ok'
        created = datetime.fromisoformat(record['created_at'])
        assert operations.backup_status(project, created + timedelta(hours=49))['status'] == 'overdue'
        before = {path.name for path in (project / 'data/backups').iterdir()}
        try:
            operations.backup(project, storage_budget=1)
            raise AssertionError('Backup storage budget was ignored')
        except RuntimeError:
            pass
        assert {path.name for path in (project / 'data/backups').iterdir()} == before
        assert operations.recovery_check(saved)['recovery_verified']
        assert '.env' not in record['files']
        assert 'data/sports/basketball/nba/history.json' in record['files']
        assert 'data/sports/predictions.sqlite3' in record['databases']
        assert 'data/goals/predictions.sqlite3' in record['databases']
        assert str((score_release / 'history.json.gz').relative_to(project)) in record['files']
        assert 'data/goals/probability-trial.json' in record['files']
        assert 'data/goals/probability-trial.json.sha256' in record['files']
        assert 'data/goals/five-hour-trial.json' in record['files']
        assert 'data/goals/five-hour-trial.json.sha256' in record['files']
        assert 'data/goals/fixed-pair.json' in record['files']
        assert 'data/goals/fixed-pair.json.sha256' in record['files']
        assert 'data/goals/fixed-pair/model.joblib' in record['files']
        for name in ('model.joblib', 'model.json', 'model.json.sha256', 'training-stats.json',
                     'seasons/20262027.json', 'observed-sources/source.json'):
            assert 'data/goals/starters/'+name in record['files']
        for folder in (archived, revised, horizon_release):
            assert str((folder / 'model.joblib').relative_to(project)) in record['files']
            assert str((folder / 'live-snapshots.csv.gz').relative_to(project)) in record['files']
        with sqlite3.connect(saved / 'data' / 'sports' / 'predictions.sqlite3') as ledger:
            assert ledger.execute('SELECT prediction FROM picks').fetchone()[0] == 'frozen sport pick'
        with TemporaryDirectory() as restored:
            destination = Path(restored) / 'recovered'
            operations.recover_to_empty(saved, destination)
            assert (destination / release.relative_to(project) / 'model.joblib').read_bytes() == b'sport-test-model'
            assert (destination / archived.relative_to(project) / 'model.joblib').read_bytes() == b'score-test'
        broken = archived / 'model.joblib'; broken.write_bytes(b'corrupt archived artifact')
        try:
            operations.backup(project)
            raise AssertionError('Accepted a corrupt referenced historical release')
        except RuntimeError:
            pass
        broken.write_bytes(b'score-test')
        with sqlite3.connect(project / 'data/goals/predictions.sqlite3') as ledger:
            ledger.execute('UPDATE score_picks SET payload=?', (json.dumps({'model_version': '../escape'}),))
        try:
            operations.backup(project)
            raise AssertionError('Accepted an unsafe ledger release reference')
        except ValueError:
            pass
        assert saved.stat().st_mode & 0o777 == 0o700
        assert (saved / 'data' / 'iceedge.sqlite3').stat().st_mode & 0o777 == 0o600
        try:
            operations.recover_to_empty(saved, project)
            raise AssertionError('Recovery overwrote existing production directory')
        except ValueError:
            pass
        (saved / 'data' / 'processed' / 'game.csv').write_text('tampered')
        try:
            operations.verify_backup(saved)
            raise AssertionError('Accepted corrupt backup')
        except RuntimeError:
            pass
        for relative in ('../escape', '/etc/passwd'):
            try:
                operations.safe_path(project, relative)
                raise AssertionError('Accepted escaping backup path')
            except ValueError:
                pass


def check_pick_from_older_model_is_remade_without_flag():
    """A restart or failed capture must not leave a pick frozen on an older model's inputs."""
    predictor = object.__new__(app.Predictor)
    predictor.home_prior = .52
    predictor._cache_lock, predictor._schedule_cache = threading.Lock(), {}
    today = app.current_game_day()
    start = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    games = [{'id': 7, 'gameState': 'FUT', 'startTimeUTC': start,
              'homeTeam': {'abbrev': 'DET'}, 'awayTeam': {'abbrev': 'WPG'}}]
    old, new = 'a' * 64, 'b' * 64
    pick = {'game_date': today.isoformat(), 'away': 'WPG', 'home': 'DET',
            'away_name': 'Winnipeg', 'home_name': 'Detroit', 'winner': 'DET',
            'winner_name': 'Detroit', 'home_probability': .6, 'model_sha256': old}
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'picks.sqlite3'), \
            patch.object(app, 'fetch_schedule', return_value=games):
        predictor.predict = Mock(return_value=dict(pick))
        predictor.scheduled_predictions(today)
        assert auth.prediction_snapshot(7)['model_sha256'] == old
        # Same model again: the frozen pick is left alone (no churn).
        predictor._schedule_cache.clear()
        predictor.predict.return_value = {**pick, 'home_probability': .7}
        predictor.scheduled_predictions(today)
        assert auth.prediction_snapshot(7)['home_probability'] == .6
        # Newer release (e.g. after a restart, so no in-memory refresh flag): re-made.
        predictor._schedule_cache.clear()
        predictor.predict.return_value = {**pick, 'winner': 'WPG', 'winner_name': 'Winnipeg',
                                          'home_probability': .4, 'model_sha256': new}
        predictor.scheduled_predictions(today)
        saved = auth.prediction_snapshot(7)
        assert saved['model_sha256'] == new and saved['predicted_winner'] == 'WPG'
        # A settled pick is never rewritten, whatever the model.
        auth.finalize_prediction(7, 'DET')
        predictor._schedule_cache.clear()
        predictor.predict.return_value = {**pick, 'model_sha256': 'c' * 64}
        predictor.scheduled_predictions(today)
        settled = auth.prediction_snapshot(7)
        assert settled['model_sha256'] == new and settled['correct'] == 0


def check_reliability_summary():
    """Weekly band, expected line and baselines are computed from frozen pregame rows only."""
    lo, hi = auth.wilson_interval(224, 379)
    assert round(lo, 3) == 0.541 and round(hi, 3) == 0.639
    assert auth.wilson_interval(0, 0) == (None, None)
    rows = [{'game_date': '2026-10-08', 'home': 'DET', 'away': 'WPG', 'home_probability': .7,
             'actual_winner': 'DET', 'correct': 1},
            {'game_date': '2026-10-09', 'home': 'DET', 'away': 'WPG', 'home_probability': .4,
             'actual_winner': 'DET', 'correct': 0},
            {'game_date': '2026-10-15', 'home': 'BOS', 'away': 'TOR', 'home_probability': .55,
             'actual_winner': 'TOR', 'correct': 0}]
    summary = auth.reliability_summary(rows)
    assert [(w['start'], w['scored']) for w in summary['windows']] == [('2026-10-08', 2), ('2026-10-15', 1)]
    overall = summary['overall']
    assert overall['scored'] == 3 and overall['success_points'] == 1
    assert abs(overall['expected'] - (.7 + .6 + .55) / 3) < 1e-9
    assert abs(overall['home_baseline'] - 2 / 3) < 1e-9
    assert [b['scored'] for b in summary['bins']] == [1, 1, 1]
    assert auth.reliability_summary([])['overall'] is None


if __name__ == '__main__':
    check_public_probe_contract()
    check_probe_names_our_readiness_issues()
    check_live_states()
    check_verified_fallback_and_learning_retry()
    check_daily_live_retry()
    check_fixture_is_not_a_prediction()
    check_interrupted_nhl_downloads()
    check_schedule_prediction_retry()
    check_pick_from_older_model_is_remade_without_flag()
    check_reliability_summary()
    check_live_prediction_coverage()
    check_coverage_uses_independent_schedule()
    check_operational_readiness()
    check_resumable_live_backfill()
    check_local_supervision_config()
    check_missed_pregame_is_never_reconstructed()
    check_database_wait_cannot_create_a_late_pregame_pick()
    check_backup_recovery()
    print('Live training, fixture separation, verified fallback and safe recovery: OK')
