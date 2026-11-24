# Strict NHL exact-score pipeline — November 3, 2026

See [NHL_EXACT_HARDENING.md](NHL_EXACT_HARDENING.md). Persistent telemetry recovery,
critical-input gates, player feature ingestion and a correlated regulation/OT/SO
candidate are implemented. The nested 3,845-game validation produced 6.788% exact
hits versus 6.892% for the existing control, with worse goal MAE and joint loss.
The candidate is rejected, not activated. New NHL goal forecasts are withheld
until telemetry, feature coverage and model qualification all pass. The separate
winner engine is unchanged. Earlier score records and frozen trials are preserved;
the new exact policy uses a distinct immutable cohort.

The executed dry-fire covers 15 upcoming fixtures, all blocked with explicit
reasons. Historical backfill reports are retrospective, never reconstructed
pregame evidence. The overnight gap affecting games 2026020232–235 is persisted.
Source reports, model inputs, validation, tests and backup evidence are in
`data/operations/exact-hardening-20261103/`.

# NHL current inputs and closest goal-count estimates — November 2, 2026

Goal Performance now has overall and daily correct/wrong/pending totals and
accuracy. The NHL module now shows only current whole-goal estimates from the
November 2 NHL game day (November 3 starts in India), captured before start and
graded separately. Earlier exact-score/live results remain archived and are not
included in this page or its totals. The updated
summary was verified in Safari. See [GOAL_PERFORMANCE_ACCURACY.md](GOAL_PERFORMANCE_ACCURACY.md).

The live board now highlights the closest goal-count estimate as a whole-number
score and separately labels the most-likely exact final. Decimal goal averages
are not rendered on forecast cards. It uses the latest approved data while
preserving the first saved tracking pick. The closest-count decision reduced
historical average goal error but reduced exact-score hits; it is explicitly
labelled and does not change existing performance records or trial rules.
Additional goalie-quality, 5-on-5 and cross-fitted residual studies did not qualify
a replacement for Ridge. See [GOAL_COUNT_ESTIMATES.md](GOAL_COUNT_ESTIMATES.md).

# NHL goal quality guard activated — November 1, 2026

Latest local update: the goalie starter-aware candidate is trained and collecting separate research forecasts; it failed earlier validation and has not replaced Ridge. See [GOAL_STARTER_MODEL.md](GOAL_STARTER_MODEL.md). Official lineup capture and prospective probability validation also run continuously; proven future accuracy remains unfinished.

The subsequent [accuracy-plateau study](data/research/nhl_plateau_final/README.md)
implements nested season validation, contextual ablations, XGBoost/LightGBM,
chronological rate blends and win-probability/odds scoring. No variant cleared
the existing replacement hurdle. The strongest small anchored blend remains a
research lead; no real market benchmark is claimed without timestamped odds.

Current November 2 local activation and remaining external work are recorded in [GOAL_COMPLETION.md](GOAL_COMPLETION.md). Earlier dated entries below describe their own checkpoints.

See `GOAL_SCORE_QUALITY.md`. An isolated nine-configuration comparison across
three earlier seasons and a later full season did not establish a replacement
meeting the declared criteria. The existing Ridge predictions were retained.
The NHL fitting path now compares candidates with the refitted incumbent on
earlier validation matches and rejects regressions in exact-score accuracy,
integer score MAE, Poisson deviance and five-plus goal Brier error. Later test
outcomes do not choose the model. This is a validation safeguard, not an accuracy
improvement claim.

Active guarded release: `e7ed5619310644a9b58f68f1c3da2736`. All 6,247 saved
historical score predictions exactly match the previous release. All 1,061
existing goal-forecast/revision payloads, capture times and starts checked across
activation are unchanged. The local service reached healthy readiness. Forty-one
goal/research tests, daily/operational/request/capacity/sports checks and 14 goal
DOM combinations passed. The research regression tests were added to CI; remote
CI remains unrun. A fresh private backup passed restore verification.

# Broad project review and two reliability fixes — November 1, 2026

See `PROJECT_REVIEW_2026-11-01.md` and the private machine-readable evidence in
`data/evaluations/project_review_20261101.json`. Goal capture now continues after
refresh failures, retaining the NHL error for readiness; unreadable active score
artifacts can rebuild as new validated releases. Regression tests reproduced both
failures before the fix. All 35 goal tests pass. The local service was restarted
and reached healthy readiness; all 1,258 original prediction/revision rows checked
were unchanged. A fresh private backup passed restore verification.

The broader review passed 13 Python and 10 JavaScript scripts, 61 active sports/goal
artifact integrity checks, three SQLite quick checks and a 512-request isolated HTTP
check. Fresh official responses verified 226 completed NHL outcomes and all nine
upcoming winner/goal forecasts across today and tomorrow. No replacement prediction
model was activated by this repair and no accuracy improvement is claimed.

Remaining priorities include relevant per-sport input coverage, verified pregame
and live context, historical data changes, rolling goal-model evaluation and quality
gates, non-NHL monitoring, capture delays during slow training, scheduled/off-device
backups, account recovery and actual public/device validation. Repeated 3–2 modes
alone do not establish missing high-score probability or justify wider distributions.

# Remaining goal audit safeguards deployed — October 28, 2026

The five follow-up gaps now have safeguards: verified set formats, explicitly
pooled/per-model results, backups covering every ledger-referenced release,
live-snapshot cache invalidation and separate pregame/live model attribution.
See `GOAL_REMAINING_FIXES.md`. ATP/WTA score forecasts are withheld because the
stored histories lack verified format metadata; the provider period-count field
is demonstrably insufficient. Tennis restoration requires a verified data source.

The local port-8000 service passed health/readiness. All 242 pregame and 90
first-live payloads, capture times and scheduled starts from the pre-change
snapshot remain unchanged. Validation: 88 backend tests, 14 goal-page checks,
operational/daily checks and actual backup/restore verification of all 19
ledger-referenced releases. Active NHL release:
`5572dd784d0d4ac886fb8d8180a24155`, with unchanged 7.31% historical exact-match
accuracy; the learned-live candidate remains disabled. No fresh blind accuracy
trial was run.

# Six goal correctness fixes deployed — October 28, 2026

Resolved the six requested audit findings: consistent NHL league days, correctly
conditioned live scores, suppression of excluded pregame picks, registered and
monitored goal-worker retries, write-lock deadline checks and suppression of
football forecasts when added time is unknown. See `GOAL_SIX_FIXES.md`.

The restarted port-8000 service passed health/readiness with no reported issues.
All 239 existing pregame and 88 first-live forecast payloads, starts and capture
times match the pre-change backup. The corrected NHL ridge release
`0fb7017512974af48bf222e8d8b370a9` uses `nhl_league_day_score_35_v3`; other
competitions retain their existing UTC policies. Its 6,239-game chronological
check has 7.31% exact-match accuracy, which remains limited and is not a controlled
before/after improvement claim. Tests: 27 goal tests, 54 existing backend tests,
operational/daily checks, 14 goal-page checks and shared NHL/sport page checks.

# Goal ceiling check — October 28, 2026 (IST)

Confirmed that three goals is not a score limit. Independent NHL retraining on
the available history reproduced the original predictions and was activated as a
new immutable release. There is no claimed accuracy improvement: most point
forecasts remain 2–3, 224 historical predicted team scores were four, and actual
test scores reached 11. The decoder permits larger values when rates support
them. Added an end-to-end high-score training check, explicit six/nine-goal decoder
checks and a page note that actual scores can exceed or fall below an estimate.
All 20 goal tests and 14 goal-page checks pass. Existing frozen NHL forecast
payloads, scheduled starts and capture times were verified unchanged. Private
retraining evidence is in the run directory recorded by
`data/operations/goal-range-current.json`.

# Pregame score forecasts activated — October 27, 2026

The local service on port 8000 now uses the corrected score policy: 30–35 prior
matches per participant, 70 historical features, verified shootout targets and
legal non-tied NHL final scores. The NHL Poisson model fits 29,806 supported games;
its 6,215-game chronological check achieved 7.21% exact full-match accuracy. The
experimental remaining-goal model failed its validation comparison and stays off.

All 11 games on the October 27 NHL league day have frozen pregame predictions,
captured at approximately 14:01 UTC before scheduled starts. The first starts at
23:00 UTC (04:30 IST October 28). Upcoming cards display the original saved time;
Goal Performance's Before the match record compares those same picks to finals.
Models and hourly refreshes do not rewrite these supported pregame forecasts.

Twenty-one competitions support the new history requirement; ten do not yet have
enough participant history. Their older score releases are not served. Winner
models remain separate. Original ledger inputs for 124 started/settled/live
records were verified unchanged; 77 unstarted legacy replacements retain archived
originals. Four rescheduled tennis picks were restored after the final audit, and
regression tests now protect both the original and current scheduled start times.

Checks: 19 goal tests, 54 existing backend tests, 14 goal-page checks, shared NHL
and sport-page checks, all 21 artifact checksums/test-metric reproductions, local
health/readiness and the served timestamp script. The NHL goal board was inspected
in Safari. A frozen snapshot and deployment evidence are in
`data/operations/goal-repair-20261027T110949Z/`; the snapshot's forecast hashes were
rechecked after deployment. Exact-score accuracy is limited and today's outcomes
are still pending. See `GOAL_PREDICTION.md` for methodology and unavailable inputs.

# Goal modules aligned with the existing match UI — October 27, 2026

Goal prediction now reuses the Match Predictions scoreboard layout: existing team
badges, full participant names, Away/Home labels, local match date/time with time
zone, current score and a separate integer predicted final score. It includes the
same date navigation, auto-update status and live/upcoming/final counts.

Goal performance reuses the existing daily score counters and prediction ledger.
Date filtering uses NHL game days in New York and UTC for other sports. Every
selected day's saved records include team badges/names, start date/time, predicted
and actual scores, and Correct/Missed/Pending/Not scored labels. Correct matches
require both final scores to match exactly. Pregame and first live forecasts have
separate record selectors. Historical evaluation is collapsed below the daily
results. Existing predictions, accounts and model artifacts are preserved.

Checks passed for all 14 goal module/sport DOM combinations, 12 goal backend
checks, 54 existing sport checks and 63 existing module page combinations. Real
saved NHL, football and tennis records were inspected for timestamp/result
metadata. Native Safari interaction was blocked by concurrent user activity; the
isolated in-app browser was unavailable, so rendered visual QA remains unverified.

# Integer score predictions on real fixtures — October 26, 2026

Replaced the goal module's manual matchup form and decimal/range display with an
actual-fixture board. It prioritizes in-progress games, shows one integer score
per side and polls every 15 seconds while visible. Timed sports condition the
historical scoring rate on the official score and clock; set sports use current
completed sets and compatible historical finals. This is a live conditioning
baseline, not a separately trained in-game score regressor. Live accuracy is
unestablished and tracked independently in `score_live`. Final outcomes are never
counted as forecasts. Delayed feeds, invalid clocks and unavailable WTT live
fixtures do not produce invented live predictions. Existing pregame picks remain
preserved. See `GOAL_PREDICTION.md` for model and source limitations.

# Goal / point prediction modules — October 26, 2026

Added `/goal-prediction` and `/goal-performance` for all seven existing sports and
31 competitions, with separate regression artifacts and a separate frozen score
ledger. Existing NHL/non-NHL winner models and winner picks were preserved.
Training uses historical CSV/API results; the existing API collectors feed hourly
score-model refreshes, and a dedicated worker attempts today/tomorrow capture.
Tennis, volleyball and WTT predict sets, because rally points are unavailable.

All 31 score models were trained and tested chronologically. NHL: 21.52% exact
per-side accuracy, 59.47% within ±1 goal, 1.398 goals MAE on 6,318 later games.
25/31 competitions exceeded 60% within their predeclared tolerance; none reached
60% exact per-side accuracy. NHL, NBA and all four rugby competitions missed the
tolerance target. This is historical evaluation, not evidence of future accuracy.
See `GOAL_PREDICTION.md` for all competitions, winner-model samples and APIs.

Sixty backend tests, 14 new score-page DOM checks, the existing 63 page combinations,
legacy pipeline/daily/model/security checks and backup/recovery checks passed.
All 31 actual score artifacts passed integrity, real inference and stored-test
metric reproduction. Fresh read-only responses from NHL, ESPN and WTT verified one
source response per sport. The supervised local service was restarted; health and
readiness passed. Native browser interaction was not established. Numerical-library
matmul warnings occurred, with finite checked predictions and metrics.

# Football 65% target study — October 25, 2026

The requested greater-than-65% accuracy across every football competition was not
achieved. An isolated ESPN history expansion added 40,078 records, bringing the
research copy to 50,049 across all 18 competitions. Twenty configurations per
competition covered richer scoring/venue form, logistic/tree models, team goal-count
models, declared blends and pooled club/national history. Selection used earlier
validation winner accuracy with log loss breaking ties; later test outcomes did not
select models. All eligible matches and draws stayed included.

Two research selections exceeded the 65% historical point target: European Qualifiers
65.87% on 208 matches and World Cup Europe Qualifiers 69.61% on 204. Neither descriptive
95% interval remained entirely above 65%. Other competitions remained below target.
The expanded periods differ from production evaluation; incumbent comparisons use
the same expanded cohort. No active release or source saved pick was rewritten.
These are revisited historical results, not fresh future accuracy evidence.

All 57 research/backend checks, Python syntax and whitespace checks passed. Lossless
compression reduced the reusable provider cache from 507.4 MB to 38.6 MB. No dependency,
paid source or NHL change was added. See `FOOTBALL_ACCURACY_STUDY.md` and the private
`data/evaluations/football_accuracy_study.json` for every competition and limitations.

# Non-NHL accuracy follow-up — October 25, 2026

Compared two baseline blends in isolated copies of all 30 releases. Seven improved
forward-validation log loss, but an additional winner-accuracy check found that four
reduced validation winner accuracy. Restored those four incumbents (World Cup,
Bundesliga, Rugby Championship and international rugby tests); their immutable trial
releases remain available for inspection. Champions League, NBA and WNBA retain blends
that improved both earlier validation measures. The new promotion guard requires
matched forward-validation winner accuracy and refuses a decrease, independently of
probability loss. Later historical test results did not choose the retained releases.
Their historical effects are mixed; fresh accuracy improvement remains unproven.

Blend fitting now preserves the original outcome labels and aligns rare/missing
classes; scikit-learn voting's internal label encoding would otherwise corrupt Elo's
draw frequency. Regression checks cover this and the accuracy promotion guard.
All 52 backend tests, 54 sport/page checks, motion/video controls and all 30 real-model
checksum, snapshot, inference and action checks passed. All 685 original frozen picks
and capture timestamps are unchanged. Non-NHL releases/history and SQLite were backed
up before promotion under `data/operations/non_nhl_followup_20261025/`. The final
server health/readiness check passed at 16:39 UTC with the accuracy guard active.

Animation: HeyGen again returned nonretryable 402 (monthly free allowance exhausted).
A new free 1024×576, 5.9-second LTX Fast basketball clip failed visual review: floating
ball, no completed dunk, synthetic scene and lettering. It was not installed. LTX-2.5
refused a separate attempt (170s GPU requested, 61s quota remaining). No purchase,
subscription or account change occurred. The four requested films remain pending.
Safari opened the basketball dashboard and its pause/play labels responded; continuous
native playback was not established. Fresh ESPN tennis samples still omitted surfaces;
the capped volleyball sample had no missing eligible final compared with stored history.
These limited samples do not establish provider completeness. NHL was excluded.

# Non-NHL follow-up review — October 25, 2026

Reviewed all 30 non-NHL releases; see `NON_NHL_REVIEW.md` for every competition,
the remaining evidence gaps and animation status. Fixed fixture date/participant
matching across coverage, performance and archives; stale-final settlement;
fresh corrected-result reconciliation; unverified tennis retirement labels;
cancellation corrections in historical refresh; and capped-year daily reconciliation.
Frozen probabilities and existing model releases were preserved. Full historical
provider backfills and replacement model training were not performed.

The repeatable offline `check_sports.py` passed all 30 model checksums, immutable
inputs, cohort counts, real predictions, served-feature reproduction and 120
status/archive/history/performance actions using a read-only ledger. Fifty backend
tests, 54 sport/page DOM combinations, illustrated-motion and video-control checks,
Python syntax and diff checks passed. Nine model tests have worse probability error
than at least one baseline; 14 contain fewer than 100 matches. These inspected tests
must not select replacement models. Numerical-library warnings appeared during
synthetic training tests; checked outputs remained finite and all assertions passed.

The supervised port-8000 service restarted, and the health/readiness probe passed
at 08:42 UTC. Football retains its installed video; basketball, tennis, volleyball
and rugby retain their existing illustrated motion scenes. No new generation or
payment was attempted. Native browser playback and fresh provider completeness
were not checked in this follow-up. NHL was excluded from this review.

# Non-NHL model and module repairs — October 24, 2026

Applied the audited non-NHL data and release fixes. NHL models/data and the shared
NHL model-selection implementation were not changed by this work. Backups and original
active input snapshots were saved before repair. Saved pregame predictions were not
rewritten. Tennis now reconciles daily snapshots and observed completed fixtures;
the prior ATP/WTA gap is repaired through October 23. Walkovers and the three verified
cancelled 2019 Rugby World Cup fixtures no longer update playing strength. Full NBA/WNBA
phase backfill identified 211/44 preseason games, excluded from the supported cohort.

Thirty non-NHL models passed forward validation: the original 28 plus WTT men's and
women's singles. Selection uses three expanding time periods, prior/Elo baselines and
an incumbent configuration refitted on the same corrected cohort. Final test outcomes
do not select or promote. Twenty-four releases use the additional decayed-strength,
scoring, workload, experience and available verified-surface inputs; six retain incumbent
feature sets after the new feature trial failed to improve validation. Compatible football
club/national and Rugby Union competitions share strength context without same-day or
future-result leakage. Release locks, atomic promotion records, previous-release pointers
and checksummed input snapshots protect model activation and reproduction.
Temperature-calibration trials use earlier out-of-fold observations and a later
forward-validation comparison; they do not use the final test to select or promote.
Calibration is retained only when the forward trial improves probability error.

Official WTT full archives supplied 3,700 men's and 3,047 women's results from 46 adult
events in 2026, with zero archive failures/rejected records in that checked sample.
Brotli 1.2.1 is required to decode the official public calendar and archives. No signup,
API key or paid source was used. History, archives, player records and manual model
estimates work; live/upcoming fixtures and automatic frozen table-tennis picks remain
unavailable, explicitly labelled. All additional feature sources, including lineups and
complete tennis surface metadata, are not yet available; unknown fields are never guessed.

Performance reporting now includes sample uncertainty, release/phase/confidence slices,
draw outcomes and baseline comparisons only where captured before play. No historical
baseline predictions are invented. Actual fresh LIVE states are collected once per minute
and reconciled after completion for future research; no in-game model is activated yet.

Checks: 43 backend tests, 54 sport/module DOM combinations, video-player controls, all
30 real model checksums/input snapshots and 120 WSGI status/archive/performance/manual
inference routes passed. Syntax and diff checks passed. Package compatibility passed
after patching certifi, Pillow, setuptools and the compatible installed Streamlit version.
The dependency scan found zero advisories across 56 installed packages after updates. Native browser playback remains unverified because the
computer-use connection was unavailable. No prospective accuracy improvement is claimed. Sport selection now survives email/social
sign-in through a validated local return path; external redirect targets are rejected.
Overnight live observations are revisited even when no pregame pick existed.
Concurrent context refreshes retain signatures of the actual input bytes used.

# Dashboard cinematics — October 24, 2026

Always-on follow-up: the local service configuration now includes a login agent
running `caffeinate -s`, alongside server crash recovery and the minute health probe.
It prevents sleep on AC power while allowing the display to sleep. Collection still
requires a logged-in Mac, power and network access; it does not survive shutdown,
logout or lid closure. Animation generation remains a separate unresolved task.

Free-only follow-up: public official Wan2.1 failed to start, and LTX-2.5 refused
the requested GPU duration under its free limit. LTX Video Fast produced two
1024 × 576, 5.9-second basketball candidates; both were rejected for branding
and synthetic appearance. Tennis, volleyball and rugby attempts returned terminal
errors without clips. No new pair was installed and no payment or paid trial was
used. Private attempt records retain the event IDs and results. Completion time
remains uncertain while a usable free generation path is unavailable.

Follow-up: the approved football clip now has a local ball-only trajectory repair.
The original run-up and kick remain; the ball enters below the crossbar at 5.25
seconds and drops inside the net. Thirty decoded frames and goal-clearance checks
passed. The original athlete/camera/scene were compared outside the ball repair,
and the previous clip is backed up privately. Versioned video URLs prevent the old
finish from remaining cached. No replacement scene was generated or purchased.

Animation work resumed at the user's explicit request. A six-second football tracking
shot was generated with HeyGen Video 1 and reviewed at nine timestamps. The generator
returned 1344 × 768 despite a 2K request. The dashboard copy is a verified six-second
3840 × 2160 upscale with the export's blank opening removed; it is not native 4K.
Only football has a completed video/poster pair. Basketball generation was refused
with nonretryable 402 insufficient_credit, and tennis, beach volleyball and rugby were
not submitted after that quota failure. No account, subscription or payment changed.

The shared player activates only completed video/poster pairs on their own dashboards,
supports native/menu controls, respects reduced motion and pauses offscreen/background
playback. Missing pairs retain existing scenes. Explicit local/Caddy asset routes preserve
MP4 byte ranges. The other four renders still require usable free generation access
and successful visual review under the user's ₹0 budget.
The 26 sports regressions, 54 sport/module DOM combinations, video control checks,
NHL module DOM checks and isolated security suite passed. The supervised server restarted;
health/readiness and live MP4 HTTP 206 byte-range verification passed. Native media tools
verified the export and final frames. Real-browser playback was not checked because the
computer-use connection could not start. A no-signup WTT event catalogue was verified,
but its sampled match-schedule response was empty, so table tennis was not activated.

# Local reliability fixes — October 23, 2026

Backfill now validates each cached game before reuse. Empty or invalid caches fall back
to a verified research cache or a fresh official download, and replacements are atomic.
A failed download leaves the game explicitly pending and preserves its existing file.
Data-quality reporting now flags nonnumeric, nonfinite and fractional goalie IDs,
reports missingness increases even when an entire feature disappears, and emits JSON
nulls for unavailable recent means. Duplicate game IDs remain visible as identity flags
without crashing the report or modifying source history.

Regression checks cover these failures, cache recovery and an offline retry. All 1,156
existing backfill game files passed identity, final-label and state validation. The eight
NHL Python regression suites and four NHL browser-script suites passed. A fresh official
end-to-end check passed across nine pages, 25 game days, all 32 teams and 165 completed
outcomes, with the active pick ledger unchanged. The supervised local server restarted
successfully and its health/readiness probe passed. Historical backfill, live team-strength
evaluation and prospective accuracy evidence remain incomplete.

# NHL prediction coverage — October 22 game day, verified October 23 IST

NHL work only. All 12 official October 22 regular-season games have saved pregame
picks. Future and warmup states are eligible; already-started fixtures cannot be
recorded as genuine pregame picks. Per-game prediction failures retry without blocking
other games. Missing provider dates raise errors rather than implying no fixtures.
Pending daily learning and unavailable prior results no longer block picks from the last
verified model. The predictions page shows coverage, missing IDs and the model data
cutoff; game cards and schedule cards link to NHL.com. The server must stay running
with network access; no absolute no-miss guarantee is possible during outages.

A checksum-verified backup preceded the update. Thirteen new completed games were
learned, preserving all history and existing picks. Active history now contains 30,387
completed games through October 21; 19,248 meet the model's training requirements.
Earlier validation still selects logistic C=1.0 over the seven individual models,
120 ensembles and prior baseline. The revisited 1,309-game 2025–26 check is 54.55%
accuracy, log loss 0.68998. Inference uses ten-game team form and last-known goalie
history, season win rate, rest and Elo. Confirmed goalies, injuries and lineups remain
unavailable inputs; no unsupported replacements or accuracy claims were added.

Pipeline, daily-cycle, live-operations, model-validation, request-quality, capacity,
security and NHL DOM checks passed. Live official schedule IDs matched all 12 returned
prediction-route games, with no missing saved picks and no change to frozen records.
The updated local server was started on port 8000 and its HTTP health check passed.
Follow-up: Safari checks now cover all nine NHL modules, real matchup submission, team
search, next-day schedule navigation, today's 12/12 saved picks and October 21's honest
unscored records with actual final scores. Completed games without a pregame snapshot
never receive a new retrospective pick. The database rechecks scheduled start times
after acquiring its write lock; delayed inserts are excluded and late refreshes preserve
the original pick. Missing-pick notices distinguish retryable upcoming games from games
that already started. Private evaluation now respects explicit ledger exclusions.

The worker captures today and tomorrow before result downloads. All 12 October 22 and
both October 23 fixtures have saved pregame records; future-day picks remain private.
The repeatable `check_nhl.py` check verified all 153 current-season completed training
winner labels against the official registry, every played day's schedule/live boards,
prediction boards within the ledger window, archive final scores, all 32 team records,
all module routes and valid matchup probabilities. The isolated check preserved active
picks. Model & data now supplies the actual test-game count and baseline accuracy. The
private evidence is `data/evaluations/nhl_live_check.json`. No public deployment or
future accuracy guarantee is implied by these checks.

Live auditing exposed provider disconnects/timeouts. All NHL consumers now receive the
normal retryable feed error for interrupted HTTP responses, and custom matchups retain
verified-model access with a data warning if prior-result checks fail. The audit retries
only transport failures, at most twice per request; data mismatches and missing picks
remain failures. Connection-interruption, lock/deadline, exclusion and matchup-outage
regressions pass alongside the existing NHL and account suites.

# Multi-sport integration — October 18, 2026

New sport pages default to Automatic competition selection. Live matches take priority,
then actual upcoming fixtures verified against provider calendars. The check includes
matches that started before UTC midnight, rejects delayed feeds, refreshes in the
background, and preserves manual competition choices across modules. A finished
competition can roll over to the next one without a manually maintained schedule.
If no fixture can be verified, the page explicitly shows recent results. NHL's nine
rendered pages are byte-for-byte unchanged by this automatic-default change.

Six sports are connected at http://127.0.0.1:8000: NHL (the default), Football,
Basketball, Tennis, Volleyball and Rugby. Table Tennis has the shared pages and theme
but remains explicitly unavailable until a reliable match feed and enough historical
results are connected. Cricket is excluded. Animation work was stopped at the user's request.

The 26 new connected competition models cover 16 football competitions (including FIFA
World Cup, FIFA Club World Cup, Champions League and international qualifiers), NBA/WNBA,
ATP/WTA singles, NCAA women's/men's volleyball, and four Rugby Union competitions.
International Tests uses verified provider slug 289234; slug 282 was rejected after
validation showed it contains Olympic sevens. Every configured provider league name/slug
was checked against its public scoreboard metadata.

NHL and every connected competition compare seven individual configurations and all
120 equal-weight combinations, plus a constant prior fallback. Earlier validation log
loss selects the model before later test evaluation. NHL selected logistic regression
C=1.0. Model & data shows the selected model, features, cutoff, historical metrics and
every evaluated configuration. Historical performance is not prospective accuracy.
The new sports use Elo, recent form, scoring margin, rest and home advantage; individual
sports use symmetric predictions. They do not include confirmed lineups, injuries or
surface-specific tennis features. The separate NHL in-game model remains; new sports
provide pregame estimates and changing live scores without invented in-game probabilities.

All nine live HTTP module routes passed for NHL, Premier League/World Cup/Club World Cup/Champions League, NBA/WNBA,
ATP/WTA, both volleyball competitions and all four rugby competitions. Checks covered
authentication, prediction probabilities, archived results, participant records, scores,
logos and saved-pick access. DOM checks exercise 54 new sport/module combinations,
model comparison rendering, football draws and excluded-result labels. Retired matches
without a winner and invalid draws in sports that cannot draw are excluded from training
and accuracy. Football targets 90-minute outcomes. Equal-time features do not use each
other's results; later test outcomes cannot change model selection.

New sports have isolated namespaces, checksum-verified atomic model releases and their
own frozen-pick database. Prediction write transactions commit before the next model
calculation. The backup command now includes active sports releases, history and the
sports ledger, verifies model/file checksums and SQLite integrity, and verifies recovery
in a scratch directory. A real private backup and recovery check passed on October 18.
Original NHL accounts and saved picks were preserved.

Browser visual E2E remains blocked: the Computer Use service reports a Sky native pipe
startup failure and has no available browser. HTTP and DOM checks are not a browser E2E
pass. WTT's older endpoint returned sample events; current result requests timed out or
returned unusable responses. No substitute games or probabilities were fabricated.
Public provider coverage may be incomplete. Public deployment/load and future prediction
accuracy remain unverified. See README for refresh and backup commands.

---

# Project status and launch path

## Match capacity and October 13 picks — October 14, 2026

The October 13 pregame ledger finished 9/16 correct (56.25%). Seven misses had estimated
winner probabilities of only 51–62%. Original frozen picks remain intact. A season-carry
Elo trial, selected on earlier validation loss across three chronological folds, scored
58.12% versus the reference 58.24% on 3930 games and was not promoted. Details are private
under `data/evaluations/oct13_postmortem.json` and `seasonal_trial.json`.

Capacity fixes initialize the SQLite schema once by version and use WAL, validate sessions
once per request, count authenticated users separately when they share an IP, admit 20000
viewer identities within bounded rate tracking, coalesce match feed refreshes with bounded
delayed-data fallback and retry backoff, and bundle prediction scores into one live poll.
Delayed data is labelled. Post-start captures are excluded from genuine pregame scoring;
stale feed states do not create new private live-evaluation observations. Local startup
uses the same Waitress configuration as production; port 8000 remains fixed. Caddy's
production asset whitelist offloads public media and enables a five-minute shared cache.

Eight Python suites and browser regressions pass. The isolated 20000-session HTTP run
completed 40000 polling requests, zero failures, p95 10.7 ms including queueing, with
forced NHL refresh failures and labelled cached responses. It uses the real route/model
path, synthetic matches/accounts, and at most 256 in-flight origin requests. Combined
generator/origin RSS was about 430 MB. It is not a sustained public-hosting, TLS/CDN,
initial-media, retraining or 20000-origin-connection certificate. Hosting is still
unconfigured; target-machine Caddy validation and a sustained public load test remain.

## Website checks and fixes - Oct 10, 2026

Rapid date changes could be ignored while Live Scores, Match Predictions, Performance or
Match Schedule were loading. Team-record responses could also arrive out of order. The
shared website script now keeps the latest selection, ignores obsolete results/errors,
and protects delayed performance-score updates. Automatic polling still waits for an
active request. Results for a previous selection are cleared when a new selection loads.

Clearing a live-day field now restores its selected day; schedule navigation uses today
when its date field is empty. The profile animation control appears only on the dashboard,
where the motion story actually connects it. Existing responsive CSS remains in place.

Validation: all four JavaScript self-checks pass. The page check now exercises all eight
modules, concurrent date/team changes, delayed score responses, stale errors, selected
request failures, empty date fields, and sign-in/signup/provider-unavailable UI. The
request-quality, account-security and email-verification Python suites also pass,
including 256 isolated concurrent requests and HTML accessibility semantics.

Additional website checks: Safari displayed all eight modules with real local content
in desktop and narrowed layouts. Resizing the test window and page zoom exercised the
420px header reflow and phone-width cards/forms; this is not a physical-phone test.
Sign-in, sign-up and email-verification forms fit the narrow layout. Keyboard navigation
reached Team Records through the horizontally scrolling mobile navigation. A real custom
prediction returned its probability and caveat; selecting a previous performance day
loaded that day's recorded score. Animation pause/play changed its state correctly.

The dashboard opening text overlapped its caption on a narrow screen. Dashboard-only
CSS now starts the text below the badge and reduces its heading margins; short layouts
also avoid an oversized text panel. Safari visual checks verified the correction.
All four JavaScript checks and git diff --check pass after the website changes.

Account-security and email-verification suites passed again using isolated test data.
An additional isolated HTTPS-origin login returned Secure, HttpOnly and SameSite=Strict
cookie flags, and rejected an unrelated Origin. These checks do not verify public TLS
or real provider/email delivery.

Launch blockers: no public origin/domain or hosting target is configured; Google and
Apple sign-in are unavailable without provider credentials; email delivery is unavailable
without SMTP or Resend configuration. The verification page reports that limitation.
No public deployment or account/provider setup was performed. Cross-browser engines and
physical iPhone/Android behavior remain unverified. An optional Playwright browser-test
request awaits the user's choice. Deployment steps remain in deploy/README.md.


## Local completion and prediction provenance - Oct 10, 2026

New pregame picks now record the checksum verified when their model was loaded. The
additive SQLite migration preserves existing picks and leaves their unknown model version
null. Daily refresh updates an unplayed pick's probability and checksum together; settled
picks remain unchanged. Read-only prospective reporting supports old databases and now
separates scored results by model checksum, explicitly counting unknown-version games.
Regression coverage checks the verified checkpoint-to-prediction path, legacy migration,
first-pick preservation, pending refresh, settled-pick protection, invalid checksums and
per-model scoring without changing the database.

All seven Python regression suites and four JavaScript self-checks pass with this change.
Python compilation, all five browser-script syntax checks and `pip check` pass. The fresh
OSV audit checked 44 installed distributions and returned no matching advisories. The
isolated Waitress check completed 512 requests with 16 clients and zero failures
(p95 220.0 ms). This excludes upstream NHL calls, training and public hosting traffic.

Before activation, a private backup passed checksum, SQLite integrity and scratch recovery
checks. A real-checkpoint custom prediction verified the loaded model checksum. Activation
preserves the existing data/model releases and original saved picks; only the nullable
provenance column and private report are added. Local source version control is
initialized with private data, model files and credentials excluded. The existing GitHub
workflow covers the checked suites; no remote is configured, so a remote CI run remains
unverified. Existing Linux backup/probe services and timers remain prepared for deployment,
with local recovery and health probes checked separately; they are not enabled on macOS.

These changes improve reproducibility and evaluation bookkeeping, not model accuracy.
More genuine future-game results, real devices, public HTTPS, provider sign-in, actual
inbox delivery and encrypted off-server recovery still require later validation/setup.

## Out-of-sample recheck — Oct 8, 2026

Rechecked the serving logistic C=1.0 configuration with separate fresh model/scaler clones.
Training excludes the entire test season; training/test game IDs are disjoint and dates
strictly ordered. The configuration was selected on 2024–25, before either test period.
2025–26: 713/1,309 correct (54.47%), versus 52.18% always-home and 52.71% Elo.
Early 2026–27 through Oct 7: 30/55 correct (54.55%), versus 56.36% always-home.
Only 31/167 and 1/9 game days, respectively, reached 70%. These are previously inspected
historical periods, not fresh blind evidence. The active artifact already includes these
completed games, so it was deliberately not scored directly on them.

The read-only saved-pick check reports 7/16 correct (43.75%) on Oct 5–7; five postgame
captures are excluded and ten Oct 8 picks remain pending. These picks come from earlier
serving releases; pregame snapshots lack complete per-pick model-version provenance.
They are not a completed prospective evaluation of the latest release. Active artifact/data
hashes and saved ledger rows are unchanged by the study. Reproduce locally with
`.venv/bin/python data/evaluations/check_holdout_20261008.py`; private report and per-game
CSV are `data/evaluations/holdout_report_20261008.json` and `holdout_predictions_20261008.csv`.
The 70%-every-day target remains unmet.

## Local release verification — Oct 8, 2026

Created a project-local Python 3.11.15 `.venv` with the pinned application dependencies,
pip 26.2 and setuptools 83.0.0. Updated setup instructions to require that environment
instead of accidentally selecting the system Python 3.9. All seven Python regression
suites and four JavaScript self-checks passed in this environment, including no-browser
daily predictions, frozen picks, release fallback, account isolation, verification and
backup recovery. The request suite now also checks the current motion script, rink and
player image through the production WSGI routes. Python compilation and `pip check` pass.
The local preview was restarted from this environment and reported ready on port 8000.
The OSV scan checked 13 installed distributions and returned no matching advisories.
The isolated Waitress HTTP load check completed 512 requests with 16 concurrent clients
and zero failures (p95 142.7 ms); it excludes upstream NHL calls, training and a public proxy.

Daily learning updates data/model files without a code deployment. Public hosting is
still unconfigured: it needs one continuously running process and persistent private
storage. Public HTTPS, real Google/Apple login, inbox delivery, actual phone rendering,
off-server recovery and GitHub CI remain unverified. Historical model results still do
not support the requested 70%-every-day claim. Passing local checks cannot guarantee a
maximum of two future releases or eliminate ongoing maintenance.

## Photographic player animation — Oct 8, 2026

Login and dashboard share a photographic six-pose skater animation in `web/motion.js`.
The player enters from the left, carries the puck at the stick blade, winds up, shoots
into the pictured net and follows through. The transparent generated sprite sheet and
its prompt are saved as `web/arena-player.png` and `web/arena-player.prompt.txt`.
Pause, reduced-motion and hidden-tab controls remain. Stick contact, release continuity,
net entry, looping and shared-page wiring checks pass. This is animated photographic
artwork, not filmed footage. No model or saved prediction is changed by this update.

## Pregame accuracy research — Oct 8, 2026

Fixed official ingestion to retain regulation/OT/shootout result types and total goalie
shots faced. Added `research_strength.py`: eleven declared longer-term form, shot-weighted
goaltending, rest, margin-rating and histogram-boosting configurations, with earlier-season
validation selection and refitting before each test season. Cached official result types
are checked against source scores/winners and applied in research memory only. Original
data, active models and frozen predictions are preserved. Cutoff, invalid-ratio, mismatched
source and NHL-timezone daily-score regressions pass, along with pipeline/daily-cycle checks.

Six revisited seasons / 7,419 games: 59.81% selected accuracy versus 59.79% fixed logistic
C=0.1 research reference. Log loss improves from 0.66451 to 0.66211; the paired game-bootstrap
interval is [0.00013, 0.00456]. Winner accuracy does not meaningfully improve, and the latest
season worsens to 53.40%, so no candidate is promoted. Only 327/1,021 game days reach 70%.
The 70%-estimated-confidence slice reaches 73.93% on 863 games (11.63% coverage), not on the
whole schedule. It is descriptive, is not enabled as a customer filter, and cannot establish
future or every-day accuracy. Reports are private under `data/evaluations/strength_*_f6.*`.
Reproduce with `python research_strength.py --folds 6 --fetch-results` (omit the fetch flag
when the result cache is complete). These reused historical seasons are not blind evidence.

## Existing-footage edit and extended research — Oct 7, 2026

Fixed the cross-midnight day mismatch: shared NHL game-day logic now uses
America/New_York (including DST), not midnight UTC. Live Scores, Schedule,
Predictions, Performance, archive overlays and daily-learning gates agree on
the official fixture day while clocks/capture timestamps remain UTC. Historical
day selections stay pinned. Summer/winter midnight regressions cover the bug.
Final-result reconciliation leaves missing/tied official scores pending rather
than inventing an away winner. Performance explains the NHL date and denominator.
The top chart is explicitly overall recorded accuracy; the selected-day score is
separate. Score reconciliation reuses the official scoreboard cache and refreshes
on the same 15-second cadence, rather than holding the score card for one minute.

Both login and dashboard now use a silent 4.5-second edit of the existing reference:
two generic players, stick/puck action, then a celebration. The reference website's
surrounding panels are cropped out, and the siren and its transition are excluded.
The 10-second original and previous short preview remain unchanged for rollback.
The new asset is `web/iceedge-cinematic.mp4`, with a matching poster. Native playback,
pause, reduced-motion, hidden-tab behavior and the five-second intro remain in place.
This is a better partial preview, NOT the full famous-player/back-touching/skating/
goalie-save/crowd sequence: those shots and identifiable team players are absent from
the available footage. Editing cannot manufacture them; final footage rights and
the missing shots still need to be resolved before claiming that sequence complete.

Extended private research added five strictly prior-game inputs (five-game scoring,
shots and wins, plus ten-game goals/shots allowed). Cutoff tests confirm changing the
target game's results does not change its inputs. Six retrospective folds still
cover the same 7,419 games; configuration selection uses earlier validation loss.
The selected configurations achieved 59.66% pooled accuracy versus 59.85% reference,
with log loss 0.66396 versus 0.66475. The paired loss improvement's 95% interval spans
zero (-0.00039 to 0.00196), so there is no reliable improvement and nothing was
promoted. These revisited historical diagnostics are not fresh prospective evidence.
Reproduce with `python improve_models.py --folds 6 --advanced`; separate private
`*_f6_advanced` reports preserve earlier results. Active artifacts/picks are unchanged.

Non-final forecasts and the custom predictor now explicitly flag close matchups
below 60% estimated winner probability and state that outcomes are uncertain. This
is a display heuristic, not a calibrated confidence interval or accuracy claim.
The Performance module continues to exclude pending games from the accuracy denominator.

## Model consistency follow-up — Oct 7, 2026

Fixed season-start serving form to use the same previous-82-game fallback as training.
Unknown winner text is excluded rather than silently labelled an away win; official shootout
winner labels remain valid even when the statistics report omits the shootout deciding goal.
Future configuration selection now minimizes earlier-validation probability log loss.

The previously active artifact predated the corrected goalie-input protocol. A compatible
bundle is now active with unchanged completed-game data and the original artifact retained
for rollback. All 992 ordered current-team matchups produced finite valid probabilities.
Its revisited 2025–26 test is 54.47% winner accuracy, log loss 0.68997; the early 43-game
2026–27 check is 60.5%. These are historical diagnostics, not a new blind test or a claim of
improved winner accuracy. The early current-season sample is too small for a reliability claim.

Four declared research configurations were compared on six seasons / 7,419 held-out games:
all-history, recent-five-season, recent without turnover inputs, and recent without goalie
proxies. Selection used the prior season only. The selected alternatives did not improve
pooled performance over the fixed all-history reference, so none was deployed. Private
comparison/error-slice reports are under ignored `data/evaluations/`; rerun
`python improve_models.py --folds 6`. Revisited seasons must not be presented as fresh tests.

The existing worker now refreshes a private prospective report when the UTC date or scored /
pending counters change. Read-only database access, report privacy and write-failure retries
are tested. Restarts do not refresh existing picks; the normal refresh after a successful
daily retrain remains separate. All 13 existing pick probabilities, winners and capture times
were verified unchanged across activation. Local health/readiness passed and a pre-change
backup passed scratch recovery. Future completed-game evaluation still requires future results.

## Current completion update — Oct 7, 2026

Expanded private validation completed: six retrospective pregame folds (2020–21 through
2025–26) covering 7,419 held-out games, and a separate live-state study with 240 earlier
calibration games and 600 later evaluation games. Whole-game paired bootstrap intervals
compare probability loss against baselines, without treating correlated game states as
independent matches. Original smaller-sample reports, active models and saved picks remain
unchanged during those studies (the later compatibility repair is recorded above).
The latest research pregame fold is 54.6% winner accuracy; research live-state accuracy
is 71.6%, not pregame accuracy. Live raw log loss is 0.4916 versus 0.5066 for the baseline;
this does not guarantee future results and no research model/calibrator was promoted.

Prospective evaluation now includes additive private live-estimate storage: the first
genuine trained estimate in each five-minute game bucket is frozen with its exact verified
model checksum. The daily worker captures live states independently of browser traffic,
including yesterday's NHL game day after midnight UTC. Final-result reconciliation labels
those records; stale final/end-of-regulation/sudden-death states and historical reconstruction
are excluded. `python validate_models.py --prospective` reads saved pregame and live records
without modifying the account database. Future live outcomes remain unobserved; collection
requires the updated server to run, and growing prospective samples must be reviewed over time.
The updated local production server is running; `/health` and `/ready` both returned OK.
The new live table currently contains zero states, not fabricated historical observations.
Only four completed genuinely recorded pregame picks are available (three correct); this
small sample is not an accuracy validation claim. Reports stay private and are not public modules.

The full famous-player/goal/save/crowd video remains blocked on suitable footage or a
video-generation service. The supplied reference has a generic goal/siren sequence, not
the requested complete choreography. No substitute cartoon or moving still-image montage
was installed, and the existing preview and original source remain intact.

Latest implementation: eight separate modules, fixture-only past/future Schedule, score-only
Live Scores, dedicated Match Predictions and restored Will My Team Win custom predictor.
Future-day picks stay unavailable until their own game day. Pending prior-day learning
now keeps the last verified model available for pregame capture (October 22 coverage fix).
A separate live ML model now trains on event-time play-by-play states and refreshes after final
game days, with checksum verification and previous-artifact fallback. Private backups have
passed a real scratch restore check; monitoring and backup timers are prepared, not activated.
The active live model's original current-season evaluation uses only 43 held-out games.
A separate research study now covers 120 earlier calibration games and 240 later evaluation
games; it does not replace the active artifact. State accuracy is not pregame accuracy.
Python 3.11 runtime validation, concurrent isolated requests and basic semantic accessibility
checks are included. Safari desktop archive, signed-in/out verification states and narrow-window
login layouts were checked. The small-screen header has a two-row layout to keep controls clear.
Real phones, other browser engines and public hosting tests remain unverified.

Responsive hardening: full-width modules, larger 22px desktop / 18px small-screen live
team names and 80px / 64px logos; stacked schedule controls and custom prediction results
on narrow screens; shrinkable native form fields, wrapping long text, 44px primary touch
controls, bottom safe-area spacing and fallback viewport-height sizing. Short landscape
dashboards no longer force a 320–360px scene beyond the viewport. CSS/HTML contract tests
guard these rules, not actual rendering in every browser. Physical iPhone/Android checks
and Chrome/Firefox/Edge engine checks still require accessible test devices/browsers.
Safari visual checks found a returned custom forecast with a blank animated result panel;
the result panel no longer depends on an entrance animation to display essential output.

Email verification now has an additive account-preserving database migration, 30-minute hashed
single-use tokens, explicit same-account confirmation and TLS-only SMTP or optional HTTPS Resend delivery. It is optional ownership
status, not a login gate; old accounts remain usable and are not falsely marked verified.
Both delivery options are unconfigured and actual inbox delivery untested. The HTTPS adapter uses
a fixed provider endpoint, rejects redirects, bounds replies and clears failed-attempt tokens.
Backend/offline UI regressions include
replay, wrong-account, expiry, concurrent confirmation, CSRF and different provider-email cases.

Local HTTP load checks exercised 512 requests with 16 clients and eight Waitress threads, with
zero failures. The latest fixture-only run took 1.39 seconds (p95 120.8 ms); it excludes NHL
network calls, retraining, real customers and a public proxy. Upcoming games now show “vs” rather
than a score and are not labelled live predictions before puck drop.

Private rolling research covers 3,930 pregame evaluation games across 2023–24 through 2025–26.
The latest research fold has 54.6% winner accuracy; this is retrospective, not a new blind test
or the deployed artifact. Its latest-known-goalie proxy avoids hindsight starter selection;
shared training code now uses the same strictly previous-game goalie information as serving.
A synthetic regression compares entire training/serving feature vectors. Active artifacts and
frozen picks are unchanged; the corrected code applies to subsequent automatic training.
The live study used 360 official recent-season play-by-play games (120 calibration, 240 evaluation).
Game-weighted state log loss was 0.5056 raw versus 0.5299 after calibration. Calibration was not
consistently better, so active models and saved picks were unchanged. Private reports are under
ignored `data/evaluations/`; reproduce with `python validate_models.py --pregame` or `--live`
using the cached official data. Wider coverage and prospective monitoring remain work.

IceEdge uses its own locally trained models and official NHL game information, not external
prediction picks. No external prediction website is linked or embedded in customer pages.

Both independent security-review findings are fixed: automatic email-based local/social
account merging, and the backup manifest-copy race. Social identities use verified provider
subjects; explicit linking requires a valid original session after exchange. Backups preserve
captured manifests and validate release coverage before publication. Added isolated security
regressions for collisions, revoked linking, single-use state, rate limits and concurrent release
changes. Follow-up independent current-source review found no additional concrete exploitable
defects in inspected paths. That review preceded the new email-verification code; its new tests
are self-checks, not an independent review. Accounts and existing password hashes are preserved.
The new Python 3.11.15 runtime is now active locally; all 13 installed distributions passed
the OSV scan after installer/build-tool upgrades. Runtime dependencies are fully pinned and
CI includes the scan, which fails closed on errors/advisories. This is not a
penetration test or a security guarantee. Provider credentials, hosting/domain, HTTPS activation,
external alert routing and encrypted off-server backups still need deployment configuration.

Implemented: email login/signup/logout; Google/Apple callback routes; saved pregame picks and daily
success/failure points; previous-day scoreboard; full team archive; browser-independent daily
learning; midnight catch-up; historical-data preservation; complete-day gating; matching release
activation and startup fallback; Waitress server; HTTPS/service deployment files; automated checks.

Verified Oct 5 picks: three correct, one missed, 75% of four games. OAuth callback tests use isolated
provider responses; real Google/Apple account login is still blocked by missing server credentials.
Public hosting still needs a chosen account/domain and access. See `deploy/README.md`.

The latest layout repair consolidates overlapping fullscreen/responsive rules into one shared
shell. Login uses a fluid, uncapped full-width grid, with the pale account panel in normal
document flow and a stacked small-screen layout. Shared typography, input heights, club logos,
cards and navigation are resized consistently. The rejected illustrated canvas is no longer
loaded on login/dashboard. Both use a silent cropped preview from the supplied reference video,
ending before the siren sequence; the original source and previous clip are preserved.
Dashboard cards remain removed and the modules stay in navigation. Intro text hides after five
seconds of actual playback; pause, hidden-tab and reduced-motion behavior are supported.
This short reference-video preview is NOT the completed two-famous-player/crowd montage.
The full requested choreography and publishing permission for final footage remain pending.
No broadcast clips were downloaded. The custom faceted IceEdge crest remains.
Local repair checks passed: all eight page scripts, daily-learning/account/OAuth route regressions,
isolated concurrent requests/basic semantic accessibility, account security, email verification,
model input cutoffs, and motion controls. Safari desktop playback, pause, five-second intro fade
and the login/signup toggle were visibly checked. All eight modules were visited in desktop Safari;
both archive season buttons loaded results, and team records loaded previous games. Narrow-window
checks visibly confirmed stacked login and bottom navigation. Enlarged-browser reflow checks
covered login/signup, dashboard, live cards, prediction probabilities, custom form and archive
controls; these are desktop checks, not real phone validation. Safari dropdown heights are
explicit, forms are width-bounded, and single-game archive cards no longer stretch across a row.
The isolated local load check completed 512 requests with 16 concurrent clients, zero failures
and 90.7 ms p95 latency; it excludes NHL network traffic, real accounts and a public proxy.
Real phones, other browser engines, real provider credentials, real email inboxes and public
deployment remain unverified. Original Safari window size and browsing zoom were restored.

The private `operations.py probe --origin https://YOUR_DOMAIN` command now checks public readiness,
security headers and anonymous-account rejection without following redirects. Its mocked contract
passes; an actual public HTTPS run still requires a chosen and configured hosting account/domain.

The archive now uses season buttons (2025–26, 2026–27), not a calendar: selecting one shows
every played preseason, regular-season and playoff match, grouped by official game date.
One complete NHL season-registry request supplies all clubs; today's scoreboard overlays
live/final matches. Future fixtures are excluded, missing final scores are never invented,
and browsing old results never creates or changes prediction snapshots. Season availability
starts in 2025–26 and adds each future season when games begin. Team logos are larger
throughout the dashboard. The latest visual pass coordinates near-black backgrounds,
neutral charcoal cards, high-contrast white text and one ice-blue action/chart accent.
Green and rose are reserved for outcome feedback. NHL.com and EA's NHL site were consulted
as sports-product references; existing native CSS/video motion remains unchanged.
Live archive verification: 1,498 completed games in 2025–26 and 108 in 2026–27 as of Oct 6.

## Completed foundation

The site now has separate authenticated pages: Dashboard (/), Live Scores (/live),
Match Predictions (/predictions), Will My Team Win? (/my-team), Match Schedule (/schedule), Performance (/performance),
Season Archive (/archive) and Team Records (/teams). One shared server-rendered shell
keeps navigation and styling consistent while sending only that page's module.
Client data loading and polling are page-scoped. Team search opens the selected club's
record page; daily score history remains on Performance, and season buttons remain on Archive.

1. Defined the prediction target as pregame NHL regular-season home-win probability.
2. Preserved the legacy source CSVs and created a separate processed-data directory.
3. Added official NHL statistics and schedule ingestion with bounded network access.
4. Added schema, duplicate, score, date, team, goalie and game-relationship validation.
5. Removed feature leakage with shifted rolling form, season form and pregame Elo.
6. Added team form, rest, goalie form, home/away differences and Elo features.
7. Added chronological train, validation and untouched-test seasons.
8. Compared logistic regression and gradient boosting settings on validation data only.
9. Evaluated accuracy, ROC-AUC, log loss, Brier score and calibration error.
10. Refit the selected model on all completed games and saved a checksum-protected artifact.

## Completed product work

11. Added custom matchup predictions and official live-schedule predictions.
12. Fixed reused NHL abbreviations so current Utah Mammoth ID 68 wins over historical ID 59.
13. Verified all 32 active IDs, abbreviations and full names against the official NHL directory.
14. Added a responsive international-style dashboard with motion and reduced-motion support.
15. Added full official names to selectors and game cards, plus local and UTC clocks.
16. Added strict local-server input, host, path, method, size, timeout and rate-limit controls.
17. Removed dynamic HTML injection and added browser security headers.
18. Added atomic data writes, model integrity checking and data-refresh metadata.
19. Ran regression, syntax, source-security, dependency-vulnerability and negative HTTP tests.
20. Tested the live official schedule and current model end to end on localhost.
21. Added an official live scoreboard with score, period, clock and latest-goal updates every 15 seconds.
22. Added separate trained in-game probabilities and season-split evaluation.
23. Added guarded background learning after final games with validation and last-known-good fallback.

## Longer-term modelling roadmap (outside the current functional fixes)

1. Do not advertise 70–80% pregame accuracy or guaranteed winners.
2. Expand recent play-by-play coverage beyond the fixed research sample and validate live calibration.
3. Align historical goalie features with serving-time information; evaluate confirmed starters,
   injuries, travel and projected lineups without hindsight.
4. Backtest proposed features chronologically and add prospective probability/performance monitoring.
5. Decide betting-language/responsible-use policy and obtain relevant regional law review.
6. Configure real Google/Apple credentials and SMTP; test actual login and inbox delivery.
7. Deploy HTTPS and activate prepared backup/probe timers, alerts and off-server recovery.
8. Run prepared CI remotely and real-device accessibility, browser and production-load checks.
9. Launch as a beta until a meaningful prospective sample is collected.


## Feature cleaning and fitting fixes — October 8, 2026

Confirmed Elo tie handling and inconsistent defensive goal totals are fixed in shared code.
Cleaning reconstructs missing goalie shot totals only from complete valid components,
rejects conflicting duplicates and invalid numeric statistics, and keeps unknown historical
values missing. Dataset/model feature versions preserve the original serving recipe for
existing artifacts and use corrected Elo for new automatic training. Every new pregame
training saves training/validation and refit diagnostics, while selection remains based on
earlier validation loss. The local server was restarted with the unchanged active model.

Private corrected Logistic Regression validation accuracy was 59.43%; refit training was
58.59% and the chronological 2025–26 test was 54.47% (1,309 games). A diagnostic depth-6
boosting model overfit: 72.76% training versus 56.61% validation and 52.56% test. Increasing
complexity did not support a simple underfitting explanation. Learning curves, immutable
active-artifact checks, 60-game feature parity and seven Python regression suites passed.
Reports: `data/evaluations/model_benchmark/cleaning_fix/`. No experimental artifact was
promoted, no unknown faceoff/turnover measurements were fabricated, and no new blind
future-game test was performed.
