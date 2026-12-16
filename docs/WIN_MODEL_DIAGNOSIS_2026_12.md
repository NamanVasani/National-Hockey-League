# Winner model diagnosis and improvement study (December 2026)

Scripts: `research/win_accuracy_2026_12.py` (results in `docs/win_accuracy_2026_12.json`) and
`research/goal_backtest_2026_12.py` (results in `docs/goal_model_backtest_2026_12.json`).

## How it was tested

- Walk-forward: for each held-out season 2021-22 to 2025-26 the model is trained only on earlier seasons,
  tuned on the season just before it, then scored on the held-out season. 6,551 held-out games in total.
  The current season 2026-27 (546 games so far) is a separate check.
- All inputs are built only from games before each match (no look-ahead; `test_win_context.py` checks this).
- The adoption rule was set before looking at results: higher pooled accuracy AND lower log loss AND
  not worse in at least 3 of 5 seasons AND buildable live from free data.
- Closing odds: no free historical closing odds are in the project, so there is no bookmaker comparison.
- Injuries: no historical injury data exists in the project, so injuries could not be tested.

## Why picks fail (held-out seasons, production model)

| Breakdown | Group | Right |
|---|---|---|
| Confidence | 50–55% (32% of games) | 52.6% |
| | 55–60% | 58.4% |
| | 60–65% | 61.5% |
| | 65–70% | 67.4% |
| | 70%+ | 74.1% |
| Picked side | home (picked 64% of the time) | 60.3% |
| | away | 58.2% |
| Rest | picked team on a back-to-back | 54.0% |
| | opponent on a back-to-back | 67.6% |
| | neither | 58.7% |
| Starting goalie (actual starter, explanation only) | picked team started a backup-type goalie | 57.5% |
| | similar starters | 59.9% |
| Team strength gap | tiny / small / medium / large | 54.8% / 57.0% / 61.3% / 63.6% |
| Season stage | first 10 games / games 10–29 / game 30+ | 58.8% / 57.3% / 60.6% |

Live recorded picks (450 settled, 59.8%): 50–55% picks were right 49.4% of the time, 70%+ picks 82.6%.
Games settled in a shootout were picked right only 43.6% (overtime 55.6%, regulation 62.4%).
Picks where the picked team was on a back-to-back: 48% (only 25 games).

What this means in plain words:
- About a third of games are close to a coin flip (50–55%). Most wrong picks come from these.
- Shootouts are close to random; no pregame model can do much there.
- Back-to-back fatigue matters (54% vs 68%), and the old model did not use it directly.
- Knowing the real starting goalie in advance only helped a little in the test (upper bound 59.2%,
  below other options), so goalie news is not the big missing piece.

## Candidates (held-out pooled, 6,551 games)

| Model | Accuracy | Log loss | Brier | Calib. error | ≥60% picks (share) | ≥65% picks (share) | 2026-27 so far |
|---|---|---|---|---|---|---|---|
| Production (before) | 59.56% | 0.6653 | 0.2365 | 0.007 | 65.7% (41.4%) | 70.2% (19.8%) | 59.5% |
| **Adopted: logistic, tuned C, all usable inputs** | **60.24%** | **0.6604** | **0.2342** | 0.010 | 66.6% (45.0%) | 70.2% (26.1%) | 60.8% |
| Ensemble production + logistic | 60.17% | — | — | — | — | — | — |
| Production + all new inputs | 59.9% | — | — | — | — | — | — |
| Logistic, production inputs only | 59.79% | — | — | — | — | — | — |
| Production + Platt calibration | 59.85% | worse | — | — | — | — | — |
| Production + isotonic calibration | worse | worse | — | — | — | — | — |
| Boosting (tuned) | 59.4% | — | — | — | — | — | — |
| Margin Elo with home ice only | 59.0% | — | — | — | — | — | — |
| Elo formula | 58.7% | — | — | — | — | — | — |
| Always pick home | 53.7% | — | — | — | — | — | — |

Full numbers for every candidate are in `docs/win_accuracy_2026_12.json`.

New inputs (13): back-to-back and games in last 4 days, time-zone shift, last starter GSAx and team save %,
Elo with goal margin and home ice, recent shot share and shot difference, points %, season goal difference.

## Decision

Adopted, because it passed every part of the rule:
- accuracy +0.67 points (95% range −0.12 to +1.47, so the gain is small and not certain),
- log loss −0.0050 (95% range −0.0072 to −0.0028, a clear improvement in probability quality),
- not worse in 3 of 5 seasons; 2025-26 was a hard season for both (54.3% vs 55.0%).

Honest caveat: the realistic ceiling is about 60–62%. This change moves the model from about 59.6% to
about 60.2% on past games. Do not expect big jumps.

## Goal model, tested on past games

Held-out 2023-24 to 2025-26, 3,936 games: exact score 6.83%, winner 57.55%, 1.42 goals off per team.
This season so far (546 games): exact score 6.41%, winner 59.16%, 1.44 goals off per team.
These are now shown in a "Tested on past games" section on the Goal prediction page.

## Deploy step (after merge)

The new model is not switched on by merging. On the live machine run once:

```
.venv/bin/python adopt_context_win_model.py          # dry run, prints the checks
.venv/bin/python adopt_context_win_model.py --apply  # writes a new release and switches to it
```

then restart the service. The daily retrain keeps using the context inputs automatically after that.
