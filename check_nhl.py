"""Live NHL checks against official results, using an isolated copy of the pick ledger."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

import app
import auth
from production import WSGIHandler
from update_data import atomic_json, current_season, fetch_season_games


def check():
    app.configure_environment()
    predictor = app.configured_predictor()
    today = app.current_game_day()
    season = current_season(today)
    registry = fetch_season_games(season)
    finals = {int(game['id']): game for game in registry
              if game['gameType'] == 2 and game['gameStateId'] in (6, 7) and game['gameDate'] <= str(today)}
    assert finals, 'No official completed games available for verification'
    assert set(finals).issubset(predictor.game_ids), 'Completed official games are missing from active training history'
    team_results = predictor.teams.set_index(['game_id', 'team_id'])['won']
    for number, game in finals.items():
        home, away = game['homeScore'], game['visitingScore']
        assert isinstance(home, int) and isinstance(away, int) and home != away
        assert team_results.loc[number, game['homeTeamId']] == int(home > away)
        assert team_results.loc[number, game['visitingTeamId']] == int(away > home)
    print(f'Official completed outcomes and stored training labels: {len(finals)} OK', flush=True)

    original = {row['game_id']: row for row in auth.prediction_history(None)}
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'nhl_game_day': str(today), 'season': season,
              'official_completed_games': len(finals), 'verified_training_outcomes': len(finals),
              'model_data_cutoff': str(predictor.data_cutoff), 'modules': [], 'days': [], 'team_records': 0,
              'transport_retries': 0}
    with TemporaryDirectory() as temporary:
        database = Path(temporary) / 'test.sqlite3'
        with sqlite3.connect(auth.DB_PATH.resolve().as_uri() + '?mode=ro', uri=True) as source, \
                sqlite3.connect(database) as target:
            source.backup(target)
        with patch.object(auth, 'DB_PATH', database):
            user = auth.create_user('nhl-live-check@example.test', 'Isolated-nhl-check-password9')
            cookie = 'ie_session=' + auth.issue_session(user['id'])
            service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
            service.server_port = 8000

            def request(path, payload=None):
                parsed = urlsplit(path)
                body = b'' if payload is None else json.dumps(payload).encode()
                for attempt in range(3):
                    response = WSGIHandler({'REQUEST_METHOD': 'GET' if payload is None else 'POST',
                        'PATH_INFO': parsed.path, 'QUERY_STRING': parsed.query, 'HTTP_HOST': '127.0.0.1:8000',
                        'HTTP_ORIGIN': 'http://127.0.0.1:8000', 'HTTP_COOKIE': cookie,
                        'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)),
                        'REMOTE_ADDR': '127.0.0.1', 'wsgi.input': BytesIO(body)}, service)
                    if (response.status.startswith('400') and payload is None and attempt < 2
                            and json.loads(response.body).get('error', '').startswith('Could not download ')):
                        report['transport_retries'] += 1
                        print(f'Provider transport failure; retrying {path}', flush=True)
                        time.sleep(app.LIVE_CACHE_SECONDS)
                        continue
                    break
                assert response.status.startswith('200'), (path, response.status, response.body[:300])
                return json.loads(response.body) if path.startswith('/api/') else response.body.decode()

            try:
                # All sources and the model are real; background mutation is disabled in this check.
                with patch.object(service, 'maybe_learn'), patch.object(service, 'maybe_learn_live'):
                    for path, (key, *_rest) in app.PAGE_ROUTES.items():
                        assert f'data-page="{key}"' in request(path)
                        report['modules'].append(path)
                    request('/api/status')
                    model = request('/api/model-info')
                    assert model['model']['trained_games'] > 0
                    assert model['model']['report']['test_games'] == model['model']['comparison']['test_games']
                    assert 0 <= model['model']['report']['baseline_accuracy'] <= 1
                    days = sorted({game['gameDate'] for game in finals.values()} | {str(today)})
                    for day in days:
                        fixtures = request('/api/schedule?date=' + day)['games']
                        scheduled = {game['game_id'] for game in fixtures if game['game_type'] == 'Regular season'}
                        live = request('/api/live?date=' + day)['games']
                        assert {game['game_id'] for game in live if game['game_type'] == 'Regular season'} == scheduled
                        if day >= auth.PERFORMANCE_START_DATE:
                            estimates = request('/api/estimates?date=' + day)
                            assert {game['game_id'] for game in estimates['games']} == scheduled
                            assert estimates['coverage']['scheduled'] == len(scheduled)
                        report['days'].append({'date': day, 'official_games': len(scheduled)})
                        print(f'Official game-day boards: {day}, {len(scheduled)} games OK', flush=True)
                    archive = request(f'/api/archive?season={season}')
                    archived = {game['game_id']: game for game in archive['games'] if game['game_type'] == 'Regular season'}
                    assert set(finals).issubset(archived)
                    for number, official in finals.items():
                        assert archived[number]['home']['score'] == official['homeScore']
                        assert archived[number]['away']['score'] == official['visitingScore']
                    for index, team in enumerate(predictor.active_teams):
                        abbreviation = team['abbreviation']
                        history = request('/api/history?team=' + abbreviation)
                        recorded = {row['game_id']: row for row in history['games'] if row['season'] == season}
                        expected = {number: game for number, game in finals.items()
                                    if team['team_id'] in (game['homeTeamId'], game['visitingTeamId'])}
                        assert set(expected).issubset(recorded), abbreviation
                        for number, official in expected.items():
                            is_home = team['team_id'] == official['homeTeamId']
                            assert recorded[number]['team_score'] == official['homeScore' if is_home else 'visitingScore']
                            assert recorded[number]['opponent_score'] == official['visitingScore' if is_home else 'homeScore']
                        opponent = predictor.active_teams[(index + 1) % len(predictor.active_teams)]['abbreviation']
                        prediction = (request('/api/predict', {'home': abbreviation, 'away': opponent, 'game_date': str(today)})
                                      if index == 0 else predictor.predict(abbreviation, opponent, str(today)))
                        assert 0 <= prediction['home_probability'] <= 1
                        assert abs(prediction['home_probability'] + prediction['away_probability'] - 1) < 1e-12
                        report['team_records'] += 1
                        print(f'Team records, official scores and matchup prediction: {abbreviation} OK', flush=True)
                    for day in (today, today + timedelta(days=1)):
                        fixtures = predictor.fixtures(day)
                        upcoming = [game for game in fixtures if game['game_type'] == 'Regular season'
                                    and game['state'] in app.PREGAME_STATES]
                        for game in upcoming:
                            saved = original.get(game['game_id'])
                            assert saved and saved['captured_state'] == 'FUT' and not saved['excluded_from_performance'], game['game_id']
                        report.setdefault('upcoming_coverage', []).append({'date': str(day), 'saved_pregame': len(upcoming)})
            finally:
                service.server_close()
    assert original == {row['game_id']: row for row in auth.prediction_history(None)}, 'Live check changed the active pick ledger'
    report['active_picks_unchanged'] = True
    output = app.PROJECT_DIR / 'data' / 'evaluations' / 'nhl_live_check.json'
    atomic_json(report, output)
    output.chmod(0o600)
    print(json.dumps(report, indent=2), flush=True)
    return report


if __name__ == '__main__':
    check()
