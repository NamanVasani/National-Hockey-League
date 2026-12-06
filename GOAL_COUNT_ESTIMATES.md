# Goal-count estimates and current inputs — November 2, 2026

The site now presents the current closest goal-count estimate as the main score,
using whole numbers only. Decimal goal averages are no longer rendered on the
forecast cards; fractional rates remain internal model inputs. It also retains
the most-likely exact final and its estimated probability. Ridge weights, existing
saved picks and frozen trials are unchanged. This is a decision-rule and
input-freshness repair, not a claim that a new machine-learning model has passed
the replacement gate.

## Confirmed causes

Tonight's four saved picks were captured on November 1 using results through
October 30. The old board kept showing those fixed tracking picks even after a
new approved daily release existed. The current estimate now uses the latest
approved release and reports its data cutoff and computation time. The original
pick remains visible and continues to determine the original performance record.

The exact-score mode was 3–2 or 2–3 in 95.21% of the earlier validation games.
That pattern was real. It is largely a consequence of the chosen point decision,
not a three-goal cap: projecting averages such as 3.87 and 2.63 can still give a
3–2 joint Poisson mode. Matching the spread of actual scores by randomizing point
predictions would not establish accuracy.

`nhl_goal_decisions.py` now computes legal non-tied decisions for explicitly named
objectives using the existing full score grid. The displayed closest goal-count
estimate minimizes expected absolute error under that model. The most-likely
exact final maximizes estimated exact-score probability. Neither changes the
underlying rates or probabilities. No maximum of three goals is imposed.

## Historical evidence and tradeoff

On 3,906 earlier validation games, the closest-count decision reduced goal MAE
from 1.41628 to 1.39644 per team and RMSE from 1.83546 to 1.78422. The share of
3–2/2–3 predictions fell from 95.21% to 42.70%. Exact full-score hits fell from
6.861% to 6.016%; this is not an improvement in every metric.

On the later 1,312-game historical period, MAE fell from 1.42759 to 1.41006 and
exact-score hits fell from 7.088% to 6.631%. That period had already been inspected;
it is not a fresh blind test. The descriptive seven-day-block MAE gain interval
includes zero for this later period. Earlier-validation intervals are positive
for the absolute-error decision, but do not adjust for every prior research
iteration. Future goal error and probability calibration are unproved.

The alternative squared-error decision was also evaluated and is not the new
closest-count view. The code records all three decisions, their metrics and
uncertainty rather than selecting a different objective after a favorable result.

## Additional feature work

The follow-up extracted goalie-present shot-quality residuals and prior 5-on-5 xG
and unblocked attempts from all 7,530 already-verified cached official games.
Previously withheld feeds with incomplete shot coverage remain withheld.
Empty-net attempts are not credited against any goalie. Official single-shooter
codes with zero skaters are retained as non-5-on-5 situations after goalie and
roster checks. An initial overly narrow parser and its results are preserved in
`data/research/nhl_goalie_quality`; the corrected study is `nhl_goalie_quality_v2`.

The ten-variant nested study still selected Ridge. The strongest anchored blend
had slightly better probability losses and exact hits but worse goal MAE, with
an exact-score gain interval spanning zero. No replacement was activated.

A separate residual study learned regularized corrections to strictly earlier
out-of-fold Ridge forecasts, using only available starter/quality inputs and
falling back to Ridge when fewer than 100 supported correction examples existed.
Neither correction cleared all existing guards. The first run caught a NumPy
integer report-serialization error; it is preserved separately, fixed and covered
by a regression test in the completed `nhl_residual_v2` study.

These quality residuals use the internal geometry/type shot model. They are not
an external established goalie GSAx measure. The 5-on-5 features are per game,
not per 60 minutes: strength-specific exposure minutes are not available here.
A richer shot model using manpower, prior-event movement and rebound context,
plus dated skater availability, remains a research direction rather than a
guaranteed fix. Retrospective starters remain conditional research inputs.

## Runtime and verification

The v14 display update passed all 14 goal-page rendering combinations and the
authenticated-page/API check. Tests assert that every main score is a whole
number, that the new count estimate is used, and that fractional count inputs
fall back to a legal integer score. The served v14 JavaScript matched the tested
file; health/readiness passed. Evidence: `whole-goals-v14.json` in the operations
directory below. Safari was brought to its existing NHL page, but the refresh
attempt encountered a ScreenCaptureKit/browser-host failure. A final visual
refresh could not be verified; no tabs or windows were closed by this task.

Current estimates are restricted to fresh, eligible, verified future fixtures.
Inference completing after the start is discarded. Missing models/inputs keep
the saved tracking pick with a visible current-estimate error. Delayed feeds
withhold estimates. Original tracking payloads are never rewritten by this path.
Live projected averages use the current score plus remaining-goal estimates.

The actual November 2 NHL fixture path was checked: all four current estimates
use results through November 1. Colorado at Chicago produces projected averages
of 3.87–2.63, closest goal counts of 4–2, and a most-likely exact final of 3–2
(Colorado–Chicago order). Three other games can still legitimately show 3–2/2–3.

All 678 pregame, 402 first-live and 81 revision payloads, capture times and starts
checked across deployment were preserved. The active Ridge manifest, starter
artifact/report and probability protocol checksums remained unchanged. The
JavaScript served at port 8000 matched the tested v13 source.

Validation passed 72 goal/research tests plus four operational/input checks,
14 goal-page rendering combinations, Python compilation and whitespace checks.
The runtime decision helper independently reproduced the historical MAE results.
A private backup passed recovery verification before deployment. Remote CI and
physical mobile checks were not run. I did not close Safari windows or tabs;
computer control later timed out, preventing a final visual reload check.

## Evidence

- `data/research/nhl_decisions/results.json` and `uncertainty.json`
- `data/research/nhl_goalie_quality_v2/results.json`
- `data/research/nhl_residual_v2/results.json`
- `data/operations/current-goals-20261102/runtime-verification.json`
- `data/operations/current-goals-20261102/verification.json`

The next accuracy claim requires a declared primary objective and a fresh
prospective review. Existing exact-score, probability and starter trials have not
been reset or redefined. The first saved whole-goal estimate now has separate
performance tracking, described in `GOAL_PERFORMANCE_ACCURACY.md`; it does not
rewrite the original first-capture score record. Proven calibration and a matched market-odds
benchmark still require the missing future observations and real timestamped odds.
