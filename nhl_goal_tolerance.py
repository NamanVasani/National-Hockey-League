"""Read-only secondary goal measure for the selected NHL goal model.

Counts how often each team's saved goal prediction was within one goal of its official final.
This is a separate, easier measure; it never changes the user's success rule, the pinned model
or the immutable ledger (rows are only read).
"""
import json


def within_one(rows):
    """rows: iterables of (prediction_json, actual_json) for settled captured forecasts.
    Score order in both is [home, away]."""
    teams = team_hits = matches = both = 0
    for prediction, actual in rows:
        if not prediction or not actual:
            continue
        predicted, final = json.loads(prediction)['score'], json.loads(actual)
        hits = [abs(int(p) - int(a)) <= 1 for p, a in zip(predicted, final)]
        teams += 2
        team_hits += sum(hits)
        matches += 1
        both += all(hits)
    return {'team_scores': teams, 'team_within_one': team_hits,
            'team_rate': team_hits / teams if teams else None,
            'matches': matches, 'both_within_one': both,
            'match_rate': both / matches if matches else None}


def progress(service, release):
    """Settled statuses only; pending, missed-deadline and excluded rows are not counted."""
    with service.ledger() as db:
        rows = db.execute("SELECT prediction, actual FROM fixed_pair_picks WHERE release=? "
                          "AND status IN ('exact','near_correct','missed') AND captured_at IS NOT NULL",
                          (release,)).fetchall()
    return within_one((row[0], row[1]) for row in rows)
