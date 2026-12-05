"""Settling frozen pregame picks against official NHL results."""

import auth

FINAL_STATES = {'OFF', 'FINAL'}


def final_game_winner(game):
    """Never settle a pick from missing, tied or invalid official final scores."""
    if game.get('gameState') not in FINAL_STATES:
        return None
    away, home = game['awayTeam'], game['homeTeam']
    scores = [team.get('score') for team in (away, home)]
    if any(not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 50 for score in scores) or scores[0] == scores[1]:
        return None
    return home['abbrev'] if scores[1] > scores[0] else away['abbrev']


def recorded_predictions(payload):
    """Join frozen picks onto results without recreating historical forecasts."""
    snapshots = {row['game_id']: row for row in auth.prediction_history(None)}
    games = []
    for game in payload['games']:
        snapshot = snapshots.get(game['game_id'])
        eligible = snapshot and snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance']
        result = ('not_scored' if not eligible else 'pending' if snapshot['correct'] is None else
                  'true' if snapshot['correct'] else 'false')
        games.append({**game, 'pregame': snapshot if snapshot and snapshot['captured_state'] == 'FUT' else None,
                      'pregame_result': result})
    return {**payload, 'games': games}
