# NHL model investigation and repairs — November 4, 2026

The release and evaluation defects below are repaired. A reliable increase in future prediction accuracy has **not** been established. No experimental model was promoted. This investigation covers NHL; it does not establish accuracy improvements for the other sports.

## What the recorded results show

- Winner predictions: 117 correct out of 189 settled, eligible pregame picks, or 61.90%, through the November 3 league day. The most recent three days were 8/20, or 40%. The smaller recent sample confirms the slump but cannot by itself identify a model defect.
- Archived first whole-goal estimates: 1 exact match out of 15 settled predictions, or 6.67%; four more predictions were pending. Both teams' final scores must match for an exact hit.
- The older goal model's historical test has approximately 7.33% exact full-match accuracy and 1.42 goals of absolute error per team. Its roughly 60% within-one-goal figure is a different metric. The archived small prospective sample does not establish a new deterioration from that low historical exact-score rate.
- New strict exact-score forecasts are withheld: the player-aware candidate failed its existing validation and input-availability requirements. Restoring archived predictions did not create a better model.

## Repaired code

1. **Winner promotion could accept declining winner accuracy.** `NHL.promotion_quality` previously checked log loss and calibration, allowed 0.002 loss regression, and did not check accuracy or Brier score. It now requires nondecreasing matched-validation accuracy and nonincreasing log loss and Brier score, while retaining the calibration limit. Reports identify each failed check.
2. **A rejected architecture could also block fresh history.** Training now compares the selected configuration with the refitted incumbent before computing later-test results. If its accuracy or probability metrics regress, it refits the incumbent architecture on the fresh completed history. The independent promotion gate still checks the resulting release. A regression test reproduces a candidate with better log loss/Brier/calibration but worse winner accuracy; the candidate is rejected.
3. **An in-progress season could become the historical test once it reached 500 games.** Completed validation/test seasons now exclude the current NHL season. New completed games still enter the final serving refit.
4. **Exactly 50% probabilities had inconsistent winner labels.** Numeric binary model-selection metrics now use the same home-at-50% rule as NHL serving.
5. **Goal-model selection omitted the probability of the complete score.** The reference goal trainer now measures and guards joint score log loss alongside exact-match accuracy, score MAE, marginal Poisson deviance and five-plus-goal Brier score. The guard's version and training signature changed so the worker rebuilds its reference release. This does not relax or activate the separate strict exact-score model.

## Investigated limitations and experiments

The existing winner features omit confirmed current starters and timestamped lineup changes. The goalie feature is a last-known-team-goalie proxy. Data diagnostics also detect a roughly twofold change in giveaway counts between 2023–24 and 2024–25. Dropping those inputs is a plausible experiment, not an established cure.

Four earlier-season winner folds covered 5,242 games. The refitted incumbent reached 60.70% accuracy; a simple logistic model reached 61.14%; removing turnover inputs reached 60.99%. The simple model's family-adjusted paired calendar-week gain interval was approximately **−0.25 to +1.11 percentage points**. None of the three declared alternatives established a positive gain, so the decision retained the incumbent. The later 2025–26 season did not select a replacement, and the current prospective slump was not used for tuning.

For goals, the existing research already compared recent windows, xG, goalie quality, skater availability, contextual features, larger models, distribution corrections and alternative score decisions. Those reports did not qualify a replacement. Low-variance expected goals near three do not imply a hard three-goal cap, and forcing more varied score guesses is not evidence of improved accuracy.

A new parameter-free diagnostic inverted final-goal means into rates consistent with the no-tie Poisson distribution. On 3,906 earlier validation games, exact hits moved from **6.861% to 6.938%**, but goal MAE worsened from **1.4163 to 1.4199**, other rate metrics regressed, and the paired gain interval included zero. It was rejected. Its self-check verifies recovered distribution means against the full probability grid, including asymmetric low-scoring cases.

Input collection was checked directly. Some official shift feeds contain no rows; others have inconsistent durations or overlapping shifts. For example, one record spans 00:00–11:43 but reports a duration of 05:22. These remain invalid inputs. The cache has thousands of verified player-feature games but much less shift coverage; incomplete historical pairing data and unproved historical pregame lineup availability still block exact-model qualification. Later downloads cannot prove that a lineup was available before a past game started.

## Validation and running service

- 112 prediction, sports, exact-score, distribution, starter, chronology and research regression tests passed.
- The model-validation, daily-cycle and pipeline scripts passed. Added tests cover accuracy regression despite improved probability metrics, incumbent fallback, later-test independence, 50% ties and current-season exclusion.
- A real-data staged retrain of 19,318 eligible games passed all stricter promotion checks. Its historical winner test remained approximately 55.00%; this check does not establish new accuracy.
- The local NHL service was restarted on port 8000. Health, pages and final readiness responded with HTTP 200; final readiness reported `ok` with no operational issues. Initial readiness returned 503 during worker warmup.
- All settled winner prediction snapshots and all 19 original goal-count records were preserved. During the investigation, the existing daily-learning process ingested November 3 results and refreshed **15 still-unstarted winner estimates** under its existing policy. Their old/new timestamps, model versions and probabilities are retained in the evidence directory. Those updates are not a new experimental accuracy result.
- Numerical-library runtime warnings appeared in the existing native matrix-multiplication paths; finite-output checks and the listed regression suites passed. The underlying library warning was not diagnosed as a cause of the slump.

Evidence: `data/operations/model-repair-20261104T052039Z/`, including source-before copies, focused diffs, declared experiments, paired predictions, selection decisions, test logs, staged model/guard results and live/prediction-record verification. The research script writes no active model manifest or prediction ledger.

SatQuery is running at `http://127.0.0.1:3000` with its API on port 8004. Bitcoin Tracker is running at `http://127.0.0.1:8001`. Both websites responded with HTTP 200. Browser navigation could not be completed because macOS computer capture failed.

Fresh future-game accuracy, unavailable official inputs, and other-sport model improvements remain unverified. The strict NHL exact-score model remains inactive.
