# Remaining goal audit gaps — October 28, 2026

The five follow-up gaps now have code safeguards and regression checks. The six
original fixes are retained. Deployment and frozen-record verification are in
the directory recorded by `data/operations/goal-remaining-fixes-current.json`.
The restarted port-8000 service passed health/readiness. All 242 original pregame
and 90 first-live payloads, capture times and starts match the pre-change snapshot.

1. **Set formats:** new tennis/table-tennis score models require verified best-of
   metadata for fitted/evaluated games. Each evaluated fixture uses its own format.
   The shared pregame/live decoder considers every legal result for that format,
   so a rare legal score need not have appeared previously. At 0–0 it returns the
   same result before and during play; completed sets constrain later results.
   Finished winning-set scores wait for confirmed final status. Volleyball uses
   its established best-of-five format. Set sports use a new model policy.

   ATP/WTA score forecasts are withheld: none of the stored 7,329 ATP or 11,550 WTA
   matches has verified format metadata. The sampled ESPN Vienna/Basel feed sets
   `format.regulation.periods` to five even for completed two-set wins. This field
   is deliberately not treated as best-of-five. Only explicit integer `bestOf`
   metadata is retained, with unavailable formats shown as unavailable. Existing
   tennis picks remain in the ledger and performance history; the board does not
   show an unverified legacy pick as a valid new forecast. Restoring tennis score
   forecasts requires a verified format source and sufficient supported history.

2. **Mixed releases:** the existing per-model results were verified in both page
   modes. Pooled daily counts are now explicitly labelled “All saved models.”
   Learned-live cohorts distinguish both contributing model releases. Existing
   live records without separate attribution fields retain their original
   metadata; their provenance is not retrospectively invented.

3. **Backups:** the SQLite backup snapshot supplies all model references from
   pregame picks, first-live forecasts and archived revisions. Every referenced
   release includes its report, model, history and test predictions; archived
   artifacts are integrity checked as well as active releases. Separate pregame
   and live release references are included. Unsafe release identifiers, corrupt
   artifacts and missing references fail backup validation. Secret exclusion,
   active-manifest race checks and recovery into an empty directory remain in place.

4. **Live-data refreshes:** the exact live snapshot bytes are hashed into NHL's
   fit signature, passed unchanged to training and archived with the release.
   Changing only the snapshot file invalidates the fit cache. Reports record the
   input hash; backup verification also checks the archived snapshot content.

5. **Live attribution:** the board passes the active learned-live release to the
   live calculator. Forecasts record `pregame_model_version` and
   `live_model_version`; `model_version` identifies the learned-live release when
   that model is used. Rate fallback remains attributed to the pregame model.
   A learned model without a release identifier is rejected. The current NHL
   learned-live candidate still fails validation and stays disabled.

Verification includes 88 backend tests, 14 goal-page checks, operational and daily
cycle checks, reproduced staged-model test metrics and a real backup/restore
check covering all 19 ledger-referenced releases. Regression cases include mixed
best-of formats, an older frozen pregame release with a different active live
release, unchanged-history snapshot refreshes and corrupt historical backups.

The active NHL ridge release is `5572dd784d0d4ac886fb8d8180a24155`: 6,239 historical
test games, 7.31% exact full-match accuracy. Volleyball's active format-policy
release is `6892e4b1ba424587b4a670fe7ac15dda`. This work does not establish improved
future accuracy. No fresh blind accuracy trial or complete provider reconciliation
was performed; missing starter, injury, lineup and expected-goals inputs remain.
