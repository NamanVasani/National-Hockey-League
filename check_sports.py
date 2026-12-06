"""Offline checks of every non-NHL release, with read-only access to frozen picks."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from unittest.mock import patch

import numpy as np

from sports import MODERN_VERSIONS, SPORTS, SportsHub, feature_rows
from update_data import atomic_json


def check():
    hub = SportsHub()

    @contextmanager
    def ledger():
        connection = sqlite3.connect((hub.root / 'predictions.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'scope': 'non-NHL only; offline', 'models': []}
    today = datetime.now(timezone.utc).date().isoformat()
    with patch.object(hub, 'ledger', ledger):
        for sport, config in SPORTS.items():
            if sport == 'nhl':
                continue
            for competition, name in config['competitions']:
                bundle = hub.model(sport, competition)
                assert bundle is not None, (sport, competition, 'Missing model')
                directory = hub.directory(sport, competition) / 'releases' / bundle['_release']
                assert hashlib.sha256((directory / 'model.joblib').read_bytes()).hexdigest() == bundle['artifact_sha256']
                frozen = hub.input_history(sport, competition, bundle)
                version = bundle.get('feature_version', 'legacy_v1')
                rows, labels, dates, _ = feature_rows(frozen, sport, version)
                assert len(rows) == bundle['trained_games'], (sport, competition, 'Training cohort mismatch')
                assert dates[-1] == bundle['trained_through']
                assert np.isfinite(rows).all()
                assert set(labels) <= set(bundle['classes'])
                targets = [game for game in frozen if game.get('_model_target', True) and game.get('model_eligible', True)]
                fixture = targets[-1]
                home, away = fixture['home'], fixture['away']
                with patch.object(hub, 'model', return_value=bundle):
                    prediction = hub.predict(sport, competition, home, away, today)
                    if config['noun'] == 'player':
                        reverse = hub.predict(sport, competition, away, home, today)
                        assert math.isclose(prediction['home_probability'], reverse['away_probability'], abs_tol=1e-10)
                    matchup = {'home': home, 'away': away, 'start_time_utc': today + 'T12:00:00+00:00',
                               'neutral': config['noun'] == 'player', 'surface': 'unknown'}
                    # The served features must reproduce the immutable release's history.
                    prior = [g for g in frozen if g['game_date'] < today
                             and g['start_time_utc'] <= bundle.get('strength_through', bundle['trained_through'])
                             and (version in MODERN_VERSIONS or g.get('_model_target', True))]
                    expected = feature_rows(prior, sport, version)[3](matchup)
                    np.testing.assert_allclose(list(prediction['input_features'].values()), expected, atol=1e-12)
                    probabilities = [prediction[key + '_probability'] for key in ('home', 'away', 'draw')]
                    assert all(math.isfinite(p) and 0 <= p <= 1 for p in probabilities)
                    assert math.isclose(sum(probabilities), 1., abs_tol=1e-10)
                    status = hub.request(sport, competition, 'status', {})
                    archive = hub.request(sport, competition, 'archive', {'season': [str(fixture['season'])]})
                    history = hub.request(sport, competition, 'history', {'team': [home]})
                    performance = hub.request(sport, competition, 'predictions', {})
                    json.dumps([status, archive, history, performance, prediction], allow_nan=False)
                comparison = bundle['comparison']
                test = comparison['selected_test']
                limitations = []
                if comparison['test_games'] < 100:
                    limitations.append('Fewer than 100 historical test matches.')
                for baseline in ('baseline_test', 'elo_test'):
                    if test['log_loss'] > comparison[baseline]['log_loss'] + 1e-9:
                        limitations.append('Historical test probability error exceeds ' + baseline.replace('_test', '') + '.')
                draws = comparison.get('class_test', {}).get('draw', {})
                if draws.get('actual', 0) and not draws.get('predicted', 0):
                    limitations.append('No draw was the highest-probability test prediction despite observed draws.')
                if sport == 'tennis' and not any(g.get('surface', 'unknown') != 'unknown' for g in targets):
                    limitations.append('Verified court-surface metadata is missing.')
                if sport == 'table-tennis':
                    limitations.append('Live/upcoming fixtures and automatic pregame capture are unavailable.')
                report['models'].append({'sport': sport, 'competition': competition, 'name': name,
                    'version': bundle['version'], 'trained_through': bundle['trained_through'],
                    'strength_through': bundle.get('strength_through'), 'trained_games': bundle['trained_games'],
                    'test_games': comparison['test_games'], 'historical_test': test,
                    'prior_test': comparison['baseline_test'], 'elo_test': comparison['elo_test'],
                    'prospective': performance['summary'], 'limitations': limitations,
                    'checksum_snapshot_inference_and_four_actions': 'passed'})
                print(sport, competition, 'OK', flush=True)
    output = Path(__file__).resolve().parent / 'data' / 'evaluations' / 'non_nhl_check.json'
    atomic_json(report, output)
    print(f'{len(report["models"])} models verified; report: {output}', flush=True)
    return report


if __name__ == '__main__':
    check()
