"""Read-only secondary score measure for non-NHL goal/score modules.

Uses each saved pregame forecast's own recorded tolerance (e.g. basketball ±10 points,
tennis/volleyball ±1 set) and counts how often each side's predicted score was within it.
It never changes exact-score results, models or the immutable score_picks ledger.
"""
import json


def summarize(rows, sport=None):
    """rows: (payload_json, actual_json) pairs. Settled numeric finals only."""
    rows = rows_list = list(rows)
    sides = side_hits = matches = both = 0
    tolerance = unit = None
    for payload, actual in rows:
        if not actual:
            continue
        final = json.loads(actual)
        pick = json.loads(payload)
        if not isinstance(final, list) or pick.get('tolerance') is None:
            continue  # excluded/not-scored results are stored as objects
        score = pick.get('score') or pick.get('rounded')
        if not score:
            continue
        tolerance, unit = pick['tolerance'], pick.get('unit')
        hits = [abs(p - a) <= tolerance for p, a in zip(score, final)]
        sides += 2
        side_hits += sum(hits)
        matches += 1
        both += all(hits)
    return {'tolerance': tolerance, 'unit': unit, 'sides': sides, 'sides_within': side_hits,
            'side_rate': side_hits / sides if sides else None,
            'matches': matches, 'both_within': both, 'match_rate': both / matches if matches else None,
            'user_rule': user_rule(rows_list, sport)}


def user_rule(rows, sport=None):
    """The user's rule (2026-11-19): predicted higher-scoring team wins AND (one score exact OR both within ±1),
    or both exact; a predicted draw needs a draw within ±1. Uses ±1 in the sport's own unit."""
    from score_decision import rule_success
    settled = correct = 0
    for payload, actual in rows:
        if not actual:
            continue
        final, pick = json.loads(actual), json.loads(payload)
        score = pick.get('score')
        if not isinstance(final, list) or not score:
            continue
        settled += 1
        correct += rule_success(score, final[:2], sport=sport)
    from score_decision import RULE_TOLERANCE
    exact, near = RULE_TOLERANCE.get(sport, (0, 1))
    return {'settled': settled, 'correct': correct, 'rate': correct / settled if settled else None, 'exact': exact, 'near': near}


def progress(ledger, sport, competition):
    with ledger() as db:
        rows = db.execute('SELECT payload, actual FROM score_picks WHERE sport=? AND competition=? AND actual IS NOT NULL',
                          (sport, competition)).fetchall()
    return summarize(((row[0], row[1]) for row in rows), sport)
