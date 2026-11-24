# NHL exact-score hardening — November 3, 2026

New NHL goal forecasts are withheld until fresh official starters and both scratch
lists, verified player features and a qualified exact-score model are available.
The correlated player-aware candidate was trained and evaluated, **failed the
earlier validation gates, and was not activated**. The separate winner model is
unchanged. Original score picks, goal-count tracking picks and frozen research
protocols are retained; the stricter policy has its own ledger cohort.

## Executed recovery audit

The persisted audit records the November 2 19:48:55 UTC → November 3 04:07:53 UTC
probe gap, covering starts for games 2026020232–235. Recovery downloaded official
reports but explicitly classified these as retrospective. It cannot recover an
unobserved pregame publication or invent its timestamp. Existing genuinely
timestamped observations remain in the original account database.

`nhl_telemetry.py` persists collection attempts/completions, gaps, response hashes,
source payloads and observation times in `data/goals/telemetry.sqlite3`. Startup
imports recent probe gaps; later collection gaps trigger catch-up of affected
league days, current fixtures and tomorrow's fixtures. Historical catch-up resumes
one league day per cycle. Source failures and unfinished recovery keep the gate
closed. Every fixture's five sources must be observed before its verified start
and within five minutes; the heartbeat must have completed within three minutes.
Withdrawn, final, mismatched, rescheduled and corrupt reports cannot pass.

The existing minute probe and supervised process remain. Idle-sleep prevention
now uses `caffeinate -is`, covering battery and AC idle sleep. Shutdown, lid closure,
power exhaustion, missing network and time before login can still interrupt a Mac.
These controls do not provide an always-on hosting guarantee.

## Player features and exact-score distribution

The candidate adds 32 features to the existing 70-input control: confirmed-goalie
save form and workload; active skaters' prior xG/scoring contributions; missing
previous skaters' contributions; roster continuity; team xGF/60 and xGA/60;
high-danger xGF/60 and xGA/60; and retained defensive-pair shared ice time.
Availability effects are learned from these covariates, not assigned arbitrary
injury multipliers. Fresh official team rosters resolve playing-roster names and
numbers to stable player IDs. Unknown identities withhold inference.

Goalie form excludes the current league day. Skater and team statistics use only
earlier games and rolling windows. Shot models are verified by checksum and must
be fitted before the season they describe. Full regulation xG/60 uses 60 minutes
of completed regulation, **all strengths**, not claimed 5-on-5 exposure. High
danger is explicitly defined as an internally estimated shot xG of at least 0.20;
this is not a licensed external high-danger/GSAx standard. Defensive pair minutes
come from official overlapping shifts. Incomplete/invalid charts remain missing.
Official scratches establish participation, not a medical diagnosis or tonight's
full line combinations; neither is invented.

`nhl_exact_distribution.py` builds correlated regulation goals using a shared
Poisson component whose intensity varies with forecast pace. It retains regulation
ties and redistributes their mass through separate earlier-fitted overtime and
shootout resolution probabilities. The final score maximizes the joint exact-score
probability. Every strict forecast contains that probability, its expected absolute
goal error per team, phase probabilities, feature inputs and source checksums.
These probabilities are model estimates; prospective calibration is unproved.
Live score forecasts are also withheld pending a separately validated live model.

## Actual nested walk-forward result

The inner prior season selects Ridge alpha (10 or 100) and shared intensity
(0, 0.10 or 0.25) by joint exact hits, then joint log loss. Each outer season
uses only earlier training/tuning seasons. The reference is refitted on the same
earlier date boundary and evaluated on the identical verified-game cohort.

Across the 2022–23, 2023–24 and 2024–25 outer validation seasons, 3,845 matched
games produced **6.788% exact hits for the candidate versus 6.892% for the control**.
Goal MAE was **1.42081 versus 1.41456 per team**, and joint log loss also worsened.
The paired week-block bootstrap 95% exact-hit gain interval was **−0.770 to +0.522
percentage points**. Complete historical defensive-pair features and demonstrably
pregame availability were not established. All five qualification checks failed.

The later, previously examined 2025–26 period contains 1,282 matched games:
candidate/control exact hits were 7.644%/6.942%, but candidate MAE and joint loss
were worse. This later result cannot override the earlier rejection. Historical
playing rosters are retrospective conditional inputs, not proved pregame inputs.
No accuracy improvement or blind-test claim is made.

Candidate release: `901db5d368ac4519ae53a206c78386f3`. The report, model, immutable
input matrix and paired predictions are stored together in its release directory.
Source fingerprints and input/artifact checksums are recorded. A source change
during validation aborts publication. Activation refuses a failed, stale or altered
candidate. There is no `data/goals/exact/active.json` for this rejected candidate.

## Runtime and reproducibility

The normal NHL worker collects telemetry before attempting strict forecasts;
the separate training worker refreshes completed player/shift history. Gate failures
do not prevent final-score settlement. A final source/timing check after obtaining
the database write lock prevents stale or late captures. The first strict forecast
is immutable under `strict_exact_first_v1`; later current forecasts identify that
first tracking pick. Older `goal_count_first`, original/live records and protocols
are not rewritten or reused. Earlier probability/starter cohorts are explicitly
marked suspended by the new policy, rather than silently repurposed.

Backups include the telemetry database, feature/shift sources and derived state,
shot-model artifacts and any active/ledger-referenced exact release. Exact-release
input checksums are checked during recovery verification. Readiness reports
telemetry separately from whether a qualified exact model is active.

```sh
.venv/bin/python nhl_exact.py --collect --dry-run --output data/operations/nhl-exact-new-run
.venv/bin/python nhl_exact.py --evaluate --output data/operations/nhl-exact-new-study
.venv/bin/python test_nhl_exact.py
```

The executed dry-fire report covers 15 upcoming fixtures. **All 15 were blocked**:
fresh official playing rosters were unavailable and no new model qualified. The
JSON records each fixture, the full feature schema, observed-source hashes/times,
blockers, and explicit null score/probability/error fields. No fabricated forecast
or new performance result was created. A request for zero missing telemetry cannot
make a provider publish unavailable data or recover observations missed while off.

Evidence directory: `data/operations/exact-hardening-20261103/`.
Important files: `telemetry-audit.json`, `history-collection.json`, `dry-fire.json`,
`walk-forward.json`, `walk-forward.log`, test logs and backup verification.
