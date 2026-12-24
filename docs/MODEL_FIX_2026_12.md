# Where the NHL models lack, and the fixes (24 Dec 2026)

Script: `research/model_fix_2026_12.py` -> `docs/model_fix_2026_12.json`. The test is strictly walk-forward: winner models are retrained every week and goal models every day, each time only on games before that date. All tuning used 2024-25 only. The tests cover 2025-26 (1,309 games) and 2026-27 up to 19 Dec (575 games).

## 1. Missed goal-pick deadlines
- `nhl_fixed_pair.forecast` refused to make a pick when the score history was more than 3 days old. A failed try was saved as `inference_failure`. When the deadline passed, the row was overwritten with a bare `missed_deadline`, which threw away the real reason.
- The history only refreshes in the 10:15 "daily" run. GitHub cancels that run when a newer run queues behind it (concurrency group): there was no daily run on 20 Dec, and the runs on 21 and 23 Dec were cancelled. Before 20 Dec 08:40 UTC, runs also came only every 3-6 hours.
- Evidence: on the Mac copy for 20 Dec, every pick failed until the stats fallback (#27) was merged at 13:15 UTC. Seven picks were then saved at 13:19, and the two early games had already been missed.
- The 5-hour trial is a separate case. Its fixed 120-second window (`nhl_five_hour.WINDOW_SECONDS`) is almost never hit by a job that runs every 30-60 minutes. It is a frozen research trial, so it was left unchanged.
- The fixes:
  - A run whose history is behind now retrains before the fixed-pair step (`deploy/actions_job.py`).
  - The team-strength goal model accepts history up to 7 days old, but never history that includes the match day.
  - Every failure is now logged, and a missed row keeps its last error.
  - The automatic re-pin (`nhl_fixed_pair_repin.py`) only accepts the exact pins that were reviewed before this change.
  - Tests: `test_goal_deadline_fix.py`.

## 2. Winner model causes (in code)
- Home advantage is learned once, as the logistic regression intercept, from every season since 2009 with equal weight. Home teams won 53-56% in those seasons and 52% this season. The Elo rating also adds a fixed +35 for home (`NHL.py:32,151`).
- Team strength updates slowly. Elo uses K=20 and never regresses toward the average between seasons (`NHL.py:31,139-160`). Recent form uses 10-game rolling means (`NHL.py:30`), and win % uses an 82-game rolling window that spans seasons (`NHL.py:124-130`).

## 3. Results (walk-forward)
| Winner (2025-26 / 2026-27) | Accuracy | Log loss | Home picks | Close games (50-55%) |
|---|---|---|---|---|
| OLD | 54.1 / 60.7 | 0.6866 / 0.6567 | 66.5 / 65.2 | 36.5 / 34.1 |
| + home advantage that follows the season | 54.2 / 60.5 | 0.6867 / 0.6568 | | |
| + newer seasons count more | 54.6 / 61.0 | 0.6879 / 0.6559 | | |
| + fast team strength (in-season Elo, weighted form) | 54.9 / 61.4 | 0.6848 / 0.6534 | | |
| + power play / penalty kill, team save %, shot share = NEW | 54.7 / 62.1 | 0.6845 / 0.6539 | 66.6 / 63.8 | 34.2 / 31.7 |

| Goals (2025-26 / 2026-27) | Owner rule | Exact | Team within ±1 | Goals off per team |
|---|---|---|---|---|
| OLD (rounded expectation) | 32.2 / 35.0 | 6.3 / 6.3 | 59.7 / 59.6 | 1.41 / 1.43 |
| + score chosen for the owner rule | 34.5 / 38.6 | 5.0 / 4.7 | 47.9 / 49.9 | 1.81 / 1.75 |
| + score follows the NEW winner pick | 35.2 / 40.2 | 4.9 / 5.2 | 48.6 / 51.4 | 1.78 / 1.67 |
| + tuned recency (90 days) = v2 | 35.5 / 40.5 | 4.9 / 5.4 | 48.9 / 51.7 | 1.77 / 1.66 |

Honest limits:
- Choosing the score for the owner rule raises owner-rule success, but it lowers exact-score and within-±1 rates.
- Home advantage that follows the season adds nothing measurable. The home-pick rate stays at about 64%, because many close games really do lean slightly home.
- Winner gains are about 0.6-1.4 points, within normal noise for 575 games.
- No historical "probable goalie" exists, so goalie quality comes from recent team save %.

## Deploy
- Goal model v2: after merging, run `python enable_goal_model_v2.py` on the pipeline state. It creates a new release, so earlier picks stay in their own records. Roll back with `fixed-pair.json.before-goal-v2`.
- Winner NEW features (`nhl_win_adaptive.py`) are proven in research only. They are not yet wired into the live predictor.
