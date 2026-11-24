# Starter-aware goal model: implementation checkpoint

The goalie starter-aware candidate is trained and deployed for research forecasts
only. It did not pass the earlier validation checks, so the headline model remains
Ridge. The original 200-game score trial and 500-game probability trial are unchanged.

## Inputs and training

`nhl_starter_model.py` collected nine seasons of official NHL per-game goalie
summaries. The training snapshot contains 21,297 appearances and explicit starter
identities for all 10,012 retained games from 2018–19 through November 1, 2026.
Historical starter flags are retrospective; pregame publication times are unknown.
They are conditional research inputs, not backfilled pregame confirmations.

Seventy-five appearances have inconsistent save/shot totals or ice time. Their
performance measurements are withheld, their existence occupies the rolling
window, and missingness is exposed as a feature. Counts are not silently repaired.
Game identity, teams, date, source completeness and one explicit starter per side
are checked independently.

The candidate extends the existing Ridge inputs with fourteen goalie features:
shrunken save performance over 35 and 10 prior appearances, observed shots,
rest, recent workload, appearance count and unverified-appearance count for each
side. All form uses strictly earlier NHL league days. Shrinkage uses earlier
league save performance with fixed strengths of 300 and 100 shots. The two Ridge
pipelines fit identical earlier game cohorts; the candidate receives the extra
features. The final frozen pipelines fit 29,839 supported games through November 1.
Individual skater lineup effects and injuries are not part of this model.

## Result and decision

On the 3,906 earlier validation games, incumbent/candidate exact-score accuracy was
6.861%/6.784%, and score MAE was 1.41628/1.42204. Poisson deviance, five-plus Brier
and joint log loss also worsened. The paired candidate exact-score gain interval
was approximately −0.394 to +0.231 percentage points. No replacement qualified.

On the later 1,312-game historical test, exact-score accuracy was 7.088%/7.393% and
MAE 1.42759/1.42264. The later test cannot override the earlier failure. These
historical periods were previously examined, and historical availability of the
starter inputs was not established. Better future accuracy remains unproven.

## Live research path

The application refreshes current-season goalie summaries at most hourly. Only
fresh official roster confirmations observed before puck drop can supply live
starter identities. A name must resolve to one previously observed player ID;
unknown or ambiguous names withhold the research forecast. Goalies are never
chosen from a season-leader list or from the most playing time.

The first supported, genuinely observed forecast committed 5–15 minutes before
start with both starters confirmed is frozen in `score_horizons`, under the
separate `starter_15_minutes` cohort. It stores the candidate and matched frozen
reference, raw rates, points, fourteen input values, confirmed player IDs, source
timestamps and checksums. Source bytes used by a forecast are archived separately.
The headline pick is not overwritten. Existing generic ledger settlement and
timing exclusions also apply to this cohort.

The candidate report declares a fixed 500-game comparison, at least eight
calendar-week groups, the existing score-quality guards and a positive paired
calendar-week interval. Interim results do not promote it. Goal performance shows
that training is complete and exposes its separate capture/settlement count.
No real confirmed-starter forecast has yet been captured; first live source
availability and prospective calibration remain unverified.

`model.json`, its checksum, the artifact checksum and the implementation fingerprint
protect the frozen candidate. The trainer refuses to overwrite a published model.
The training input snapshot, current caches, captured source snapshots and model
artifacts are included in verified backups.

## Settlement fix and verification

NHL CSV history represented whole goals as floats, while the new ledger resolver
requires integer counts. The history loader now validates finite, non-negative
whole goals and converts them to integers. It rejects fractional goals instead
of truncating them. Existing saved forecasts are preserved.

The targeted run passed 63 backend tests, including seven new starter-model tests.
The 14 goal prediction/performance pages, daily-worker tests, backup/recovery tests,
Python compilation, JavaScript syntax and whitespace checks passed. A runtime
check verified artifact integrity and that changing the goalie changes the learned
rates. That check was hypothetical and recorded no pregame forecast.

Evidence directory: `data/operations/starter-model-20261102T063713Z/`.
Training/evaluation: `data/goals/starters/model.json`.
Continuous progress: `data/goals/starter-progress.json`.
Normal daily Ridge refits can continue; no different headline architecture was
promoted by this pass. Public hosting and physical mobile testing were not done.

Activation verification preserved all 678 pregame picks, 402 first-live picks and
81 revisions, as well as the original probability protocol. The initial health
probe observed a temporary feed delay; readiness recovered and the full probe
passed at 09:31 UTC on November 2. Safari visibly showed the trained starter-aware
research counter alongside the unchanged headline picks. No Safari tabs or windows
were closed.
