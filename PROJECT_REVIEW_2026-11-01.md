# IceEdge project review — November 1, 2026

What this repo does: IceEdge collects sports fixtures and results, trains separate
winner and final-score models, saves forecasts before matches, and serves account,
live-score and performance pages. NHL uses official NHL sources; other sports use
the existing ESPN/WTT collectors. This review assumes the documented single
supervised backend, eight request threads and persistent private SQLite storage.
The earlier 20,000-viewer target remains a public-capacity requirement to validate.

This is a broad review of the main paths, with fault injection and current-data
checks. It is not an exhaustive proof of correctness, a penetration test or a new
accuracy trial. The existing working tree already contained substantial changes;
this turn changed only `goal_prediction.py`, its tests and these review artifacts.

## What was examined

- Data collection and validation: `update_data.py`, `sports.py`, the active release
  metadata, `data_quality.py`, competition eligibility and feature availability.
- Goal forecasts: all 70 feature definitions and their historical coverage,
  training/selection, legal-score decoding, live conditioning and frozen ledgers.
- Winner/live models: the main feature, split, selection, inference and promotion
  paths in `NHL.py`, `model_selection.py`, `sports_validation.py` and `live_model.py`.
- Reliability: the main server/worker paths, model integrity, capture retries,
  readiness, deployment configuration, backups and recovery in `operations.py`.
- Security: account/session/OAuth/request boundaries in `auth.py`, `app.py` and
  `production.py`; installed-package advisories; existing isolated security tests.
- Website: goal/shared-sport rendering, navigation, date handling and existing
  frontend checks. Cross-device visual and assistive-technology tests remain open.

Reading a feature's implementation and checking that it has data does not establish
that it improves accuracy. This review did not run a separate contribution study
for every input or train a replacement prediction model.

## Verified evidence

- All 13 Python check scripts and 10 JavaScript check scripts passed. The goal
  suite passed all 35 tests after the two fixes below. Three JavaScript scripts
  initially used system Python; they passed with the project's virtual environment
  on PATH. Dependency scanning checked 56 installed packages with no known OSV
  advisories reported. This does not rule out unknown vulnerabilities.
- Fresh official NHL API responses verified 226 completed regular-season games:
  no missing stored outcomes or incorrect team winner labels. The five upcoming
  games on November 1 and four on November 2 all had winner and goal forecasts;
  no late goal captures were found. This is a point-in-time NHL coverage check.
- All 31 active score-release and 30 non-NHL winner-release integrity checks
  passed. Three SQLite databases passed their quick integrity checks.
- The restarted port-8000 service completed startup and returned healthy readiness.
  All 643 pregame score rows, 333 first-live score rows, 81 score revisions and
  201 NHL winner rows from before the restart remained unchanged: 1,258 rows total.
- A fresh backup at `data/backups/20261101T154459726014` passed the project's
  restore-and-verify check. No production database was restored or overwritten.
- The bounded HTTP check completed 512 requests from 16 clients with zero
  failures and 16.7 ms p95 latency. It used temporary accounts and fixtures,
  excluding production traffic, provider calls and the public HTTPS proxy.

## The goal-score diagnosis, corrected and qualified

The saved NHL historical test covers 6,247 matches from January 3, 2022 through
October 31, 2026. Exact full-score accuracy is 7.35%; displayed-score mean absolute
error is 1.421 goals per team. 96.2% of displayed pairs are 3–2 or 2–3.

Those repeated point predictions do not mean the probability of five goals is
zero. Applying the decoder's independent Poisson assumption to the saved expected
rates gives these aggregate diagnostics:

- Four-plus goals per team: average implied chance 36.90%; observed 39.88%.
- Five-plus goals: average implied chance 20.13%; observed 21.61%.
- Six-plus goals: average implied chance 9.67%; observed 9.60%.

These are unconditioned per-team Poisson diagnostics, not newly fitted or validated
joint final-score probabilities. They do not account for the decoder's exclusion
of tied final scores, dependence between teams, overtime or matchup calibration.
They explain why a high-score outcome can be plausible without being the most
likely single displayed score.

The mean Pearson dispersion diagnostic is about 0.968. This aggregate check does
not justify automatically increasing dispersion or replacing Poisson with negative
binomial. A wider distribution can still have the same or a lower most-likely score.
Research must measure useful forecast probabilities and later-match performance;
matching the visual diversity of actual results is not a sufficient objective.

## Must fix — reproduced and resolved in this turn

1. **A failed score refresh stopped scheduled capture** (`goal_prediction.py:625`).
   What this is: hourly preparation and recurring capture share the competition
   loop. Problem: a thrown training error skipped both today's and tomorrow's
   boards, even with an older usable model. Fix: preparation errors are isolated;
   capture continues and readiness retains the NHL training error. If skipped:
   unattended collection can miss genuine pregame records. Regression coverage:
   `test_failed_training_does_not_skip_capture_or_clear_the_failure`.

2. **A corrupt active score artifact blocked rebuilding** (`goal_prediction.py:255`).
   What this is: fitting checks the active release before deciding whether work is
   needed. Problem: an integrity exception stopped fitting indefinitely. Fix:
   expected read/integrity errors trigger a fresh validated training run and a new
   immutable release. Serving still rejects the damaged artifact; old files and
   saved forecasts remain untouched. If skipped: manual intervention is needed to
   restore service. Regression coverage:
   `test_fit_rebuilds_corrupt_release_and_preserves_saved_forecasts`.

## Should fix — prioritized remaining work

3. **Shared feature lists overstate the available evidence** (`goal_features.py:12`).
   What this is: score models share a 70-field feature schema. Problem: each of the
   18 currently supported non-NHL competitions has 26 fields with zero historical
   coverage. Some are hockey-specific and inappropriate to other sports. Fix:
   define relevant input groups per sport, measure availability and predictive
   contribution, and collect missing useful statistics before adding model
   complexity. If skipped: many declared inputs supply no matchup information.

4. **Important pregame and live context remains unavailable** (`app.py:687`,
   `goal_prediction.py:153`, `goal_live.py:135`). What this is: archived pregame
   payloads exist for 70 NHL games, but the observed goalie fields are comparisons,
   not verified starter confirmations. Problem: confirmed starters, timestamped
   injuries/lineups and shot quality are not model inputs; live goal estimates lack
   verified manpower, empty-net and live shot-quality state. Fix: validate the
   existing archives and reliable source fields before building features. If
   skipped: the model cannot respond to those matchup-changing conditions.

5. **Goal-model improvement needs stronger evaluation and promotion gates**
   (`goal_prediction.py:89`, `goal_prediction.py:243`). What this is: candidate
   choice uses one earlier validation period, then a later historical test; a
   changed input snapshot activates the completed training release. Problem:
   repeated inspection of historical results is not a new blind test, and goal
   promotion lacks the winner model's explicit incumbent-quality policy. Fix:
   predeclare rolling season comparisons, feature-group removals, incumbent and
   simple baselines, score error, exact-score accuracy and probability calibration;
   then run a fixed prospective protocol. If skipped: small historical gains can
   be mistaken for reliable future improvement. Do not inflate scores to vary them.

6. **Recorded changes in historical statistics need investigation**
   (`data_quality.py:33`, `data/evaluations/data_quality.json`). What this is:
   distribution checks compare statistics across seasons. Problem: five alerts
   remain, including a 2.01-fold change in giveaways from 2023–24 to 2024–25. These
   alerts identify a change, not its cause. Fix: verify source definitions and
   collection consistency, then compare era-aware features on earlier validation.
   If skipped: a measurement change can be mistaken for a change in team ability.

7. **Readiness does not certify non-NHL collection** (`app.py:1075`,
   `app.py:1102`). What this is: readiness tracks the NHL capture/results and goal
   worker. Problem: the non-NHL capture thread is not registered in that worker
   health map; non-NHL failures are not represented by the NHL goal-error field.
   Fix: track thread liveness and freshness/coverage for supported competitions
   with relevant fixtures, distinguishing offseason and unavailable models from
   failures. If skipped: NHL readiness can be healthy while another sport fails.

8. **Slow goal training still delays capture** (`goal_prediction.py:625`).
   What this is: training and board capture remain sequential across competitions.
   Problem: the exception fix prevents skipped capture, but a long fit still
   postpones later checks. Fix: measure cycle duration and separate capture from
   training using the existing worker pattern if deadlines are crossed. If
   skipped: a fit spanning a match start can cost an unattended pregame record.

9. **Recovery still depends on this Mac and operator action**
   (`deploy/local_service.py`, `deploy/README.md`). What this is: local login
   agents supervise the server, health probe and awake process. Problem: the
   newest verified complete backup was October 28 before this review; the local
   installer does not schedule backups or off-device copies. Power, logout,
   network or disk failure can stop capture. Fix: choose a backup cadence and
   off-device destination, monitor backup age/storage, and test recovery there.
   If skipped: the new local backup helps recovery but not loss of the whole Mac.

10. **Public account recovery and provider delivery remain incomplete**
    (`app.py:1675`, `auth.py`, `deploy/README.md`). What this is: email signup,
    sessions, optional social sign-in and email verification. Problem: public
    HTTPS, Google, Apple and real mail are unconfigured in the checked environment;
    there is no self-service forgotten-password route. Fix: complete the chosen
    hosted configuration and secure recovery flow, then test actual provider
    callbacks, delivery, expiry and account boundaries. If skipped: email-only
    users who forget passwords cannot recover through the current website.

11. **Public capacity and device compatibility remain unverified**
    (`match_load_check.py`, `local_load_check.py`, `deploy/README.md`). What this
    is: isolated backend/DOM checks and a previous synthetic viewer benchmark.
    Problem: these do not certify real phones, assistive technology, public TLS,
    media bursts, slow clients or collection/retraining during sustained traffic.
    Fix: test the deployed origin and actual target devices with declared arrival
    and workload scenarios. If skipped: localhost success does not establish the
    intended public experience or 20,000-viewer capacity.

## Smallest next research task

Start with an isolated NHL score experiment, using current data and installed
dependencies. Freeze its inputs and protocol; compare the existing models, recent
history weighting and meaningful feature-group removals. Report rolling-period
results, baseline differences and uncertainty. Evaluate five-plus goal probability
calibration separately from the most-likely displayed score. Retain the current
release unless the declared criteria support a replacement, and keep genuine
future forecasts as the final evidence. Do not purchase data, promise accuracy or
change all sports together without evidence that those steps are needed.

Verdict: the project has substantial validation and data-protection controls, but
its forecasting quality and public operation are not certified. The two reproduced
reliability bugs are fixed; sport-specific evidence, goal evaluation and production
readiness are the next priorities.

Not checked: every research/legacy file, a new replacement-model trial, all 31
competitions against fresh official results, external penetration testing, real
OAuth/email delivery, every browser/device, provider redistribution terms or
quotas, off-device disaster recovery and sustained public-capacity testing.

Machine-readable evidence: `data/evaluations/project_review_20261101.json`.
