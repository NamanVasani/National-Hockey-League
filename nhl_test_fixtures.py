"""Shared synthetic-match helper for the tests (moved out of the removed test_sports.py on 2026-12-16)."""
from datetime import datetime, timedelta, timezone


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
