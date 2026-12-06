# Goal prediction follow-up — November 1, 2026

Current November 2 local activation and remaining external work are recorded in [GOAL_COMPLETION.md](GOAL_COMPLETION.md). Earlier dated entries below describe their own checkpoints.

The two earlier reliability fixes do not establish better goal accuracy. This
follow-up tested nine model configurations and added an NHL validation guard.
The existing Ridge forecasts were retained because the study did not establish
a replacement that met the declared criteria. No claim of improved accuracy is
made. The goal-prediction page is open in a dedicated Safari window; the agent
will leave that window and the supervised local service running.

## What was tested

`research_goal_prediction.py` uses the existing verified NHL release snapshot and
70-feature construction. Each participant requires 30 previous matches; form
uses at most 35. Validation covers three complete seasons, 2022–23 through
2024–25, with training strictly before each season. The later 2025–26 season is
evaluated after selection. The partially completed 2026–27 season is excluded
from this comparison. These seasons have been inspected before; this is
revisited historical research, not a new blind trial.

The declared configurations were the refitted incumbent, recent attack/defence
baseline, Ridge on four recent years, Ridge with two-year decay, Poisson,
Poisson with two-year decay, Poisson boosting, scoring-form/Elo Ridge and Ridge
without the statistics flagged by historical distribution changes. They use
installed dependencies and existing data. The script neither activates models
nor changes saved forecasts.

On the pooled earlier validation matches, incumbent exact full-score accuracy was
6.81%. Poisson reached 7.07%, but its rate diagnostics did not meet all replacement
criteria. None of the nine configurations passed the declared replacement rule.
On the later 1,312-match season, the retained incumbent scored 7.09% exact matches
versus 6.78% for the recent attack/defence baseline. These results concern a
different cohort from the existing 6,247-match report and must not be presented
as a before/after accuracy improvement.

Private results: `data/evaluations/goal_score_research.json`.

## The validation guard

The NHL training path now refits the incumbent architecture on the same earlier
training rows used for candidate evaluation. A candidate must not worsen any of:

- Exact full-score validation accuracy.
- Mean absolute error of the displayed integer scores.
- Poisson deviance of the expected goal rates.
- The Brier error for the model's implied five-plus goal probability.

Candidate selection and these comparisons use earlier validation outcomes.
Later test outcomes cannot choose the model or change the guard decision.
The research comparison additionally requires a positive paired-bootstrap
accuracy interval before it supports a replacement; ordinary daily refits do
not make that stronger research claim.

Five-plus probabilities are independent Poisson diagnostics. They are not
calibrated joint final-score probabilities and do not model score dependence,
overtime, manpower or empty-net state. The guard prevents measured validation
regressions; it does not guarantee future performance or that every newly
refitted checkpoint outperforms an earlier one.

The training-input signature includes the guard version. Completed releases
record each candidate's checks and selection provenance. The serving feature
schema, legal integer decoder and frozen forecast contract remain compatible.

## Validation and activation

All 41 goal/research tests passed, including tests for each rejected metric
regression, invalid rates, refitting the incumbent, later-outcome isolation and
source promotion during research snapshot loading.
Existing daily-cycle, live-operation, request-boundary, capacity and sports
checks passed, along with all 14 goal-page DOM combinations. The new research
tests were added to the CI workflow; remote CI has not been run in this session.

The active guarded release is `e7ed5619310644a9b58f68f1c3da2736`, prepared under
`data/operations/goal-quality-20261101T164641Z`. It uses the same current input
snapshot and exactly reproduces all 6,247 stored historical score predictions.
It selected Ridge and rejected the other ordinary training candidates against
the refitted incumbent. The fresh private backup
`data/backups/20261101T164928356220` passed restore verification.

The run directory contains the pre-activation manifest, source files and hashes
of frozen forecast payloads, capture times and starts. Its
`activation-verification.json` confirms that all 643 pregame score records,
337 first-live records and 81 revisions retained their original frozen fields.
The restarted local service returned healthy readiness. Safari's goal page was
opened in a dedicated window and left open; final native visual inspection was
blocked by Safari automation timeouts. Offline page checks passed.

## Remaining work

The repeated 3–2 point forecasts are still possible and are not themselves a
hard score ceiling. This work does not invent more varied scores or claim that
the prediction-quality problem is completely solved. Confirmed pregame context,
new useful statistics, prospective evidence and the other limitations in
`PROJECT_REVIEW_2026-11-01.md` still need work. New data must have a verified meaning
and pregame timestamp before it is used; new models need a declared comparison
against the incumbent before activation.
