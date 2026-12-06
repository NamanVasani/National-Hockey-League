# Six goal prediction fixes — October 28, 2026

All six requested fixes are implemented and active in the local service on port
8000. The original saved forecasts remain unchanged for honest comparison.

1. **NHL dates:** `score_day` supplies one league-day convention to feature
   construction, chronological splits, training eligibility, inference and
   historical live-state splits. It distinguishes statistics noon timestamps from
   actual legacy UTC starts. Fixture and ledger timestamps remain UTC. New NHL
   forecasts record their separate `feature_date`; NHL uses policy
   `nhl_league_day_score_35_v3`, while other sports retain their existing policy.
2. **Live probabilities:** candidate scores are evaluated as remaining goals above
   the fixed current score. Both rate-based and learned remaining-goal paths use
   this calculation. The reproduced 5–4 example now yields 5–4 rather than 6–5.
3. **Excluded forecasts:** the board reads saved exclusions and hides rejected
   pregame predictions. It also verifies capture precedes the corrected start
   before exposing the saved-before-match label.
4. **Worker recovery and health:** a missing live model returns an unavailable
   result. Competition errors are isolated and retried. The goal worker is
   registered and supervised; `/ready` reports stopped workers, stale progress and
   NHL cycle failures. A delayed NHL feed is reported after both fixture days are
   attempted, so today's outage does not block tomorrow's capture.
5. **Write deadlines:** new captures acquire `BEGIN IMMEDIATE` before the final
   start check. Inserts and legacy replacements roll back if the write crosses
   the applicable start deadline. The real SQLite contention regression leaves
   no late prediction row.
6. **Football added time:** at minute 90 or extra-time end, an unverified remaining
   duration suppresses a new live forecast. The current score is not silently
   saved as a zero-time forecast while the feed still says live.

Validation completed:

- 27 goal tests, including regressions for every requested issue.
- 54 existing backend tests, operational checks and daily-cycle checks.
- 14 goal pages, the shared NHL page checks and 54 sport/module page combinations.
- Saved test-metric reproduction, legal non-tied NHL scores and real artifact
  inference against the newly trained date-policy release.
- Successful local `/health` and `/ready` checks after restart.
- All 239 pre-existing pregame payloads and all 88 first-live payloads, their
  scheduled starts and capture times match the pre-change SQLite backup.

Activated release: `0fb7017512974af48bf222e8d8b370a9`. The ridge model fits 29,818
supported matches through October 27. Its chronological evaluation is 6,239 games
with 7.31% exact full-match accuracy and 1.421 goals MAE per side. The learned-live
candidate still fails validation and remains off. Changed calendar grouping and
test dates prevent interpreting the difference from the earlier 7.21% as a
controlled accuracy improvement.

Detailed backups, candidate reports, source diffs and deployment verification are
in the directory recorded by `data/operations/goal-six-fixes-current.json`.
`verification.json` records the active release, readiness and preservation checks.

These are correctness fixes. They do not add the missing starter, injury, lineup
or expected-goals inputs, and no fresh blind accuracy trial was run. Existing
frozen forecasts retain their original model version; new forecasts use the
corrected model.
