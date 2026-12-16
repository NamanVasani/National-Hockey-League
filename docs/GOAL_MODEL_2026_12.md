# NHL goal model (December 2026)

**Problem:** the selected NHL goal pair published only 4-2 or 2-4 (139 of 139 saved picks). Its decision rule
chose the score that maximised the "within one goal" rule, and that rule always prefers 4-2.

**New model (`nhl_goal_model.py`):** time-weighted Poisson with team attack and defence strength (Dixon-Coles
style), home ice, back-to-back rest for both teams, and recent form through a 120-day half-life (tuned on 2022-23).
Ties in regulation become one-goal overtime/shootout wins. The published score is the rounded expected goals per
team (a rounded tie becomes the more likely one-goal result); exact-score and win probabilities are saved with it.

**Held-out check** (2023-24, 2024-25, 2025-26; 3,936 games; weekly walk-forward refits) —
`research/goal_model_eval_2026_12.py`, results in `docs/goal_model_eval_2026_12.json`:

| | New model | Current pair* | League average |
|---|---|---|---|
| Goal error per team (MAE) | **1.42** | 1.47 | 1.46 |
| Exact-score hits | **6.8%** | 3.8% | 6.9% |
| Winner right | 57.6% | 57.6% | 54.2% |
| Exact-score log-loss | 3.704 | **3.699** | 3.729 |
| Different scorelines used | **7** | 4 (98.8% 4-2/2-4) | 1 (3-2) |
| Spread of predicted totals (std) | **0.85** | 0.21 | 0 |

\*The current pair was trained with data through 2026-11-16, so its held-out numbers are partly in-sample.

**Running it:** the model refits at the end of every `daily_cycle` (so the sleep catch-up refits too) into
`data/goals/goal-model/current.json`. Because the fixed-pair source pins change, run `python enable_goal_model.py`
once after merging and before restarting; it writes a new release id, so old picks stay archived separately.
