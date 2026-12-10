"""Graded-only total-score measures (kept outside the fingerprinted goal_performance.py)."""
import numpy as np

# Declared before looking at live results (training-period medians from the Dec 2026 study).
TOTAL_LINES = {'nhl': 5.5, 'football': 2.5, 'basketball/nba': 227.5, 'basketball/wnba': 165.5}
TOTAL_BANDS = {'nhl': 1, 'football': 1, 'basketball': 10, 'rugby': 7, 'tennis': 0, 'volleyball': 0}


def total_measures(sport, competition, pairs):
    """Honest, separate total-score measures over GRADED picks only.

    pairs: (expected [home, away], actual [home, away]) for picks with a verified final score.
    Over/under uses the declared line (set sports: 2.5 sets best-of-3, 3.5 sets best-of-5).
    Exact-score accuracy is not affected.
    """
    band = TOTAL_BANDS.get(sport)
    line = TOTAL_LINES.get(f'{sport}/{competition}', TOTAL_LINES.get(sport))
    graded = within = ou = ou_right = 0
    for expected, actual in pairs:
        if not isinstance(actual, (list, tuple)) or len(actual) != 2 or band is None:
            continue
        total, predicted = sum(actual), float(sum(expected))
        graded += 1
        within += abs(total - np.floor(predicted + .5)) <= band
        game_line = 2 * max(actual) - 1.5 if sport in ('tennis', 'volleyball') else line
        if game_line is not None:
            ou += 1
            ou_right += (predicted > game_line) == (total > game_line)
    if not graded:
        return None
    return {'graded': graded, 'band': band, 'total_within': int(within), 'total_within_rate': within / graded,
            'line': line if sport not in ('tennis', 'volleyball') else 'sets', 'over_under_graded': ou,
            'over_under_correct': int(ou_right), 'over_under_rate': ou_right / ou if ou else None}
