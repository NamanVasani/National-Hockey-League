# IceEdge: NHL game winner predictor

A local web app that predicts the probability that the **home team wins** an NHL regular-season
game, records every pregame pick before puck drop, and later scores those picks against official
results. Built with Python (pandas, scikit-learn), a small standard-library web server (Waitress)
and a plain HTML/CSS/JS front end.

## Live results so far (honest)

| Through 2026-12-05 | Accuracy | 95% range |
|---|---|---|
| **IceEdge live pregame picks (379, frozen before puck drop)** | **59.1%** (224-155) | 54.1-63.9% |
| What the model's own probabilities predicted | 58.3% | - |
| Always pick the home team (same games) | 52.0% | - |
| Held-out 2025-26 backtest (1,309 games) | 55.0% | 52.3-57.7% |

The first two weeks ran hot (64.6%) and later weeks cooled to about 54%. That fits normal luck
around a ~58% model: the windows overlap, p ≈ 0.12. Part of the cooler stretch came from picks
saved while the host's network was down. Those picks were never re-made with fresh inputs, and
that is now fixed. Calibration holds: picks the model rated 65%+ won 78% of the time. Full analysis:
[`docs/LIVE_PERFORMANCE_CHECK.md`](docs/LIVE_PERFORMANCE_CHECK.md). Hosting checklist:
[`docs/DEPLOY.md`](docs/DEPLOY.md).

## Quick start (3 commands)

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python update_data.py && .venv/bin/python NHL.py --data-dir data/processed
.venv/bin/python app.py          # then open http://127.0.0.1:8000 and create an account
```

## Architecture

```mermaid
flowchart LR
    A[api-web.nhle.com<br/>schedule, scores, club schedules] --> U[update_data.py<br/>validated downloads, retries, fallback]
    B[api.nhle.com/stats<br/>team + goalie game reports] --> U
    L[Legacy Kaggle CSVs] --> U
    U --> P[data/processed/*.csv]
    P --> M[NHL.py<br/>features + chronological train/validate/test]
    M --> J[(model .joblib<br/>+ sha256)]
    J --> S[app.py server<br/>Predictor, schedulers]
    U --> S
    S --> DB[(SQLite: users, sessions,<br/>frozen pregame picks)]
    S --> W[web/ dashboard<br/>today, predictions, history, live]
```

## Model and honest results

Features (all known before puck drop): 10-game rolling team form (goals, shots, special teams,
faceoffs, turnovers, blocks, wins), season win %, rest days, tie-aware Elo, and the most recent
starting goalie's rolling save %. Home/away is encoded by taking home-minus-away differences.

Protocol: train on every season before 2024-25, choose the model on 2024-25, then evaluate **once**
on the later 2025-26 season (1,309 games). No shuffling; test results never select the model.

| Model (2025-26 held-out season) | Accuracy | Log loss | Brier | ROC-AUC |
|---|---|---|---|---|
| Always pick the home team | 52.2% | - | - | - |
| Training home-win rate (constant) | 52.2% | 0.693 | 0.250 | 0.500 |
| Elo only (fixed Elo formula) | 52.7% | 0.700 | 0.253 | 0.545 |
| Elo difference, logistic fit (fairer Elo baseline) | 53.4% | 0.691 | 0.249 | 0.545 |
| **Production ensemble (logistic regressions + gradient boosting)** | **55.0%** | **0.690** | **0.248** | **0.558** |
| Study: production + goal/shot differential, EWM form, back-to-back, venue win %, margin Elo (logistic) | 54.2% | 0.687 | 0.247 | 0.568 |

**What this means.** NHL games are close to coin flips (goaltending variance, overtime and
shootouts), so even strong public models usually land in the mid-to-high 50s. Our model beats
"always pick home" by 2.8 percentage points, but on one season of 1,309 games that edge is
**not yet statistically conclusive**: the paired bootstrap 95% interval is -0.1 to +5.8 points
(vs the logistic Elo baseline: +1.6 points, interval -0.4 to +3.7). The model's accuracy itself
has a 95% interval of 52.3%-57.7%. Its probabilities are slightly better calibrated than every
baseline (lowest log loss and Brier). The production row is re-computed inside the study by
re-fitting a clone of the deployed estimator with the same protocol, and it matches the numbers
stored in the deployed model bundle exactly.

The extra-feature study (`research/win_model_study.py`, results in `docs/model_study.json`) gave
better probability quality (log loss, Brier, AUC) but *lower* accuracy (-0.8 points, interval -3.0 to +1.2), so it was **not shipped**:
the promotion rule requires no regression on any headline metric. The app's `/api/model-info`
endpoint shows the live model's own test numbers.

## Live data notes (December 2026)

* The NHL statistics API `/game` endpoint now rejects the `season=` filter with HTTP 400
  ("Invalid filter"). `update_data.fetch_season_games` detects this and rebuilds the same season
  registry from the 32 official club schedules on `api-web.nhle.com` (verified identical rows),
  failing closed if any club schedule is missing.
* Temporary provider errors (429/5xx) are retried briefly; HTTP 400 is never retried.
* If the feed is still unavailable, the app shows a clear message instead of a raw HTTP error,
  and saved predictions stay unchanged.
* The 2026-27 regular season has 84 games per team (1,344 games).

## Limitations

* Accuracy is modest (about 55%); treat outputs as estimates, not betting advice.
* Upcoming starting goalies are not confirmed; the last known starter is used.
* No injury, travel distance, or betting-line data.
* Depends on unofficial NHL endpoints that can change without notice (as happened in late 2026).
* Single-machine deployment (SQLite); see `deploy/README.md` for hosting notes.

Older project reports were moved from the repository root to `docs/reports/`.

---

## Detailed project notes


Latest NHL audit and measured model trials: [NHL_AUDIT_2026-11-05.md](docs/reports/NHL_AUDIT_2026-11-05.md).

NHL **goal-score** forecasts now use a fail-closed exact-score path. Fresh official
starters, both scratch lists, player-feature coverage and a qualified model are
required; saved older estimates are never used as a current fallback. The new
player-aware correlated regulation/OT/SO candidate failed walk-forward validation
and remains inactive. Winner predictions remain a separate model. See
[NHL_EXACT_HARDENING.md](docs/reports/NHL_EXACT_HARDENING.md) for recovery, source limitations,
validation results and the executable dry-fire report.

Goal / point forecasts are available at `/goal-prediction`, with their separate
performance module at `/goal-performance`, for all seven existing sports and 31
competitions. The score board uses actual fixtures, displays integer scores only,
and refreshes every 15 seconds while visible. Live estimates condition the historical
model on current scores and clocks; live accuracy is recorded separately. No manual
matchup form or prediction ranges are shown. Train from the project's collected CSV/API history with
`.venv/bin/python goal_prediction.py --all`. The server then checks refreshed
history hourly and freezes upcoming score forecasts independently of winner picks.
Tennis, volleyball and table tennis predict sets because rally points are absent
from the connected history. See [GOAL_PREDICTION.md](docs/reports/GOAL_PREDICTION.md) for each
current NHL evaluation, archived competition results, the 30–35-match recent window and
API connections. Ten competitions lack enough participant history for the new score policy.
The requested greater-than-60% exact-score accuracy was not achieved.

NHL score features use the league game day consistently across training and
prediction. Live estimates condition on remaining goals; excluded pregame picks
are hidden, saves recheck the start after obtaining the write lock, and `/ready`
monitors the goal worker. Football waits when remaining added time is unknown.
Original saved predictions stay frozen for later comparison.

This project predicts the probability that the home team wins a completed-schedule NHL
regular-season matchup. Every model feature must be available before puck drop. Playoff,
preseason, in-game, and postgame-only information is outside the current prediction contract.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install pip==26.2 setuptools==84.1.0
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
Tomorrow forecasts appear when that NHL game day begins. Pending learning or unavailable
prior-day results never block pregame capture: the last verified model supplies picks,
with the model data cutoff shown. Set
`ICEEDGE_AUTO_LEARN=0` to disable learning. Validated releases stay under `data/releases/`;
`data/active_model.json` records current/previous releases, with startup fallback if verification fails.
Back up these files with SQLite and archive older unused releases as disk usage grows.

NHL coverage is a project requirement: every official regular-season fixture must be
attempted before its scheduled start, independently of browser visits. The worker retries
every 15 seconds, captures today and tomorrow before slower result checks, accepts
both future and warmup (`PRE`) feed states, and continues with
other games if one prediction fails. It never labels a post-start capture as pregame.
The predictions page displays saved-pick coverage, missing game IDs, the data cutoff and
links to NHL.com game pages. An omitted date in a provider response is a feed error,
not an empty schedule. Keep the server running with network access; downtime or provider
outages can still prevent capture. Unsupported game types are outside this model's contract.

Tomorrow's picks are captured privately and remain hidden until their NHL game day.
The database rechecks fixture start times after acquiring its write lock; delayed captures
are excluded and started picks cannot be refreshed. A game without a genuine pregame
record shows its actual score and `NOT SCORED`, without a reconstructed prediction or
a retry notice after start. Its completed outcome still belongs in training history.

Run `.venv/bin/python check_nhl.py` for live verification against the official current-season
registry: all completed training winner labels, every played game day's schedule and score
boards, current-season archive scores, all 32 team records, module routes, matchup probabilities,
and today's/tomorrow's saved-pick coverage. Prediction-board checks start at the ledger's
supported performance date. The check uses an isolated database copy and verifies that active
picks were unchanged. A missing official outcome or upcoming pick fails the check.
The private result is `data/evaluations/nhl_live_check.json`; this is a data/route check,
separate from Safari interaction checks. Model & data reports the actual historical test
sample count and baseline accuracy when available. Private evaluation honors explicit
ledger exclusions as well as pregame timing.
Interrupted NHL downloads enter the normal feed retry path. Custom matchup forecasts
remain available from the verified model when prior-result checks fail, with a visible
data warning. The live check retries transport failures up to twice and reports them;
missing outcomes, missing picks, invalid probabilities and route failures still fail it.

As of the October 22 NHL game day, the active model is fitted on 19,248 eligible historical
games from 30,387 stored completed games, through October 21. Eligibility requires a known
winner and complete prior-game features; missing historical statistics are not invented.
One upcoming matchup produces one feature row. Recent form uses up to ten prior games
per team (at least three), and the latest known goalie's last ten recorded starts. Season
win rate, rest and Elo add longer-term context. Confirmed starting goalies, injuries and
lineups are not currently inputs. The seven model configurations, their 120 combinations
and a prior baseline are compared using earlier validation loss before test evaluation.
The selected logistic model's revisited 2025–26 accuracy is 54.55%; it is not a guarantee.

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
Season Archive and Team Records also show each game's saved pregame pick and its correct,
missed, pending or not-scored status across sports. Missing picks stay unscored; browsing
history never reconstructs predictions using a newer model or the known result.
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


## Multiple sports

NHL remains the default at port 8000. New sports open in Automatic competition mode:
playing-now matches take priority, then the next verified fixtures. Manual competition
choices stay selected; choose Automatic again to restore the current competition.
Automatic mode survives module navigation and checks for changes in the background.
Unknown or unavailable feeds show a clear notice. NHL's existing defaults are unchanged.
 The sport menu opens Football, Basketball, Tennis,
Volleyball, Table Tennis and Rugby. Every sport shares the authenticated modules; each
has its own visual theme, competition namespace and prediction ledger. The football
dashboard now uses a reviewed six-second cinematic with native playback controls,
reduced-motion support and offscreen/background pause. Its 3840 × 2160 file is an
upscale from a 1344 × 768 generated source, not native 4K. The other four requested
cinematics remain pending: HeyGen exhausted its free allowance, free basketball
candidates failed visual review, and the other free renders returned errors. Their
existing scenes remain. See `web/sport-films/README.md` for provenance.
Individual sports use player records. Football probabilities include draws and target
90-minute results. Reaching extra time or penalties establishes a 90-minute draw.
Prior-match scoring margins use the known completed match score, including extra time.

The new Model & data module shows the training cutoff and chronological evaluation.
Seven declared model configurations (three regularized logistic regressions, two gradient
boosting settings, two histogram boosting settings), all 120 equal-weight combinations
and a prior baseline are compared. Earlier validation log loss chooses the configuration;
the later test period reports performance without selecting the winner. The selected
configuration is refitted on completed history, with checksum-verified private releases.
The same comparison is used by new NHL retraining; older NHL releases remain compatible.

Non-NHL training also compares two blends of the best learned configuration with
the constant-prior or Elo baseline, using earlier validation only. It selects the
highest winner accuracy among configurations whose validation probability error
does not exceed either baseline or the refitted incumbent; log loss breaks accuracy
ties. If no candidate preserves both incumbent accuracy and probability quality,
the incumbent configuration is refitted on corrected history. Ensemble members
keep their outcome names and align probabilities when a training fold lacks a rare
draw. Promotion also requires winner accuracy to match or improve the refitted
incumbent on the same earlier validation games. The later historical test does not
choose or promote these blends.

Public ESPN scoreboards supply the new connected sports. Their coverage and continued
availability are not guaranteed; historical queries can return samples capped by the
provider. Recorded history is not advertised as complete official standings. College
volleyball and Rugby Union are the initial volleyball/rugby coverage. Table Tennis now
has verified official WTT adult-singles archives: 3,700 men's and 3,047 women's results
from 46 events in 2026, with evaluated historical models. It supports collected history,
archives, player records and manual historical-model estimates. Live scores, upcoming
match schedules and automatic pregame picks remain unavailable because a reliable
live-fixture response has not been verified. These limitations are explicit on the site.

Non-NHL models use three expanding forward validation periods, a later untouched test,
and constant-prior and Elo benchmarks. Promotion compares the refitted incumbent on
the same validation cohort and retains the active release on failed checks. New features
are retained only when validation supports them; otherwise the incumbent configuration
is refitted on corrected data. Immutable compressed input snapshots preserve each
release's inference. Corrected policies exclude no-play results, verified cancelled rugby
fixtures and basketball preseason games from the supported training cohort.
Tennis history uses daily scoreboards and reconciles completed collector observations.
Performance shows version, phase, confidence and matched frozen-baseline evidence.
Probability-calibration trials use earlier out-of-fold predictions and are retained only
when forward validation improves; the final test does not choose or promote the model.
Selected sports survive sign-in through a validated local return path.
New genuine live-state observations are collected for future research; no unvalidated
in-game model is activated. Historical tests do not establish future accuracy gains.

Run `.venv/bin/python test_sports.py`, `.venv/bin/python test_sports_repairs.py` and
`ICEEDGE_TEST_PYTHON=.venv/bin/python node test_sport_pages.js` for non-NHL checks.
Run `.venv/bin/python check_sports.py` for offline checks of all 30 active non-NHL
releases and read-only ledger reporting. See `NON_NHL_REVIEW.md` for the October 25
findings, pipeline fixes, remaining model limitations and animation status.
`FOOTBALL_ACCURACY_STUDY.md` records the separate all-match 65% football target
study: expanded isolated history, twenty configurations per competition, later
historical tests and uncertainty. Two of eighteen research selections exceeded
65%; the study did not activate any model. Run `.venv/bin/python research_football.py`
against its collected history to repeat the initial research pass.

`LOKY_MAX_CPU_COUNT=2 .venv/bin/python research_sports.py` searches the active
non-NHL competitions at or below 65% historical accuracy in an isolated copy.
Each competition compares 21 learned configurations, prior/Elo baselines, three
declared pairs of the top validation candidates, and its refitted incumbent.
Winner accuracy selects candidates on three earlier expanding periods; cross-fitted
temperature calibration uses only earlier predictions. Probability-quality guards
still control release eligibility. Only frozen finalists and baselines are evaluated
on the later period; unselected configurations show "Not evaluated" in Model & data.
The command writes `data/operations/accuracy_search_20261026/results.json` and
isolated releases; it does not activate source models or change frozen picks.
Run `.venv/bin/python -m unittest test_research_sports` for its regression checks.
The latest private real-model verification is
`data/evaluations/non_nhl_repair_verification_20261024.json`.

The existing NHL in-game model remains separate. New sports initially provide pregame
models and changing live scores; no untrained in-game probabilities are presented.
Competition models without enough historical outcomes stay unavailable. Visiting a
new supported competition starts a bounded background history/training job.

Refresh a competition explicitly with the project Python environment:

```bash
.venv/bin/python sports.py refresh --sport football --competition eng.1 --start 2024-01-01
```

New sport data, model releases and the isolated prediction database live under
`data/sports/`; the backup and recovery command includes its active releases, history
and frozen-pick database. Results from
first-seen live/final matches are not backfilled as successful pregame forecasts.
The background worker refreshes configured competitions and freezes upcoming picks.
Set `ICEEDGE_AUTO_LEARN=0` to disable learning. New model activation uses an atomic
manifest; a failed training run preserves the previous model.

Offline verification: `python test_sports.py`, `node test_sport_pages.js`, plus the
existing NHL regression suites. Live browser verification remains required separately.
