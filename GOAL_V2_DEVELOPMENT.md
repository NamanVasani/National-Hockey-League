# NHL goal-model development — November 2, 2026

The probability display is deployed locally and was verified in Safari on live
and upcoming fixtures. The incumbent Ridge point model remains active. The new
shot-quality, matchup and joint-correction models are implemented research
components; none passed every replacement check. Better future accuracy is not
established. This is not a claim that the original accuracy problem is solved.

Evidence directory: `data/operations/goal-v2-20261101T195028Z/`.

Follow-up: [official lineup collection and continuous prospective validation](GOAL_INPUT_VALIDATION.md)
implements the missing collector and independent near-start cohorts. Lineups
remain excluded from model features pending validation; future accuracy remains
unproven. The older pass below is retained as its historical checkpoint.

## Refined diagnosis

`diagnose_goal_model.py` reproduces the active 6,246-match historical test:
96.14% of integer forecasts are 3–2/2–3, and 65.59% of separately rounded means
would be 3–3. The legal Poisson mode converts those rate estimates into a nearby
non-tied score. There is no three-goal ceiling. The squared-residual/rate ratios
are 0.931 for home and 1.006 for away, so this diagnostic does not justify
assuming strong overdispersion and replacing Poisson with negative binomial.
Predicted means naturally vary less than individual game outcomes; that variance
gap alone does not establish underfitting.

The final-score joint model also differs from observed score-pattern frequencies.
In the examined historical test, predicted/observed one-goal margins were
34.74%/39.80%, and two-goal margins were 27.10%/19.45%. These revisited results
motivate exploratory distribution work; they are not an unseen test.

## Live website changes

- NHL forecasts are labelled **most likely**, with the estimated probability of
  the exact score, up to three likely scores, per-team and total-goal model ranges,
  and each team's probability of five or more goals.
- These probabilities are explicitly uncalibrated estimates. An 80% model range
  is not a demonstrated 80% future coverage guarantee.
- Probabilities come from the original saved rates; existing pregame records are
  not rewritten or recomputed using a newer model. The board derives presentation
  fields in memory. Historical accuracy remains based on the original scores.
- Live distributions condition on goals already scored and actual remaining-goal
  rates. Overtime permits exactly one deciding goal. Shootout forecasts remain
  unavailable under the existing clock policy. Missing live shot quality,
  manpower and empty-net context are shown explicitly.
- `nhl_distribution.py` controls integration tails and tests normalization,
  non-tied finals, current-score bounds, high-score support and overtime.
  Excessive computation makes the optional breakdown unavailable; it does not
  clip the underlying predicted score to three goals.

## Shot-quality pipeline

`nhl_shot_quality.py` parses and verifies official completed-game feeds. Of 7,654
requested 2020–21 through October 31, 2026 regular-season games, 7,530 passed and
124 were withheld because their shot-event counts disagreed with the official
shot totals. The rejected IDs are explicit in the collection and aggregation
reports. Missing games are not silently treated as zero xG.

The local archive's early years contain almost exclusively goals. Training uses
complete later shot seasons and removes identical duplicates while rejecting
conflicting records. Distance and angle are oriented using the defending net.
Legacy empty-net/manpower fields are recorded only on goal events, so they are
excluded from the shot model to avoid outcome leakage. Coordinates remain unknown
when direction or location is unavailable.

The first geometry/type model fit 548,920 shots through 2015–16. Its later
2016–17 validation AUC was 0.8123 and 2017–18 test AUC 0.8010. These shot-level
results are not team-score accuracy. A second pipeline updates the shot model
annually from two strictly earlier seasons. Each feature season records its
model hash and training seasons. The initial historical model bootstraps 2020–21
and 2021–22. No MoneyPuck data was imported.

`prior_xg` uses only earlier NHL league days and at least 30 available observations
within the last 35 games. Missing recent observations occupy the window rather
than allowing old observations to masquerade as recent data. Effective prior-xG
coverage was 100% in each evaluated 2022–23 through 2025–26 season despite the
withheld source games.

## Implemented model experiments

`nhl_matchup_model.py` implements regularized team attack/defence effects, venue,
form, rest, workload, goalie save rates and league context, with three-year windows
and a 180-day weight half-life. It evaluates final-count and regulation/overtime
variants at two regularization strengths. xG-enriched variants include the
incumbent Ridge architecture and Poisson regression for controlled comparisons.
Calendar-week paired intervals adjust for the candidate family.

In 3,906 earlier validation games, annual forward-xG Ridge achieved 6.912% exact
scores versus 6.861% for the incumbent and improved MAE from 1.41628 to 1.41411.
Joint log loss worsened from 3.69631 to 3.70080, and five-plus Brier worsened from
0.165269 to 0.165793. The improvement is insufficient for promotion.

`nhl_joint_calibration.py` learns bounded adjustments to score patterns using
out-of-fold forecasts from three earlier seasons. It preserves unbounded score
support and controls omitted integration mass. Earlier validation exact accuracy
rose from 6.861% to 7.143%, and joint log loss improved to 3.68463. MAE and five-plus
Brier worsened, so this model also stays staged. Its 3–2/2–3 frequency increased
from 95.21% to 99.36% on that cohort: less repetition is not a reliable measure of
better prediction. The later test was evaluated after the validation decision;
it was not used to override that decision.

All historical periods here have been examined previously. New candidates need a
separate frozen prospective protocol. The existing 200-match Ridge/baseline trial
is preserved and is not repurposed after seeing results.

## Verification and remaining work

The final targeted run passed 57 backend tests. An earlier complete pass covered
29 regression scripts; the newly added joint-calibration suite also passed. All
14 goal page combinations, shared page checks, Python compilation, JavaScript
syntax and whitespace checks passed. The isolated 512-request/16-client HTTP check
had zero failures and 14.1 ms p95. This does not establish public hosting capacity.

All 643 pregame records, 389 first-live records and 81 revisions captured before
deployment retained their original payloads, starts and capture times. The active
point-model manifest stayed `1b443d0c364545bfb69211ba83baa77d`. The post-restart
local health/backup probe was healthy. Safari's live and upcoming forecast text
was verified, with a header screenshot; a later card screenshot attempt hit
`noWindowsAvailable`. No browser windows or tabs were closed.

Remaining: verified starter scenarios, timestamped roster availability, separate
near-start forecast cohorts, richer shot context, prospective probability
calibration and evidence of improved future accuracy. Commercial data-use scope
was requested but not supplied; do not infer third-party commercial rights.
Real public deployment and physical mobile testing are outside this local pass.
