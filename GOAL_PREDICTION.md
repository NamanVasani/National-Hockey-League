# Goal prediction and performance

Latest local update: a goalie starter-aware candidate is trained and deployed for separate research forecasts. It failed earlier validation, so Ridge remains the headline model. See [GOAL_STARTER_MODEL.md](GOAL_STARTER_MODEL.md) for inputs, checks, deployment and remaining limitations.

Updated November 1, 2026. The score policy requires at least 30 prior matches per participant and uses up to 35. Nineteen competitions meet the current serving requirements. ATP/WTA score forecasts are withheld until verified best-of formats and sufficient supported history are available. NHL uses the corrected league-day feature policy; set sports also require format-aware decoding and evaluation. Existing winner models and winner picks are separate.

The NHL training path now rejects candidate validation regressions against the
refitted incumbent in exact-score accuracy, integer score error and goal-rate
diagnostics. A nine-configuration rolling historical study did not establish a
replacement meeting its declared criteria; Ridge forecasts remain. See
`GOAL_SCORE_QUALITY.md` for the evidence and remaining limitations. This guard is
not an accuracy improvement claim.

## Current NHL release

The selected ridge regressor uses 70 prior-game inputs, including scoring form,
home/away form, shots, power plays, penalty killing, historical saves, workload,
rest and Elo. Confirmed starters, timestamped injuries/lineups, shot quality and
verified travel distances remain unavailable. Missing measurements stay missing.
Verified shootout winners receive the deciding final-score goal when legacy
statistics omit it. The joint integer decoder excludes tied NHL final scores.

There is no three-goal ceiling. Each displayed number is a point estimate; actual
scores may be higher or lower. Decoder checks cover six- and nine-goal estimates,
and an end-to-end synthetic training test verifies forecasts above three. These
checks establish absence of a hard cap, not skill at forecasting unusually high scores.

The final model fits 29,846 supported matches through October 31. A chronological
test of 6,247 later matches achieved **7.35% exact full-match accuracy** and
**1.421 goals MAE for the displayed integer scores**. The recent-form baseline
achieved 7.08% exact matches; the constant legal-score baseline achieved 6.72%.
These are historical results, not a prospective accuracy claim. Eligibility,
calendar grouping and dates changed, so comparisons with the earlier 7.21% report
are not a controlled measure of improvement.

A separate remaining-goal model was tested on 230,976 states from 21,538 games.
It did not beat the rate baseline on validation and is **not activated**. Live
forecasts retain the existing current-score/remaining-time method.

## Six correctness fixes

1. NHL feature construction, chronological splits, rest/workload and inference use
   one league-day convention. Statistics noon timestamps and legacy actual UTC
   starts are handled separately. Real fixture starts and existing ledger dates
   remain UTC; new predictions also record their `feature_date`.
2. Live score probabilities apply to remaining goals, with the current score fixed.
3. Upcoming boards hide excluded picks and reject capture times after a corrected
   start. The ledger retains the original forecast for performance evidence.
4. Missing live models return a controlled unavailable result. Competition failures
   are isolated and retried; the registered goal worker reports dead/stalled/failed
   states through `/ready`. A stale NHL feed is reported after both fixture days
   have been attempted, so an outage today does not prevent tomorrow's capture.
5. New captures acquire the SQLite write lock before the final start-time check.
   Inserts and legacy revisions roll back if writing crosses the deadline.
6. Football live forecasts wait when the clock reaches regulation/extra-time end
   without verified remaining added time. They cannot silently copy the current
   score into a new zero-time forecast.

Existing supported pregame and first-live forecast payloads are preserved. The
corrected model applies to new forecasts; prior releases remain identifiable for
honest comparison. These six fixes do not supply the other missing inputs or
establish improved future prediction accuracy.

Ten competitions cannot meet the new training requirement in collected history:
FIFA World Cup, FIFA Club World Cup, Conference League, UEFA EURO, Nations League,
Copa América, both table-tennis competitions, Rugby World Cup and The Rugby
Championship. Their score models are unavailable until sufficient participant
history is collected; the app must not serve their older ten-match score models.

Completed and started pregame predictions remain frozen. Only unstarted legacy
picks below the history requirement can be replaced, with their original payloads
archived in `score_pick_revisions`. Historical noon dates cannot overwrite a saved
fixture's real start time or invalidate a correctly timed forecast. Saved model
versions remain attached to the performance records.

## Five follow-up safeguards

See `GOAL_REMAINING_FIXES.md` for verified set-format gates, explicit pooled/per-model results, complete ledger-referenced model backups, snapshot-aware retraining and separate pregame/live release attribution. Unknown tennis formats suppress forecasts; old frozen records retain their original scores and attribution.

## Reading the goal pages

The goal board uses the same team-logo scoreboard cards as Match Predictions.
Away team is on the left; home team is on the right. Match date and start time
include the viewer's local time zone. The current score and the integer predicted
final score are labelled separately. Upcoming forecasts show their original
capture time and remain fixed for later comparison. Date navigation and live/upcoming/final
counts follow the existing dashboard style.

Goal Performance follows the existing Performance layout: daily Correct, Missed,
Pending and exact full-match accuracy, followed by a match-by-match table with
team badges/names, match date/time, predicted score, actual score and result.
Both final team scores must match for a result to be Correct. Select Before the
match or First live forecast to review the separate saved records. NHL date
filters follow New York game days; other sports follow UTC. Historical model
metrics remain available in the collapsed Historical model check section.

## What is available

- `/goal-prediction`: actual fixtures only, integer scores per side, live games first, and a 15-second visible-page refresh. Manual matchup entry, decimal goal estimates and ranges have been removed from the page.
- `/goal-performance`: exact-score historical and frozen pregame results, plus a separate record of the first genuinely observed live integer forecast per game. Final scores are shown as outcomes and never counted as live predictions.
- `goal_prediction.py`: four declared candidates (recent attack/defence, standardized ridge, Poisson and histogram boosting); selection uses earlier validation exact full-match accuracy, then mean-estimate MAE.
- `goal_performance.py`: exact-score, tolerance, interval coverage, MAE, RMSE and total-score-error calculations.

## Samples used for a new prediction

Goal/point models require **30–35 completed prior matches per participant** for scoring and available statistical form, plus rest, venue and a league scoring average over up to 1,000 prior individual scores. Participants below 30 receive no score forecast. Both sides produce one model input row; model weights use the larger supported history. Same-UTC-day results are excluded. Models are refreshed hourly from the history maintained by the existing API workers.

The existing NHL winner model uses up to **10 prior games per team** (at least three), and the latest known goalie's **10 prior recorded starts**. It also uses season form (or up to 82 prior games at season start), rest and Elo. Its saved artifact is fitted on **19,279 eligible games** and reports **54.55% winner accuracy on 1,309 games** in its later 2025–26 historical test. Other sports' winner models also use ten-match rolling form and longer-term strength/experience; modern versions include recent workload from up to 20 recorded appearances. Their actual fitted counts and existing winner test results are listed below.

## Accuracy definitions and limits

Per-side exact accuracy is the fraction of individual home/away final scores that equal the displayed legal integer prediction. Full-match exact accuracy requires both sides to be correct. The tolerance hit rate counts individual final scores within the stated tolerance: ±1 goal for NHL/football, ±10 points for basketball, ±7 points for rugby, and ±1 set for tennis/volleyball/table tennis. These are not equivalent to exact-score accuracy.

Chronological splits use the first 60% of distinct match dates for fitting, the next 20% for model selection and interval calibration, and the last 20% for testing. Match counts can therefore differ from 60/20/20. During testing, weights remain fixed and recent form updates only from earlier days, matching service behavior. Production weights are then refitted on all eligible history before today. Test outcomes never choose the model or interval width. Earlier private reports retain their interval calibration for reproducibility; the product displays single integer score predictions and exact-score accuracy only.

**The >60% full-match exact-score target was not reached.** Current machine-readable reports and unsupported-history errors are in `data/goals/evaluation.json`; each active release retains its own report and test predictions. Historical results do not establish future accuracy. Some competition test samples are very small.

Tennis, volleyball and table tennis predict **sets won**, not individual rally points. Their histories lack consistent rally totals or match-format metadata. The decoder selects non-tied historical set pairs compatible with verified format metadata when available; missing format metadata remains a limitation. NHL covers regular season only; other sport eligibility follows existing source policies. Interrupted/unplayed score results are excluded.

## Previous ten-match evaluation by competition (October 26; inactive policy)

The following figures are retained as the original evaluation record. They do not
describe the corrected 30–35-match releases or current availability.

### NHL

- **NHL**: score model fitted on 30,418 matches; tested on 6,318 (2021-12-12–2026-10-25). Exact per side **21.52%**; within ±1 goals **59.47%**; MAE **1.398 goals**. Existing winner model: 19,279 fitted matches, 54.55% accuracy on 1,309 test matches.

### Football

- **Premier League**: score model fitted on 6,525 matches; tested on 1,219 (2023-08-12–2026-10-25). Exact per side **31.62%**; within ±1 goals **81.46%**; MAE **0.946 goals**. Existing winner model: 6,525 fitted matches, 52.83% accuracy on 1,306 test matches.
- **FIFA World Cup**: score model fitted on 360 matches; tested on 77 (2026-06-19–2026-07-19). Exact per side **31.17%**; within ±1 goals **81.17%**; MAE **1.002 goals**. Existing winner model: 360 fitted matches, 60.81% accuracy on 74 test matches.
- **FIFA Club World Cup**: score model fitted on 210 matches; tested on 66 (2023-12-22–2025-07-13). Exact per side **23.48%**; within ±1 goals **62.88%**; MAE **1.303 goals**. Existing winner model: 210 fitted matches, 56.82% accuracy on 44 test matches.
- **Champions League**: score model fitted on 3,106 matches; tested on 674 (2022-09-07–2026-10-21). Exact per side **29.08%**; within ±1 goals **76.04%**; MAE **1.095 goals**. Existing winner model: 3,106 fitted matches, 62.46% accuracy on 626 test matches.
- **La Liga**: score model fitted on 6,403 matches; tested on 1,134 (2023-10-29–2026-10-25). Exact per side **35.54%**; within ±1 goals **85.19%**; MAE **0.870 goals**. Existing winner model: 6,403 fitted matches, 52.77% accuracy on 1,283 test matches.
- **Bundesliga**: score model fitted on 5,118 matches; tested on 1,009 (2023-05-07–2026-10-25). Exact per side **29.19%**; within ±1 goals **78.15%**; MAE **1.024 goals**. Existing winner model: 5,118 fitted matches, 52.78% accuracy on 1,025 test matches.
- **Serie A**: score model fitted on 6,375 matches; tested on 1,018 (2024-01-21–2026-10-25). Exact per side **32.71%**; within ±1 goals **85.56%**; MAE **0.884 goals**. Existing winner model: 6,375 fitted matches, 52.85% accuracy on 1,281 test matches.
- **Ligue 1**: score model fitted on 6,029 matches; tested on 1,065 (2023-04-16–2026-10-25). Exact per side **30.28%**; within ±1 goals **82.07%**; MAE **0.959 goals**. Existing winner model: 6,029 fitted matches, 51.08% accuracy on 1,208 test matches.
- **Europa League**: score model fitted on 5,930 matches; tested on 741 (2022-03-09–2026-10-22). Exact per side **32.05%**; within ±1 goals **81.85%**; MAE **0.947 goals**. Existing winner model: 5,930 fitted matches, 54.18% accuracy on 1,207 test matches.
- **Conference League**: score model fitted on 765 matches; tested on 189 (2025-10-02–2026-10-22). Exact per side **32.28%**; within ±1 goals **83.86%**; MAE **0.927 goals**. Existing winner model: 765 fitted matches, 54.90% accuracy on 153 test matches.
- **UEFA EURO**: score model fitted on 184 matches; tested on 41 (2024-06-18–2024-07-14). Exact per side **36.59%**; within ±1 goals **91.46%**; MAE **0.755 goals**. Existing winner model: 184 fitted matches, 35.90% accuracy on 39 test matches.
- **European Qualifiers**: score model fitted on 1,014 matches; tested on 181 (2023-06-17–2024-03-26). Exact per side **36.46%**; within ±1 goals **83.70%**; MAE **0.901 goals**. Existing winner model: 1,014 fitted matches, 65.38% accuracy on 208 test matches.
- **World Cup · Europe Qualifiers**: score model fitted on 1,010 matches; tested on 174 (2025-06-07–2026-03-31). Exact per side **33.33%**; within ±1 goals **74.14%**; MAE **1.107 goals**. Existing winner model: 1,010 fitted matches, 66.18% accuracy on 204 test matches.
- **World Cup · South America Qualifiers**: score model fitted on 341 matches; tested on 68 (2023-11-17–2025-09-09). Exact per side **27.94%**; within ±1 goals **85.29%**; MAE **0.937 goals**. Existing winner model: 341 fitted matches, 54.29% accuracy on 70 test matches.
- **World Cup · Asia Qualifiers**: score model fitted on 825 matches; tested on 206 (2023-11-16–2025-11-18). Exact per side **27.43%**; within ±1 goals **81.80%**; MAE **1.039 goals**. Existing winner model: 825 fitted matches, 62.35% accuracy on 170 test matches.
- **Nations League**: score model fitted on 766 matches; tested on 154 (2024-11-18–2026-10-06). Exact per side **29.22%**; within ±1 goals **82.79%**; MAE **0.998 goals**. Existing winner model: 766 fitted matches, 49.35% accuracy on 154 test matches.
- **Copa América**: score model fitted on 170 matches; tested on 35 (2021-07-07–2024-07-15). Exact per side **34.29%**; within ±1 goals **84.29%**; MAE **0.842 goals**. Existing winner model: 170 fitted matches, 52.94% accuracy on 34 test matches.
- **International Friendlies**: score model fitted on 4,605 matches; tested on 1,120 (2023-03-21–2026-10-07). Exact per side **30.58%**; within ±1 goals **81.70%**; MAE **1.000 goals**. Existing winner model: 4,605 fitted matches, 53.64% accuracy on 921 test matches.

### Basketball

- **NBA**: score model fitted on 3,519 matches; tested on 623 (2026-02-03–2026-10-25). Exact per side **3.61%**; within ±10 points **59.39%**; MAE **9.919 points**. Existing winner model: 3,519 fitted matches, 70.76% accuracy on 708 test matches.
- **WNBA**: score model fitted on 928 matches; tested on 195 (2026-07-08–2026-10-24). Exact per side **2.56%**; within ±10 points **67.44%**; MAE **8.843 points**. Existing winner model: 928 fitted matches, 73.16% accuracy on 190 test matches.

### Tennis

- **ATP · Men’s Singles**: score model fitted on 7,306 matches; tested on 1,539 (2026-06-19–2026-10-25). Exact per side **24.30%**; within ±1 sets **92.37%**; MAE **0.836 sets**. Existing winner model: 7,544 fitted matches, 63.90% accuracy on 1,540 test matches.
- **WTA · Women’s Singles**: score model fitted on 11,465 matches; tested on 2,631 (2026-06-20–2026-10-25). Exact per side **23.03%**; within ±1 sets **98.69%**; MAE **0.775 sets**. Existing winner model: 11,790 fitted matches, 63.57% accuracy on 2,377 test matches.

### Volleyball

- **NCAA · Women**: score model fitted on 8,740 matches; tested on 1,898 (2026-09-19–2026-10-25). Exact per side **30.11%**; within ±1 sets **81.38%**; MAE **0.925 sets**. Existing winner model: 8,740 fitted matches, 72.66% accuracy on 1,898 test matches.
- **NCAA · Men**: score model fitted on 1,904 matches; tested on 360 (2026-03-15–2026-05-11). Exact per side **37.92%**; within ±1 sets **81.67%**; MAE **0.891 sets**. Existing winner model: 1,904 fitted matches, 76.30% accuracy on 384 test matches.

### Table Tennis

- **Men’s Singles**: score model fitted on 3,699 matches; tested on 713 (2026-08-21–2026-10-11). Exact per side **22.58%**; within ±1 sets **81.70%**; MAE **0.986 sets**. Existing winner model: 3,699 fitted matches, 61.41% accuracy on 754 test matches.
- **Women’s Singles**: score model fitted on 3,047 matches; tested on 599 (2026-08-22–2026-10-11). Exact per side **24.79%**; within ±1 sets **78.88%**; MAE **0.998 sets**. Existing winner model: 3,047 fitted matches, 65.53% accuracy on 615 test matches.

### Rugby

- **Six Nations**: score model fitted on 225 matches; tested on 48 (2023-03-18–2026-03-14). Exact per side **3.12%**; within ±7 points **58.33%**; MAE **8.754 points**. Existing winner model: 225 fitted matches, 71.11% accuracy on 45 test matches.
- **Rugby World Cup**: score model fitted on 141 matches; tested on 26 (2023-09-24–2023-10-28). Exact per side **1.92%**; within ±7 points **44.23%**; MAE **10.083 points**. Existing winner model: 141 fitted matches, 72.41% accuracy on 29 test matches.
- **The Rugby Championship**: score model fitted on 138 matches; tested on 30 (2023-07-08–2025-10-04). Exact per side **5.00%**; within ±7 points **51.67%**; MAE **8.683 points**. Existing winner model: 138 fitted matches, 64.29% accuracy on 28 test matches.
- **International Tests**: score model fitted on 740 matches; tested on 117 (2025-02-01–2026-10-24). Exact per side **2.99%**; within ±7 points **44.87%**; MAE **11.315 points**. Existing winner model: 740 fitted matches, 70.27% accuracy on 148 test matches.

## Integer live score updates

Timed sports use the actual provider score and remaining scheduled time, combined
with the historical model's scoring rate. The displayed forecast is rounded to
integers and cannot fall below either current score. NHL uses the league's game
day; football/rugby use elapsed clocks, and NBA/WNBA use their period clocks.
Missing/invalid clocks, shootouts and delayed feeds do not create live estimates.
This live conditioning is a rate-based extension of the historical model, not a
separately trained in-game score regressor. Its accuracy must be measured from
fresh observations and is not established by the older pregame test.

Tennis/volleyball use completed sets and compatible historical final-set scores;
partial-set points are not inputs. Match-format metadata is incomplete. Official
WTT live fixtures are still unavailable. Provider scores/clocks can lag. There is
no claim of guaranteed accuracy or instantaneous streaming.

Live estimates never overwrite the original pregame prediction. The first actual
live estimate per game is saved separately and settled only after the provider
confirms completion. Final boards show actual scores without a prediction label.

## Connected APIs

- **NHL:** `https://api.nhle.com/stats/rest/en/` supplies historical statistics; `https://api-web.nhle.com/v1/` supplies schedules, scores and game information. Legacy NHL CSV scores are combined with the maintained official-API history.
- **Football, basketball, tennis, volleyball and rugby:** `https://site.api.espn.com/apis/site/v2/sports/{feed}/{competition}/scoreboard` supplies both collected historical finals and current fixtures/scores. Football uses feed `soccer`. This is the existing public ESPN connection and requires no new API key.
- **Table tennis:** official WTT calendar and archived results under `https://wtt-web-frontdoor-cthahjeqhbh6aqe3.a01.azurefd.net/`, including `/websitearchivedresults/{event_id}/officialresult/officialresult.json`. Historical score evaluation works; a verified live/upcoming WTT schedule is unavailable, so no live WTT fixtures are invented.

One fresh read-only response from each of the seven sport sources was checked successfully during this change. This verifies sampled responses, not complete historical coverage or continuous provider availability.

## Storage and operation

Run `.venv/bin/python goal_prediction.py --all` to train all competitions, or `--sport football --competition eng.1` for one. No new dependency is required. Existing API collectors maintain historical data; the goal worker checks it hourly and attempts today/tomorrow fixture capture once per minute while the server runs. Delayed feeds or downtime can still miss a pregame forecast.

Private immutable artifacts, checksummed input snapshots, reports and test rows are under `data/goals/{sport}/{competition}/releases/{version}/`; `active.json` activates a completed release atomically. `data/goals/evaluation.json` records the all-competition training run. `data/goals/predictions.sqlite3` stores frozen pregame score forecasts and a separate `score_live` table for genuinely observed live forecasts, each with timestamp and model version. Started games without a saved forecast remain unscored; corrected outcomes can settle again, while changed participants/dates or interrupted matches are excluded. Existing backup/recovery includes active score artifacts and this separate ledger.

Checks: `.venv/bin/python test_goal_prediction.py`, `PATH="$PWD/.venv/bin:$PATH" node test_goal_pages.js`, existing sport/backend/page checks, and direct inference plus saved-test metric reproduction for the supported score artifacts. Numerical-library matmul warnings occurred on this Mac; checked predictions and metrics must remain finite. No new prospective accuracy claim is available until genuine pregame forecasts settle.
