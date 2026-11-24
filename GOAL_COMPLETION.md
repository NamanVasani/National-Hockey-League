# Goal-module completion pass — November 2, 2026 IST

The subsequent probability-display and model-development pass is documented in
[GOAL_V2_DEVELOPMENT.md](GOAL_V2_DEVELOPMENT.md). It adds live website uncertainty
and tested research pipelines; the Ridge point model remains active.

The locally verifiable fixes are active on port 8000. Safari was visibly checked
on `/goal-prediction` and left open. External setup and future accuracy evidence
remain pending; this does not mean every prediction-quality risk is solved.

Evidence: `data/operations/goal-completion-20261101T171453Z/` contains the original
sources, diffs, regression logs, staged models, research and activation evidence.
Timestamps in that directory and the provider caches are UTC November 1.

## Implemented and verified

- Separate NHL capture, other-sport capture and model training workers. Fitting
  does not hold the serving lock; readers retain the last verified release.
  Capture retries both fixture days after a source failure. All seven service
  workers have liveness checks; NHL capture and training have freshness/failure
  checks. `/ready` exposes per-competition capture progress separately from model
  support. A healthy fixture poll does not establish that a supported model exists.
- The goal SQLite ledger uses WAL, serializes its additive migration, and closes
  connections explicitly. Regressions cover reads during writes, a blocked fit,
  interrupted release writes, source failures and capture deadlines.
- The official audit found twelve 2020 postseason round-robin games labelled as
  regular season in legacy CSVs. Shared ingestion now excludes their postseason
  IDs. Original files and frozen forecasts are preserved. All 30,448 retained
  goal-history scores match the official registry, with no missing official IDs
  or wrong competitions remaining in that release.
- Official final-period labels identify 23,401 regulation, 4,426 overtime and
  2,621 shootout finishes. They are target metadata, never future pregame inputs.
  The audit uses separately cached official registries to cover missing legacy
  settlement labels rather than inventing those labels.
- `check_goal_predictions.py` reports actual saved forecasts, capture horizons,
  joint-score loss, high-score/shutout/mismatch/rest/OT cohorts, missing features
  and team identifiers. Utah IDs 59 and 68 share the stored abbreviation; different
  old abbreviations retain separate form histories. Unknown franchise continuity
  is not inferred. `non_neutral` is missing throughout supported NHL history;
  partial faceoff, turnover and venue-offset gaps remain.
- Nine configurations were reevaluated on three earlier seasons and a later
  historical season. Calendar-week resampling accounts for nearby-date dependence;
  candidate-family intervals adjust for multiple comparisons. None supports
  replacing Ridge. Allowing 0.5–1% metric regressions changes the preferred
  candidate, so those tolerances remain diagnostics, not promotion rules.
- A model of regulation goals followed by one deciding goal after a tie was
  tested separately. It improved validation exact-score frequency but worsened
  score MAE, deviance and joint log loss, so it stays disabled. Normalization,
  deciding-goal handling and unbounded score support have regression checks.
- New forecasts save their actual baseline integer score, baseline policy, model
  policy, architecture and immutable release. Old payloads are not backfilled.
  Older captured prior rates receive a clearly labelled post-hoc comparison;
  that is not presented as a preregistered baseline.
- `data/evaluations/goal_prospective_protocol.json` was frozen before deployment:
  first 200 eligible new Ridge-policy captures with genuinely frozen baselines,
  existing prior-day refits, no early promotion, and review after settlement.
  The activation audit had zero eligible new trial captures: current fixtures
  already had older frozen forecasts. Checking repeatedly cannot manufacture
  future outcomes.
- `/reset-password` implements bounded asynchronous requests with generic
  account-existence responses, hashed 30-minute single-use links, origin checks
  and rate limits. Resetting revokes sessions and pending provider-link flows.
  Opening a link never changes a password. Tests use mocked mail only; real
  account identities and password hashes were preserved.
- A user LaunchAgent backs up at load and daily at 04:30 local time. Its first run
  exited successfully and passed restore verification. Scheduled backups stop
  at a 10 GiB aggregate budget and preserve existing copies. The minute probe
  detects failed jobs and backups older than 48 hours. This does not provide
  off-device protection or unlimited retention.

## Activation and checks

Clean NHL goal release: `1b443d0c364545bfb69211ba83baa77d`, Ridge, data through
October 31. The reproduced historical test has 6,246 matches, 7.35% exact full-score
accuracy and 1.4201 goals MAE per side. Removing misclassified games changes the
split, so differences from the earlier 6,247-match report are not a controlled
improvement claim. The winner predictor's shared history ingestion also excludes
those IDs; its immutable weights were not replaced in this goal activation.
Subsequent winner promotions retain their validation guard.

Passed 26 Python/JavaScript regression scripts and 48 final targeted goal/diagnostic
tests. All 56 installed packages had no returned OSV advisories. Python compilation,
script syntax and page DOM checks passed. An isolated 512-request, 16-client HTTP
check had zero failures and 19.9 ms p95; this does not establish public capacity.
Remote CI was not run.

All 643 pregame records, 370 first-live records and 81 revisions retained their
original payloads, capture times and starts. Both account identities and password
hashes were preserved. Temporary startup/feed failures were reported by readiness;
the subsequent `/ready` and local probe were healthy.

Pre-activation backup: `data/backups/20261101T190438718678`.
Scheduled post-activation backup: `data/backups/20261101T193025137740`.
Both passed non-destructive restore verification.

## Still pending

- Future trial results. Historical exact-score accuracy remains low, and 2–3 goal
  modes can still recur. No artificial goal ceiling was found.
- Verified timestamped starters, injuries, lineups, xG and travel context. Provider
  archives do not establish all these before each forecast horizon. Historical
  revision timestamps remain unavailable. Weekly clustering does not eliminate
  every dependency between repeated club appearances.
- Real mail delivery, public HTTPS/domain setup, public capacity, physical device
  testing and an existing off-device backup destination. Domain/host and backup
  destination were requested; no configuration was supplied.
- Unsupported non-NHL formats/history stay withheld. The Mac must remain powered,
  logged in and network-connected for collection.

Keep the service and Safari window open until the user requests otherwise.
