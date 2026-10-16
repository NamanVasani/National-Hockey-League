# NHL pregame win predictor

This project predicts the probability that the home team wins a completed-schedule NHL
regular-season matchup. Every model feature must be available before puck drop. Playoff,
preseason, in-game, and postgame-only information is outside the current prediction contract.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install pip==26.2 setuptools==83.0.0
python3 -m pip install -r requirements.txt
```

The legacy CSV files remain unchanged in the project root. To combine them with completed
regular-season data from the official NHL statistics API:

```bash
python3 update_data.py
```

The updater writes only the four files used by the model to `data/processed/`. It validates
season IDs, response type and size, required fields, duplicate keys, game/team relationships,
and writes files atomically.

Train, evaluate, save the model, and predict a matchup:

```bash
python3 NHL.py --data-dir data/processed --home COL --away VGK
```

Or predict every not-yet-started regular-season game on the official live schedule:

```bash
python3 update_data.py
python3 NHL.py --data-dir data/processed --schedule-date 2026-10-05
```

Start the local website:

```bash
source .venv/bin/activate
python3 update_data.py
python3 NHL.py --data-dir data/processed
python3 app.py
```

Open `http://127.0.0.1:8000` in a browser.

Create an email/password account on the access page, then sign in to open the dashboard. Passwords
use PBKDF2-HMAC-SHA256 and sessions are stored server-side in `data/iceedge.sqlite3`. To activate
the included Google and Apple buttons, set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
`GOOGLE_REDIRECT_URI`, `APPLE_CLIENT_ID`, `APPLE_CLIENT_SECRET`, and `APPLE_REDIRECT_URI`.
Apple's return URL must be a registered HTTPS domain; its client secret is Apple's signed JWT.

The first abbreviation is the home team. A prediction is a model estimate, not a guarantee or
betting recommendation. Treat results as current only when the printed data cutoff is recent.
Until a confirmed starter feed is added, goalie form uses the team's most recent starting goalie.

The browser polls every 15 seconds while visible. Live Scores (/live) shows scores, periods,
clocks and goals. Prediction/performance polling includes the saved score ledger in the same response.
The standard `python app.py` command now uses Waitress. See `deploy/README.md` for the isolated
20000-session check and the remaining public-hosting validation.
Match Schedule (/schedule) browses past and future fixtures without picks.
Match Predictions (/predictions) shows saved pregame picks and changing in-game estimates.
Will My Team Win? (/my-team) preserves the custom matchup predictor. Estimates use a separate
score/time/goal-state ML model trained on historical play-by-play, not the pregame model.
Its early 43-game current-season evaluation is not evidence of guaranteed winner accuracy.
Final results resolve to 0% or 100%; they are outcomes, not successful predictions.

The server checks results every 15 seconds even without an open browser. It waits for a whole NHL
game day and all official statistics, preserves historical seasons, retrains and verifies the model,
then activates matching data/model files through one manifest swap. Partial current-day results are
excluded until that entire day finishes. Midnight and startup catch up earlier unfinished learning.
Tomorrow forecasts stay locked until that game day begins and prior-day learning succeeds. Set
`ICEEDGE_AUTO_LEARN=0` to disable learning. Validated releases stay under `data/releases/`;
`data/active_model.json` records current/previous releases, with startup fallback if verification fails.
Back up these files with SQLite and archive older unused releases as disk usage grows.

The pregame truth ledger freezes the model's first pick for each game in SQLite. It shows
`PENDING` while the game is upcoming or live, then `TRUE` or `FALSE` after the official final.
The changing live estimate never overwrites this record. A game first discovered only after it
ended is marked `NOT SCORED` so historical accuracy cannot be backfilled after the result is known.
New pregame picks store the verified model SHA-256 alongside the probability. A permitted
refresh of an unplayed pick updates both together. Existing picks with unknown model provenance
remain unknown; their original probabilities and results are not reconstructed. The private
prospective report includes metrics per recorded model and a count of scored games without a
model version, so results from different releases are not mistaken for one model's evaluation.

The web server verifies the model's generated SHA-256 companion file before loading it. If either
`nhl_model_final.joblib` or `nhl_model_final.joblib.sha256` is missing, rebuild with `NHL.py`.
The server intentionally binds only to `127.0.0.1` or `localhost`; it is not a production internet
server.

For production, run `python3 production.py` to use Waitress with the same routes and daily worker.
See `deploy/README.md` for HTTPS and OAuth registration. The server reads a private `.env` file;
`.env.example` lists its settings. Existing environment variables take precedence.
Run one server process against the database and model manifest.

Daily game-data updates, retraining and saved predictions run inside that process;
they do not require a code redeploy. Hosting must keep the worker running and retain
the private `data/` directory across restarts and releases. Verify the chosen host's
runtime, storage and build limits before choosing a plan. Public HTTPS, registered
sign-in providers and real email delivery need checks on the deployed origin.

Choose a previous game day on the live board or click its daily score to see saved picks and results.
`/predictions?day=2026-10-05` is a direct link example. Live/final boards cover the last 30 days;
the team archive retains all regular-season records present in the dataset. Picks first captured
during or after a game are not scored as pregame predictions. Score totals retain all recorded days.

## Verified results

The current compatible artifact uses strictly previous-game goalie information and matches
the website's season-start form. Configuration selection uses probability log loss on 2024–25;
the revisited 2025–26 historical check is 54.47% winner accuracy (ROC-AUC 0.556, log loss 0.68997).
The early 43-game 2026–27 check is 60.5%, too small to establish reliable future accuracy.
Previously inspected seasons are not fresh blind tests. These figures do not support advertising
70–80% pregame accuracy. The separate research live-state task uses score/time information.

`python improve_models.py --folds 6` privately compares declared recent-data and feature-ablation
candidates against the all-history reference, selecting on earlier validation only. These
alternatives did not improve pooled historical performance and were not deployed. The daily
worker records genuine live estimates and refreshes private prospective reports after result
counters/date changes. Existing picks are preserved across restarts; future results are unknown.

`python research_strength.py --folds 6 --fetch-results` tests 11 additional configurations:
30/82-game scoring and defensive balance, regulation form, shot-weighted team goaltending,
rest indicators, offseason-regressed ratings, recent training and histogram gradient boosting.
The first run caches official regulation/shootout results; later runs can omit `--fetch-results`.
New downloads preserve result types and total goalie shots faced. Research repairs older missing
fields in memory, verifies official scores/winners against the source, and never modifies active
data, models or saved picks. Private reports are `data/evaluations/strength_report_f6.json` and
`strength_predictions_f6.csv`. Selection uses earlier validation loss and refits before each
held-out season; these are revisited historical tests, not fresh prospective evidence.

The Oct 8 study covered 7,419 games across six seasons. Selected candidates achieved 59.81%
winner accuracy versus 59.79% for the fixed logistic C=0.1 research reference; probability log
loss improved from 0.66451 to 0.66211. Latest-season accuracy fell to 53.40% versus 54.32% for
that reference, so no candidate was activated. Only 327 of 1,021 NHL game days reached 70%.
The descriptive subset with estimated winner probability at least 70% achieved 73.93% over
863 games but covered only 11.63% of the schedule; it is not all-game accuracy, a deployed pick
filter, or a future/daily guarantee. The existing artifact uses its own validation-selected
configuration, so the fixed research reference is not the deployed artifact.

## Data and evaluation rules

- Source: official NHL JSON statistics endpoints under `https://api.nhle.com/`.
- Unit of prediction: one regular-season game.
- Target: home-team win, including overtime or shootout wins.
- Split: chronological only; future seasons are never shuffled into training.
- Baselines: home-team prior and pregame Elo.
- Primary probability metrics: ROC-AUC, log loss, Brier score, and calibration error.
- Generated CSVs and model files are ignored by Git; retain provenance and backups separately.

Only load `.joblib` model files created locally by this project. Joblib uses Python pickle and
can execute code when loading an untrusted artifact.
