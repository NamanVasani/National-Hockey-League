# Goal performance accuracy counters

The Goal Performance module now shows overall total predictions, correct, wrong,
pending, not-scored and exact-score accuracy, alongside the selected day's results.
Overall totals do not change when browsing a different day. Accuracy is
`correct / (correct + wrong)`; pending and excluded records do not enter its
denominator. With no finished predictions it shows a dash and an explanation.
A correct result requires both teams' final goal counts to match exactly.

The NHL module now shows only current whole-goal estimates, starting with the
November 2 NHL game day (the first matches start November 3 in India). This fixed
cutoff does not reset daily. Earlier dates are blocked in the page navigation,
and older exact-score/live choices and historical model metrics are removed from
this module. Earlier records remain archived in the database; original records
and the fixed probability/starter research cohorts are unchanged.

New whole-goal forecasts are saved in the existing `score_horizons` ledger under
`goal_count_first`, beginning November 2, 2026 at about 18:25 UTC. The first
supported estimate actually captured before the verified start is immutable.
Later displayed estimates can change, but the card identifies which first saved
whole-goal forecast performance will grade. No completed historical games are
backfilled with this new decision rule.

Capture checks eligibility, legal integer scores and the deadline again after
the database write lock is acquired; a commit crossing the start is rolled back.
Settled/excluded tracking records cannot be reused. The existing outcome resolver
updates final scores and excludes changed/cancelled fixtures. The normal NHL
worker captures and settles records without requiring the browser to stay active.

The current-only page was refreshed and verified in Safari: 15 new whole-goal
predictions were pending, including Colorado–Chicago 4–2. The original records
remain archived, but are excluded from this view and its accuracy. Four pending
games belong to the first game day. Accuracy remains unavailable until verified
finals arrive. These are observed counts, not proof of future accuracy.

Validation passed 56 backend tests and all 14 goal-page combinations, plus
targeted checks for immutable capture, outcome grading, day-versus-overall totals,
exclusions and missing finished games. Existing saved payloads and protected
model/trial files were verified unchanged. Live JavaScript/CSS matched the tested
files. Health/readiness passed, and a fresh backup passed recovery verification.
Remote CI and physical mobile testing were not run.

Evidence: `data/operations/goal-performance-accuracy-20261102/verification.json`.
The subsequent current-only cutoff and preserved archive were checked in
`current-only-v16.json` in that same directory; all 14 page combinations and three
targeted cutoff/capture/API tests passed.
