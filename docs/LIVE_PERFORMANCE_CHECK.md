# Live performance health check (2026-12-07)

Data: a read-only copy of the live database (`prediction_snapshots`), scored the same way as the
site (`auth.prediction_scoreboard`, from 2026-10-08). 379 settled pregame picks through 2026-12-05.
Every number below can be re-checked from that table.

## The short version (plain English)

- **The model is working, and it is working as well as it ever could be expected to.** Live it is
  **59.1% (224 right, 155 wrong)**. On a full held-out season it scored **55.0%** in testing.
  Always picking the home team would have scored **52.0%** on these same games. A coin flip scores 50%.
- **The ~70% early run was mostly luck.** Over its first two weeks the model was 64.6% (62/96).
  The model's own probabilities said it should expect about 58.8% on those games. A run that hot
  happens by chance about 1 time in 7 for a model like this. Hockey has many one-goal games,
  overtimes and shootouts. No public NHL model holds 70% over a season. Good ones sit around 55-60%.
- **There was one real problem, and it is now fixed.** Some picks were saved before the
  latest results had been loaded. That happened when the Mac's internet kept failing
  (DNS errors in the service log on 25-27 Nov and 29 Nov-4 Dec) or the service restarted.
  Those picks used team form that was missing a game or two. They went **18-27 (40%)**.
  Picks with fully up-to-date inputs went **197-123 (61.6%)**. The fix re-makes any unplayed
  pick automatically once a newer model and data release is live, even after a restart.
- **Scoring is correct.** All 402 graded picks match the official winner, overtime and shootout
  wins included. No game is counted twice and nothing was excluded.

## 1. Is the right model deployed?

- `data/active_model.json` points to release `20261206T074144-cf4998`. Its model file's SHA-256
  (`3a5b8137…`) matches the checksum file and the `model_sha256` saved on the 6-7 Dec picks.
- Every pick carries the checksum of the release that made it (37 releases since 8 Oct). Every
  release from 10 Oct onward was found on disk with its data cutoff. The 14 picks from 8-9 Oct
  came from releases that have since been cleaned up.
- No candidate model was ever rejected by the promotion check. Every gap between releases came
  from failed downloads ("Waiting for the complete final-day statistics", network errors), not
  from a model that got worse.

## 2. Were the inputs fresh at prediction time?

The features come from the active release's data: rolling 10-game form, season win %, rest days,
Elo and goalie save %. Current-season win % really does use the current season
(`season == 20262027`). For each pick, I counted how many of **its two teams' own completed games**
were missing from the data it was made with:

| Inputs at pick time | Picks | Right | Accuracy | 95% range | Model expected |
|---|---|---|---|---|---|
| Fully up to date | 320 | 197 | 61.6% | 56.1-66.7% | 58.3% |
| Missing ≥1 of the teams' games | 45 | 18 | 40.0% | 27.0-54.5% | 57.1% |
| Release no longer on disk (8-9 Oct) | 14 | 9 | 64.3% | 38.8-83.7% | 60.7% |

Stale-input picks by period: mid-season 11/23 (47.8%), last three weeks 7/22 (31.8%). The fresh
picks in the last three weeks were 59/100 (59.0%). So most of the recent dip sits in those
stale picks. Worst days: 22 Oct (6/12), 27 Nov (4/15), 30 Nov (2/6).

**Honest caveat.** I found this split after looking at the data, and 45 picks is a small sample.
Being one or two games behind should make a pick a bit worse, not worse than a coin flip. Part of
the 40% is bad luck on top of the staleness. Still, the cause is real and it is now fixed.

**Why it happened (the bug).** A pick is saved early, then re-made after the overnight retrain.
That re-make depended on an in-memory flag. The flag was lost when the service restarted, and it
was skipped when the next capture attempt failed on a flaky network. Example: the 11-27 picks
were frozen at 05:00 UTC on 26 Nov with the 25 Nov release. The 26 Nov release went live at
06:33 UTC, but those picks were never re-made.

**Fix (this PR).** `Predictor.scheduled_predictions` now also re-makes an unplayed pick whenever
its saved model checksum differs from the live model. This needs no memory between runs, so it
survives restarts and failed attempts. Settled or started games are never touched.
Regression test: `check_pick_from_older_model_is_remade_without_flag` in
`test_live_operations.py`. It fails on the old code and passes now.

The 1-4 Dec gap (no picks saved at all) came from the season-list HTTP 400 feed bug. Commit
bc6ed7e on this branch already fixes that.

## 3. Is scoring correct?

- All 402 graded rows were checked against the official `outcome` field in the latest `game.csv`.
  There were 0 wrong winners and 0 home/away mix-ups. The live feed's final score includes the
  shootout goal, so shootouts are graded to the right team (47 OT and 33 SO games among the picks).
- There are no duplicate game IDs and no duplicate matchups on the same day.
- Only picks frozen before puck drop (`captured_state = 'FUT'`) count. Before 8 Oct there are 21
  trial rows, all flagged and left out. Since 8 Oct, 2 rows were first saved after puck drop and
  are shown as "not scored". The other 10 are still pending (6-7 Dec). None of these is in the 224-155.

## 4. Regression to the mean, or decay?

95% Wilson ranges for the accuracy in each window:

| Window | Picks | Accuracy | 95% range | Expected* | Home won |
|---|---|---|---|---|---|
| 8-21 Oct | 96 | 64.6% | 54.6-73.4% | 58.8% | 58.3% |
| 22 Oct-14 Nov | 161 | 59.6% | 51.9-66.9% | 58.1% | 49.7% |
| 15 Nov-5 Dec | 122 | 54.1% | 45.3-62.7% | 58.2% | 50.0% |
| **All** | **379** | **59.1%** | **54.1-63.9%** | **58.3%** | **52.0%** |

\*Expected = the average probability the model gave its own pick. If those probabilities are honest,
accuracy should move around this line.

- All three windows overlap each other and the expected line. Early vs last three weeks:
  z = 1.56, p ≈ 0.12. That is **not** significant evidence of decay.
- Simulating a model whose probabilities are exactly right: an early run of 64.6% or better
  shows up 15% of the time, and an overall total of 59.1% or less shows up 65% of the time.
  The overall record is exactly what an honest ~58% model produces.
- Calibration (what the model said → what happened): 50-55% → 49.3% (136 picks),
  55-60% → 59.5% (111), 60-65% → 63.0% (81), 65%+ → 78.4% (51). Higher confidence really does
  mean more wins. Brier score 0.233 vs 0.250 for coin flip and 0.250 for the home-rate baseline.
  Log loss 0.658 vs 0.693.

**Verdict:** the drop from ~70% is mostly regression to the mean plus normal streaks. Part of the
last three weeks' dip came from stale-input picks during network outages, and that is now fixed.
Expect roughly **56-60%** from here, with single weeks swinging anywhere from 45% to 70%.

## What changed on the site

The Performance page has a new card, "Is the model on track?". It shows weekly accuracy with its
95% range, the expected line, and the always-home and coin-flip baselines. It also lists the
calibration bins, so a bad week can be judged in context.

## What the owner needs to do

1. Review and merge this PR.
2. Restart the local service so it runs the new code (`launchctl kickstart -k gui/$(id -u)/com.iceedge.nhl`).
3. Keep the Mac online and awake around 04:00-08:00 UTC, when results are learned and picks re-made.
