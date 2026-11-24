# Official lineup collection and prospective probability validation

Implemented November 2, 2026. The score architecture remains Ridge. The normal
daily refit advanced its data cutoff to November 1; this change does not establish
better future accuracy or eliminate repeated 3–2 predictions.

Follow-up: [starter-aware model training and research deployment](GOAL_STARTER_MODEL.md)
completes a trained goalie-aware candidate and its separate matched-cohort capture
path. It failed earlier validation and is not the headline model. Full skater
lineup effects and proven prospective accuracy remain unfinished.

## Official pregame evidence

`nhl_pregame.py` collects official NHL playing-roster reports in the 90 minutes
before a verified scheduled start, at most once per minute per game. The parser
checks the regular-season game ID, report number, date, both teams, the starter
legend, and exactly one explicitly marked starting goalie plus five starting
skaters on each side. It also retains the complete playing roster. These starting
skaters are the opening lineup, not all even-strength line combinations or an
injury report. Goalie comparison leaders never establish a starter.

Unpublished reports remain unavailable. Failed or withdrawn reports supersede
previous confirmation, and observations expire after five minutes. Reports seen
after the scheduled start, with started/final status, or against a postponed or
unconfirmed fixture are withheld. Raw reports, source, parser version, checksum
and observation times are retained privately in `pregame_inputs`; existing
landing/boxscore archives are preserved. Late historical downloads cannot be
backfilled as pregame observations.

The website displays fresh confirmed names and their source when present. It
explicitly states that these newly collected lineups are **not yet model inputs**.
Training a starter/lineup-sensitive score model still requires timestamped input
coverage, stable player identity/features and chronological evaluation. No player
effect or goalie adjustment has been invented to bypass that requirement.

## Separate near-start forecasts

`score_horizons` is an additive version-2 goal-ledger migration. The existing
`score_picks`, `score_live` and revision records retain their original payloads,
capture times and release attribution.

Two independent windows capture the first supported forecast actually observed
45–60 minutes and 5–15 minutes before the verified scheduled start. Commit-time
checks reject missed windows and late inference. Each record freezes the current
release, rates, point, reference distribution, candidate distribution and input
evidence. Missing earlier windows are not reconstructed. Timing/identity changes,
postponements and cancellations exclude a record permanently; verified score
corrections update its outcome without changing the forecast.

## Locked probability trial

`nhl_probability_trial.py --declare` created
`data/goals/probability-trial.json` at **2026-11-02 06:11:10 UTC**, SHA-256
`b4cb51aa0ca7161a30634a1528b9d6aff9d3a99e8ee26ef88aa2b4047842b1dc`.
Its nine bounded joint-score corrections were fitted to out-of-fold Ridge rates
for 2023–24, 2024–25 and 2025–26, each generated using strictly earlier seasons.
The correction, implementation fingerprints and training-prediction fingerprint
are frozen before the prospective games. Historical periods were previously
examined; this is not a new blind historical accuracy claim.

The primary cohort is the first **500 eligible 5–15-minute forecasts**, ordered
by verified scheduled start and game ID. The 45–60-minute cohort is descriptive.
Both methods retain the same Ridge point score. Evaluation checks joint log loss,
five-plus Brier, exact-score/event reliability bins, shutouts, seven-plus totals
and actual coverage of the per-team 80% model ranges. Score support remains
unbounded; omitted integration mass is controlled.

The final comparison waits for all 500 outcomes and requires at least eight
calendar-week groups. Paired week-cluster bootstrap intervals use 2,000 draws,
seed 42 and 97.5% intervals for the two co-primary proper losses; both upper
bounds must be below zero. Interim results cannot promote the candidate. There
is no automatic promotion or promise that it will pass. Probabilities remain
labelled unverified until adequate prospective evidence is reviewed.

The earlier **200-game Ridge-versus-baseline score trial** is unchanged and is
reported separately. Its rules and original captures are not repurposed for the
probability comparison.

## Continuous operation and checks

The supervised local service's existing input and NHL goal workers run without
browser traffic. They collect source observations, freeze new windows, resolve
results and refresh `data/goals/probability-progress.json` at most once a minute.
The website exposes near-start progress on Goal performance. Readiness reports
stopped/overdue input workers and persistent failed source checks; a throttled
poll cannot clear a failure before a successful retry. Backups include the new
ledger, trial protocol and every release referenced by a horizon forecast.

The targeted backend pass ran 66 tests. The 14 goal pages and shared page checks,
source compilation and JavaScript syntax checks passed. Tests include source
identity, starter markers, stale/withdrawn observations, persistent failures,
capture boundaries, protocol checksums, fixed-cohort isolation, preserved picks,
outcome corrections, probability math and backup recovery.

Implementation/test evidence:
`data/operations/goal-input-probability-20261102T050109Z/`.
The collector has not yet observed a live pregame report in these new windows.
Future games must occur before the new trial can establish anything. Automatic
assistant wake-ups are unavailable in this session; the **application workers**
provide the continuous collection/evaluation loop. Physical mobile testing,
commercial third-party data licensing and public hosting are outside this pass.
