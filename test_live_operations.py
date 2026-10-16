"""Offline checks for live learning, pure fixtures and private recovery."""

import hashlib
import json
from pathlib import Path
import sqlite3
import threading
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


def check_public_probe_contract():
    headers = {'Content-Security-Policy': "default-src 'self'", 'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store', 'Strict-Transport-Security': 'max-age=31536000'}
    response = Mock(status=200, headers=headers)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = b'{"status":"ok"}'
    with patch.object(operations, 'build_opener') as factory:
        opener = factory.return_value
        opener.open.side_effect = [response] * 4 + [HTTPError('https://iceedge.example/api/account', 401, '', {}, None)]
        assert operations.probe('https://iceedge.example')['scope'] == 'public_https'
        assert len(opener.open.call_args_list) == 5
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
    predictor._feed_lock = threading.RLock()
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
        assert not {'winner', 'home_probability', 'predicted_winner'} & game.keys()
        predictor.fixtures('2026-10-05')
        assert schedule.call_count == 1
        assert predictor.fixtures('2026-10-05', live=True)[0]['state'] == 'OFF'
        assert scores.call_args.kwargs['regular_season_only'] is False
        assert not record.called and not predictor.predict.called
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
        saved = operations.backup(project)
        assert operations.recovery_check(saved)['recovery_verified']
        assert '.env' not in operations.verify_backup(saved)['files']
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


if __name__ == '__main__':
    check_public_probe_contract()
    check_live_states()
    check_verified_fallback_and_learning_retry()
    check_daily_live_retry()
    check_fixture_is_not_a_prediction()
    check_backup_recovery()
    print('Live training, fixture separation, verified fallback and safe recovery: OK')
