# Project status and launch path

## Match capacity and October 13 picks — October 14, 2026

The October 13 pregame ledger finished 9/16 correct (56.25%). Seven misses had estimated
winner probabilities of only 51–62%. Original frozen picks remain intact. A season-carry
Elo trial, selected on earlier validation loss across three chronological folds, scored
58.12% versus the reference 58.24% on 3930 games and was not promoted. Details are private
under `data/evaluations/oct13_postmortem.json` and `seasonal_trial.json`.

Capacity fixes initialize the SQLite schema once by version and use WAL, validate sessions
once per request, count authenticated users separately when they share an IP, admit 20000
viewer identities within bounded rate tracking, coalesce match feed refreshes with bounded
delayed-data fallback and retry backoff, and bundle prediction scores into one live poll.
Delayed data is labelled. Post-start captures are excluded from genuine pregame scoring;
stale feed states do not create new private live-evaluation observations. Local startup
uses the same Waitress configuration as production; port 8000 remains fixed. Caddy's
production asset whitelist offloads public media and enables a five-minute shared cache.

Eight Python suites and browser regressions pass. The isolated 20000-session HTTP run
completed 40000 polling requests, zero failures, p95 10.7 ms including queueing, with
forced NHL refresh failures and labelled cached responses. It uses the real route/model
path, synthetic matches/accounts, and at most 256 in-flight origin requests. Combined
generator/origin RSS was about 430 MB. It is not a sustained public-hosting, TLS/CDN,
initial-media, retraining or 20000-origin-connection certificate. Hosting is still
unconfigured; target-machine Caddy validation and a sustained public load test remain.

## Website checks and fixes - Oct 10, 2026

Rapid date changes could be ignored while Live Scores, Match Predictions, Performance or
Match Schedule were loading. Team-record responses could also arrive out of order. The
shared website script now keeps the latest selection, ignores obsolete results/errors,
and protects delayed performance-score updates. Automatic polling still waits for an
active request. Results for a previous selection are cleared when a new selection loads.

Clearing a live-day field now restores its selected day; schedule navigation uses today
when its date field is empty. The profile animation control appears only on the dashboard,
where the motion story actually connects it. Existing responsive CSS remains in place.

Validation: all four JavaScript self-checks pass. The page check now exercises all eight
modules, concurrent date/team changes, delayed score responses, stale errors, selected
request failures, empty date fields, and sign-in/signup/provider-unavailable UI. The
request-quality, account-security and email-verification Python suites also pass,
including 256 isolated concurrent requests and HTML accessibility semantics.

Additional website checks: Safari displayed all eight modules with real local content
in desktop and narrowed layouts. Resizing the test window and page zoom exercised the
420px header reflow and phone-width cards/forms; this is not a physical-phone test.
Sign-in, sign-up and email-verification forms fit the narrow layout. Keyboard navigation
reached Team Records through the horizontally scrolling mobile navigation. A real custom
prediction returned its probability and caveat; selecting a previous performance day
loaded that day's recorded score. Animation pause/play changed its state correctly.

The dashboard opening text overlapped its caption on a narrow screen. Dashboard-only
CSS now starts the text below the badge and reduces its heading margins; short layouts
also avoid an oversized text panel. Safari visual checks verified the correction.
All four JavaScript checks and git diff --check pass after the website changes.

Account-security and email-verification suites passed again using isolated test data.
An additional isolated HTTPS-origin login returned Secure, HttpOnly and SameSite=Strict
cookie flags, and rejected an unrelated Origin. These checks do not verify public TLS
or real provider/email delivery.

Launch blockers: no public origin/domain or hosting target is configured; Google and
Apple sign-in are unavailable without provider credentials; email delivery is unavailable
without SMTP or Resend configuration. The verification page reports that limitation.
No public deployment or account/provider setup was performed. Cross-browser engines and
physical iPhone/Android behavior remain unverified. An optional Playwright browser-test
request awaits the user's choice. Deployment steps remain in deploy/README.md.


## Local completion and prediction provenance - Oct 10, 2026

New pregame picks now record the checksum verified when their model was loaded. The
additive SQLite migration preserves existing picks and leaves their unknown model version
null. Daily refresh updates an unplayed pick's probability and checksum together; settled
picks remain unchanged. Read-only prospective reporting supports old databases and now
separates scored results by model checksum, explicitly counting unknown-version games.
Regression coverage checks the verified checkpoint-to-prediction path, legacy migration,
first-pick preservation, pending refresh, settled-pick protection, invalid checksums and
per-model scoring without changing the database.

All seven Python regression suites and four JavaScript self-checks pass with this change.
Python compilation, all five browser-script syntax checks and `pip check` pass. The fresh
OSV audit checked 44 installed distributions and returned no matching advisories. The
isolated Waitress check completed 512 requests with 16 clients and zero failures
(p95 220.0 ms). This excludes upstream NHL calls, training and public hosting traffic.

Before activation, a private backup passed checksum, SQLite integrity and scratch recovery
checks. A real-checkpoint custom prediction verified the loaded model checksum. Activation
preserves the existing data/model releases and original saved picks; only the nullable
provenance column and private report are added. Local source version control is
initialized with private data, model files and credentials excluded. The existing GitHub
workflow covers the checked suites; no remote is configured, so a remote CI run remains
unverified. Existing Linux backup/probe services and timers remain prepared for deployment,
with local recovery and health probes checked separately; they are not enabled on macOS.

These changes improve reproducibility and evaluation bookkeeping, not model accuracy.
More genuine future-game results, real devices, public HTTPS, provider sign-in, actual
inbox delivery and encrypted off-server recovery still require later validation/setup.

## Out-of-sample recheck — Oct 8, 2026

Rechecked the serving logistic C=1.0 configuration with separate fresh model/scaler clones.
Training excludes the entire test season; training/test game IDs are disjoint and dates
strictly ordered. The configuration was selected on 2024–25, before either test period.
2025–26: 713/1,309 correct (54.47%), versus 52.18% always-home and 52.71% Elo.
Early 2026–27 through Oct 7: 30/55 correct (54.55%), versus 56.36% always-home.
Only 31/167 and 1/9 game days, respectively, reached 70%. These are previously inspected
historical periods, not fresh blind evidence. The active artifact already includes these
completed games, so it was deliberately not scored directly on them.

The read-only saved-pick check reports 7/16 correct (43.75%) on Oct 5–7; five postgame
captures are excluded and ten Oct 8 picks remain pending. These picks come from earlier
serving releases; pregame snapshots lack complete per-pick model-version provenance.
They are not a completed prospective evaluation of the latest release. Active artifact/data
hashes and saved ledger rows are unchanged by the study. Reproduce locally with
`.venv/bin/python data/evaluations/check_holdout_20261008.py`; private report and per-game
CSV are `data/evaluations/holdout_report_20261008.json` and `holdout_predictions_20261008.csv`.
The 70%-every-day target remains unmet.

## Local release verification — Oct 8, 2026

Created a project-local Python 3.11.15 `.venv` with the pinned application dependencies,
pip 26.2 and setuptools 83.0.0. Updated setup instructions to require that environment
instead of accidentally selecting the system Python 3.9. All seven Python regression
suites and four JavaScript self-checks passed in this environment, including no-browser
daily predictions, frozen picks, release fallback, account isolation, verification and
backup recovery. The request suite now also checks the current motion script, rink and
player image through the production WSGI routes. Python compilation and `pip check` pass.
The local preview was restarted from this environment and reported ready on port 8000.
The OSV scan checked 13 installed distributions and returned no matching advisories.
The isolated Waitress HTTP load check completed 512 requests with 16 concurrent clients
and zero failures (p95 142.7 ms); it excludes upstream NHL calls, training and a public proxy.

Daily learning updates data/model files without a code deployment. Public hosting is
still unconfigured: it needs one continuously running process and persistent private
storage. Public HTTPS, real Google/Apple login, inbox delivery, actual phone rendering,
off-server recovery and GitHub CI remain unverified. Historical model results still do
not support the requested 70%-every-day claim. Passing local checks cannot guarantee a
maximum of two future releases or eliminate ongoing maintenance.

## Photographic player animation — Oct 8, 2026

Login and dashboard share a photographic six-pose skater animation in `web/motion.js`.
The player enters from the left, carries the puck at the stick blade, winds up, shoots
into the pictured net and follows through. The transparent generated sprite sheet and
its prompt are saved as `web/arena-player.png` and `web/arena-player.prompt.txt`.
Pause, reduced-motion and hidden-tab controls remain. Stick contact, release continuity,
net entry, looping and shared-page wiring checks pass. This is animated photographic
artwork, not filmed footage. No model or saved prediction is changed by this update.

## Pregame accuracy research — Oct 8, 2026

Fixed official ingestion to retain regulation/OT/shootout result types and total goalie
shots faced. Added `research_strength.py`: eleven declared longer-term form, shot-weighted
goaltending, rest, margin-rating and histogram-boosting configurations, with earlier-season
validation selection and refitting before each test season. Cached official result types
are checked against source scores/winners and applied in research memory only. Original
data, active models and frozen predictions are preserved. Cutoff, invalid-ratio, mismatched
source and NHL-timezone daily-score regressions pass, along with pipeline/daily-cycle checks.

Six revisited seasons / 7,419 games: 59.81% selected accuracy versus 59.79% fixed logistic
C=0.1 research reference. Log loss improves from 0.66451 to 0.66211; the paired game-bootstrap
interval is [0.00013, 0.00456]. Winner accuracy does not meaningfully improve, and the latest
season worsens to 53.40%, so no candidate is promoted. Only 327/1,021 game days reach 70%.
The 70%-estimated-confidence slice reaches 73.93% on 863 games (11.63% coverage), not on the
whole schedule. It is descriptive, is not enabled as a customer filter, and cannot establish
future or every-day accuracy. Reports are private under `data/evaluations/strength_*_f6.*`.
Reproduce with `python research_strength.py --folds 6 --fetch-results` (omit the fetch flag
when the result cache is complete). These reused historical seasons are not blind evidence.

## Existing-footage edit and extended research — Oct 7, 2026

Fixed the cross-midnight day mismatch: shared NHL game-day logic now uses
America/New_York (including DST), not midnight UTC. Live Scores, Schedule,
Predictions, Performance, archive overlays and daily-learning gates agree on
the official fixture day while clocks/capture timestamps remain UTC. Historical
day selections stay pinned. Summer/winter midnight regressions cover the bug.
Final-result reconciliation leaves missing/tied official scores pending rather
than inventing an away winner. Performance explains the NHL date and denominator.
The top chart is explicitly overall recorded accuracy; the selected-day score is
separate. Score reconciliation reuses the official scoreboard cache and refreshes
on the same 15-second cadence, rather than holding the score card for one minute.

Both login and dashboard now use a silent 4.5-second edit of the existing reference:
two generic players, stick/puck action, then a celebration. The reference website's
surrounding panels are cropped out, and the siren and its transition are excluded.
The 10-second original and previous short preview remain unchanged for rollback.
The new asset is `web/iceedge-cinematic.mp4`, with a matching poster. Native playback,
pause, reduced-motion, hidden-tab behavior and the five-second intro remain in place.
This is a better partial preview, NOT the full famous-player/back-touching/skating/
goalie-save/crowd sequence: those shots and identifiable team players are absent from
the available footage. Editing cannot manufacture them; final footage rights and
the missing shots still need to be resolved before claiming that sequence complete.

Extended private research added five strictly prior-game inputs (five-game scoring,
shots and wins, plus ten-game goals/shots allowed). Cutoff tests confirm changing the
target game's results does not change its inputs. Six retrospective folds still
cover the same 7,419 games; configuration selection uses earlier validation loss.
The selected configurations achieved 59.66% pooled accuracy versus 59.85% reference,
with log loss 0.66396 versus 0.66475. The paired loss improvement's 95% interval spans
zero (-0.00039 to 0.00196), so there is no reliable improvement and nothing was
promoted. These revisited historical diagnostics are not fresh prospective evidence.
Reproduce with `python improve_models.py --folds 6 --advanced`; separate private
`*_f6_advanced` reports preserve earlier results. Active artifacts/picks are unchanged.

Non-final forecasts and the custom predictor now explicitly flag close matchups
below 60% estimated winner probability and state that outcomes are uncertain. This
is a display heuristic, not a calibrated confidence interval or accuracy claim.
The Performance module continues to exclude pending games from the accuracy denominator.

## Model consistency follow-up — Oct 7, 2026

Fixed season-start serving form to use the same previous-82-game fallback as training.
Unknown winner text is excluded rather than silently labelled an away win; official shootout
winner labels remain valid even when the statistics report omits the shootout deciding goal.
Future configuration selection now minimizes earlier-validation probability log loss.

The previously active artifact predated the corrected goalie-input protocol. A compatible
bundle is now active with unchanged completed-game data and the original artifact retained
for rollback. All 992 ordered current-team matchups produced finite valid probabilities.
Its revisited 2025–26 test is 54.47% winner accuracy, log loss 0.68997; the early 43-game
2026–27 check is 60.5%. These are historical diagnostics, not a new blind test or a claim of
improved winner accuracy. The early current-season sample is too small for a reliability claim.

Four declared research configurations were compared on six seasons / 7,419 held-out games:
all-history, recent-five-season, recent without turnover inputs, and recent without goalie
proxies. Selection used the prior season only. The selected alternatives did not improve
pooled performance over the fixed all-history reference, so none was deployed. Private
comparison/error-slice reports are under ignored `data/evaluations/`; rerun
`python improve_models.py --folds 6`. Revisited seasons must not be presented as fresh tests.

The existing worker now refreshes a private prospective report when the UTC date or scored /
pending counters change. Read-only database access, report privacy and write-failure retries
are tested. Restarts do not refresh existing picks; the normal refresh after a successful
daily retrain remains separate. All 13 existing pick probabilities, winners and capture times
were verified unchanged across activation. Local health/readiness passed and a pre-change
backup passed scratch recovery. Future completed-game evaluation still requires future results.

## Current completion update — Oct 7, 2026

Expanded private validation completed: six retrospective pregame folds (2020–21 through
2025–26) covering 7,419 held-out games, and a separate live-state study with 240 earlier
calibration games and 600 later evaluation games. Whole-game paired bootstrap intervals
compare probability loss against baselines, without treating correlated game states as
independent matches. Original smaller-sample reports, active models and saved picks remain
unchanged during those studies (the later compatibility repair is recorded above).
The latest research pregame fold is 54.6% winner accuracy; research live-state accuracy
is 71.6%, not pregame accuracy. Live raw log loss is 0.4916 versus 0.5066 for the baseline;
this does not guarantee future results and no research model/calibrator was promoted.

Prospective evaluation now includes additive private live-estimate storage: the first
genuine trained estimate in each five-minute game bucket is frozen with its exact verified
model checksum. The daily worker captures live states independently of browser traffic,
including yesterday's NHL game day after midnight UTC. Final-result reconciliation labels
those records; stale final/end-of-regulation/sudden-death states and historical reconstruction
are excluded. `python validate_models.py --prospective` reads saved pregame and live records
without modifying the account database. Future live outcomes remain unobserved; collection
requires the updated server to run, and growing prospective samples must be reviewed over time.
The updated local production server is running; `/health` and `/ready` both returned OK.
The new live table currently contains zero states, not fabricated historical observations.
Only four completed genuinely recorded pregame picks are available (three correct); this
small sample is not an accuracy validation claim. Reports stay private and are not public modules.

The full famous-player/goal/save/crowd video remains blocked on suitable footage or a
video-generation service. The supplied reference has a generic goal/siren sequence, not
the requested complete choreography. No substitute cartoon or moving still-image montage
was installed, and the existing preview and original source remain intact.

Latest implementation: eight separate modules, fixture-only past/future Schedule, score-only
Live Scores, dedicated Match Predictions and restored Will My Team Win custom predictor.
Future-day picks stay unavailable until their own game day and prior-day learning completion.
A separate live ML model now trains on event-time play-by-play states and refreshes after final
game days, with checksum verification and previous-artifact fallback. Private backups have
passed a real scratch restore check; monitoring and backup timers are prepared, not activated.
The active live model's original current-season evaluation uses only 43 held-out games.
A separate research study now covers 120 earlier calibration games and 240 later evaluation
games; it does not replace the active artifact. State accuracy is not pregame accuracy.
Python 3.11 runtime validation, concurrent isolated requests and basic semantic accessibility
checks are included. Safari desktop archive, signed-in/out verification states and narrow-window
login layouts were checked. The small-screen header has a two-row layout to keep controls clear.
Real phones, other browser engines and public hosting tests remain unverified.

Responsive hardening: full-width modules, larger 22px desktop / 18px small-screen live
team names and 80px / 64px logos; stacked schedule controls and custom prediction results
on narrow screens; shrinkable native form fields, wrapping long text, 44px primary touch
controls, bottom safe-area spacing and fallback viewport-height sizing. Short landscape
dashboards no longer force a 320–360px scene beyond the viewport. CSS/HTML contract tests
guard these rules, not actual rendering in every browser. Physical iPhone/Android checks
and Chrome/Firefox/Edge engine checks still require accessible test devices/browsers.
Safari visual checks found a returned custom forecast with a blank animated result panel;
the result panel no longer depends on an entrance animation to display essential output.

Email verification now has an additive account-preserving database migration, 30-minute hashed
single-use tokens, explicit same-account confirmation and TLS-only SMTP or optional HTTPS Resend delivery. It is optional ownership
status, not a login gate; old accounts remain usable and are not falsely marked verified.
Both delivery options are unconfigured and actual inbox delivery untested. The HTTPS adapter uses
a fixed provider endpoint, rejects redirects, bounds replies and clears failed-attempt tokens.
Backend/offline UI regressions include
replay, wrong-account, expiry, concurrent confirmation, CSRF and different provider-email cases.

Local HTTP load checks exercised 512 requests with 16 clients and eight Waitress threads, with
zero failures. The latest fixture-only run took 1.39 seconds (p95 120.8 ms); it excludes NHL
network calls, retraining, real customers and a public proxy. Upcoming games now show “vs” rather
than a score and are not labelled live predictions before puck drop.

Private rolling research covers 3,930 pregame evaluation games across 2023–24 through 2025–26.
The latest research fold has 54.6% winner accuracy; this is retrospective, not a new blind test
or the deployed artifact. Its latest-known-goalie proxy avoids hindsight starter selection;
shared training code now uses the same strictly previous-game goalie information as serving.
A synthetic regression compares entire training/serving feature vectors. Active artifacts and
frozen picks are unchanged; the corrected code applies to subsequent automatic training.
The live study used 360 official recent-season play-by-play games (120 calibration, 240 evaluation).
Game-weighted state log loss was 0.5056 raw versus 0.5299 after calibration. Calibration was not
consistently better, so active models and saved picks were unchanged. Private reports are under
ignored `data/evaluations/`; reproduce with `python validate_models.py --pregame` or `--live`
using the cached official data. Wider coverage and prospective monitoring remain work.

IceEdge uses its own locally trained models and official NHL game information, not external
prediction picks. No external prediction website is linked or embedded in customer pages.

Both independent security-review findings are fixed: automatic email-based local/social
account merging, and the backup manifest-copy race. Social identities use verified provider
subjects; explicit linking requires a valid original session after exchange. Backups preserve
captured manifests and validate release coverage before publication. Added isolated security
regressions for collisions, revoked linking, single-use state, rate limits and concurrent release
changes. Follow-up independent current-source review found no additional concrete exploitable
defects in inspected paths. That review preceded the new email-verification code; its new tests
are self-checks, not an independent review. Accounts and existing password hashes are preserved.
The new Python 3.11.15 runtime is now active locally; all 13 installed distributions passed
the OSV scan after installer/build-tool upgrades. Runtime dependencies are fully pinned and
CI includes the scan, which fails closed on errors/advisories. This is not a
penetration test or a security guarantee. Provider credentials, hosting/domain, HTTPS activation,
external alert routing and encrypted off-server backups still need deployment configuration.

Implemented: email login/signup/logout; Google/Apple callback routes; saved pregame picks and daily
success/failure points; previous-day scoreboard; full team archive; browser-independent daily
learning; midnight catch-up; historical-data preservation; complete-day gating; matching release
activation and startup fallback; Waitress server; HTTPS/service deployment files; automated checks.

Verified Oct 5 picks: three correct, one missed, 75% of four games. OAuth callback tests use isolated
provider responses; real Google/Apple account login is still blocked by missing server credentials.
Public hosting still needs a chosen account/domain and access. See `deploy/README.md`.

The latest layout repair consolidates overlapping fullscreen/responsive rules into one shared
shell. Login uses a fluid, uncapped full-width grid, with the pale account panel in normal
document flow and a stacked small-screen layout. Shared typography, input heights, club logos,
cards and navigation are resized consistently. The rejected illustrated canvas is no longer
loaded on login/dashboard. Both use a silent cropped preview from the supplied reference video,
ending before the siren sequence; the original source and previous clip are preserved.
Dashboard cards remain removed and the modules stay in navigation. Intro text hides after five
seconds of actual playback; pause, hidden-tab and reduced-motion behavior are supported.
This short reference-video preview is NOT the completed two-famous-player/crowd montage.
The full requested choreography and publishing permission for final footage remain pending.
No broadcast clips were downloaded. The custom faceted IceEdge crest remains.
Local repair checks passed: all eight page scripts, daily-learning/account/OAuth route regressions,
isolated concurrent requests/basic semantic accessibility, account security, email verification,
model input cutoffs, and motion controls. Safari desktop playback, pause, five-second intro fade
and the login/signup toggle were visibly checked. All eight modules were visited in desktop Safari;
both archive season buttons loaded results, and team records loaded previous games. Narrow-window
checks visibly confirmed stacked login and bottom navigation. Enlarged-browser reflow checks
covered login/signup, dashboard, live cards, prediction probabilities, custom form and archive
controls; these are desktop checks, not real phone validation. Safari dropdown heights are
explicit, forms are width-bounded, and single-game archive cards no longer stretch across a row.
The isolated local load check completed 512 requests with 16 concurrent clients, zero failures
and 90.7 ms p95 latency; it excludes NHL network traffic, real accounts and a public proxy.
Real phones, other browser engines, real provider credentials, real email inboxes and public
deployment remain unverified. Original Safari window size and browsing zoom were restored.

The private `operations.py probe --origin https://YOUR_DOMAIN` command now checks public readiness,
security headers and anonymous-account rejection without following redirects. Its mocked contract
passes; an actual public HTTPS run still requires a chosen and configured hosting account/domain.

The archive now uses season buttons (2025–26, 2026–27), not a calendar: selecting one shows
every played preseason, regular-season and playoff match, grouped by official game date.
One complete NHL season-registry request supplies all clubs; today's scoreboard overlays
live/final matches. Future fixtures are excluded, missing final scores are never invented,
and browsing old results never creates or changes prediction snapshots. Season availability
starts in 2025–26 and adds each future season when games begin. Team logos are larger
throughout the dashboard. The latest visual pass coordinates near-black backgrounds,
neutral charcoal cards, high-contrast white text and one ice-blue action/chart accent.
Green and rose are reserved for outcome feedback. NHL.com and EA's NHL site were consulted
as sports-product references; existing native CSS/video motion remains unchanged.
Live archive verification: 1,498 completed games in 2025–26 and 108 in 2026–27 as of Oct 6.

## Completed foundation

The site now has separate authenticated pages: Dashboard (/), Live Scores (/live),
Match Predictions (/predictions), Will My Team Win? (/my-team), Match Schedule (/schedule), Performance (/performance),
Season Archive (/archive) and Team Records (/teams). One shared server-rendered shell
keeps navigation and styling consistent while sending only that page's module.
Client data loading and polling are page-scoped. Team search opens the selected club's
record page; daily score history remains on Performance, and season buttons remain on Archive.

1. Defined the prediction target as pregame NHL regular-season home-win probability.
2. Preserved the legacy source CSVs and created a separate processed-data directory.
3. Added official NHL statistics and schedule ingestion with bounded network access.
4. Added schema, duplicate, score, date, team, goalie and game-relationship validation.
5. Removed feature leakage with shifted rolling form, season form and pregame Elo.
6. Added team form, rest, goalie form, home/away differences and Elo features.
7. Added chronological train, validation and untouched-test seasons.
8. Compared logistic regression and gradient boosting settings on validation data only.
9. Evaluated accuracy, ROC-AUC, log loss, Brier score and calibration error.
10. Refit the selected model on all completed games and saved a checksum-protected artifact.

## Completed product work

11. Added custom matchup predictions and official live-schedule predictions.
12. Fixed reused NHL abbreviations so current Utah Mammoth ID 68 wins over historical ID 59.
13. Verified all 32 active IDs, abbreviations and full names against the official NHL directory.
14. Added a responsive international-style dashboard with motion and reduced-motion support.
15. Added full official names to selectors and game cards, plus local and UTC clocks.
16. Added strict local-server input, host, path, method, size, timeout and rate-limit controls.
17. Removed dynamic HTML injection and added browser security headers.
18. Added atomic data writes, model integrity checking and data-refresh metadata.
19. Ran regression, syntax, source-security, dependency-vulnerability and negative HTTP tests.
20. Tested the live official schedule and current model end to end on localhost.
21. Added an official live scoreboard with score, period, clock and latest-goal updates every 15 seconds.
22. Added separate trained in-game probabilities and season-split evaluation.
23. Added guarded background learning after final games with validation and last-known-good fallback.

## Longer-term modelling roadmap (outside the current functional fixes)

1. Do not advertise 70–80% pregame accuracy or guaranteed winners.
2. Expand recent play-by-play coverage beyond the fixed research sample and validate live calibration.
3. Align historical goalie features with serving-time information; evaluate confirmed starters,
   injuries, travel and projected lineups without hindsight.
4. Backtest proposed features chronologically and add prospective probability/performance monitoring.
5. Decide betting-language/responsible-use policy and obtain relevant regional law review.
6. Configure real Google/Apple credentials and SMTP; test actual login and inbox delivery.
7. Deploy HTTPS and activate prepared backup/probe timers, alerts and off-server recovery.
8. Run prepared CI remotely and real-device accessibility, browser and production-load checks.
9. Launch as a beta until a meaningful prospective sample is collected.


## Feature cleaning and fitting fixes — October 8, 2026

Confirmed Elo tie handling and inconsistent defensive goal totals are fixed in shared code.
Cleaning reconstructs missing goalie shot totals only from complete valid components,
rejects conflicting duplicates and invalid numeric statistics, and keeps unknown historical
values missing. Dataset/model feature versions preserve the original serving recipe for
existing artifacts and use corrected Elo for new automatic training. Every new pregame
training saves training/validation and refit diagnostics, while selection remains based on
earlier validation loss. The local server was restarted with the unchanged active model.

Private corrected Logistic Regression validation accuracy was 59.43%; refit training was
58.59% and the chronological 2025–26 test was 54.47% (1,309 games). A diagnostic depth-6
boosting model overfit: 72.76% training versus 56.61% validation and 52.56% test. Increasing
complexity did not support a simple underfitting explanation. Learning curves, immutable
active-artifact checks, 60-game feature parity and seven Python regression suites passed.
Reports: `data/evaluations/model_benchmark/cleaning_fix/`. No experimental artifact was
promoted, no unknown faceoff/turnover measurements were fabricated, and no new blind
future-game test was performed.
