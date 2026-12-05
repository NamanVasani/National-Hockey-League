# Deploying IceEdge

> Status: prepared, **not deployed**. Scripts were reviewed on 2026-12-06 (see "Verified" below).

## Quick path (Oracle Cloud Always Free + Caddy, ₹0)

| Step | Where | Command |
| --- | --- | --- |
| 1. Build a private bundle (code, data, model, SQLite, `.env`) | Mac | `.venv/bin/python deploy/make_bundle.py` |
| 2. Copy bundle + setup script | Mac | `scp data/bundles/iceedge-bundle-*.tar.gz deploy/oracle_setup.sh ubuntu@<VM_IP>:~/` |
| 3. One-time setup (Python 3.11, Caddy HTTPS, systemd units, firewall) | VM | `bash oracle_setup.sh iceedge-bundle-<stamp>.tar.gz <VM-IP-with-dashes>.sslip.io` |
| 4. Check | anywhere | `curl https://<domain>/health` → `{"status":"ok"}` |

What runs on the VM:

- `iceedge.service` — Waitress on `127.0.0.1:8000` (`production.py`) plus the daily learning worker. Never exposed directly.
- `Caddyfile` — public HTTPS on 80/443: static assets straight from `/srv/iceedge/web`, everything else proxied to `:8000`.
- `iceedge-probe.timer` / `iceedge-backup.timer` — minute health probe and daily SQLite backup.

### Verified (2026-12-06)

- `bash -n deploy/oracle_setup.sh` passes; units bind only to localhost; secrets stay in a `chmod 600` `.env`.
- Fixed: `caddy validate` ran without `ICEEDGE_DOMAIN`, so `{$ICEEDGE_DOMAIN} {` collapsed to a global-options
  block and the script aborted under `set -e`. The variable is now passed to `validate`.
- Fixed: the probe and backup units use `ProtectSystem=strict` but wrote to `data/operations/` without a
  `ReadWritePaths` entry (and backup needs SQLite's `-shm` next to the database). Both now have write access to the
  paths they use, and the setup script creates those folders before the timers start.
- Not verified here: a real VM run, DNS/HTTPS issuance, Google/Apple OAuth with real credentials.


Public deployment is not yet activated: no hosting account/domain or real Google/Apple credentials
have been supplied. All configuration below stays private on the server.

## Website server

On this Mac, `.venv/bin/python deploy/local_service.py --install` installs login agents
for the server, its minute health probe, a read-only minute NHL capture/final-results audit,
a daily 04:30 local backup and idle-sleep prevention on battery and AC. The server
restarts after exits; `caffeinate -is` prevents idle system sleep and permits
display sleep. These agents run after login, not before login after a reboot. Shutdown,
logout, lid closure and network outages can still interrupt collection. To restore
normal sleep, unload `gui/$(id -u)/com.iceedge.nhl.awake` with `launchctl bootout` and
remove its plist from `~/Library/LaunchAgents`.

Deploy one application at one public HTTPS origin. Its shared responsive HTML/CSS serves
phones, tablets and desktops; do not create per-device or per-browser deployments. Keep
accounts, saved picks and the learning worker on that same backend. Runtime data updates
do not require deploying new code. Code/security fixes still require a normal release update.
Before launch, verify the public origin on actual iPhone Safari and Android Chrome, plus
desktop Safari, Chrome, Firefox and Edge; portrait/landscape, enlarged text, keyboard-open
forms, scrolling tables/navigation and video playback need real-browser checks. Responsive
CSS and offline tests do not certify every browser version or device.

Use a supported, patched Python runtime. The local preview was upgraded to Python 3.11.15.
The checked installer/build tools are pip 26.2 and setuptools 84.1.0; install patched tools
before dependencies, then run `python audit_dependencies.py` to check all installed packages.
The CI workflow now includes this scan and fails if scanning fails or advisories are found.
Only package names/versions are sent to OSV. Review new advisories before every deployment.

On a Linux server with Python 3.11 and Caddy, put the project at `/srv/iceedge`. Include processed
data, the locally trained model/checksum, SQLite, validated release folders and the active manifest.
Do not put these private artifacts in a public repository. Create an unprivileged `iceedge` account,
give it read access to the project and write access to `data/`, create `/srv/iceedge/.venv`, and install
`requirements.txt`. Copy the setting names from `.env.example` into a private `.env` readable only
by the service account. Set `ICEEDGE_PUBLIC_ORIGIN=https://YOUR_DOMAIN`.

Use `iceedge.service` as the systemd service. It restarts the Waitress server after failures and runs
the daily worker independently of browser traffic. Run one process; it serves eight request threads.
The normal `python app.py` command uses the same Waitress settings on port 8000. The origin allows
1024 channels and uses poll rather than select; the service file sets a 65536 file-descriptor limit.
Use `Caddyfile` for HTTPS, set `ICEEDGE_DOMAIN` in Caddy's service environment, point DNS to the
server, and permit ports 80/443. Validate the Caddyfile before reloading it. Keep port 8000 private.
The explicit public-asset matcher serves images, scripts and video from `/srv/iceedge/web` through
Caddy, with compression where applicable and a five-minute public cache. Give Caddy read access
to that public directory only. Pages, account routes, data and model files stay behind the backend;
authenticated responses retain `no-store`. Purge the asset cache for urgent static-file updates.
[Caddy provisions HTTPS for qualifying domains](https://caddyserver.com/docs/automatic-https).

Verify `/health` returns `{"status":"ok"}` over HTTPS. Check signup/login/logout, live games,
past games and automatic forecast unlocking in Safari and a mobile browser. Service logs report
`Daily learning retry` when reports are incomplete; the last verified model stays active.
Back up SQLite using its backup API, plus the active/previous releases. Archive unused older releases
as disk usage grows. The included CI workflow is prepared locally and has not run on GitHub yet.

## Oracle Cloud Always Free (prepared 2026-11-20, not yet activated)

1. Create an Oracle Cloud account (card verification, no charge on Always Free). Create a VM: Ubuntu 24.04,
   shape VM.Standard.A1.Flex (Ampere, e.g. 2 OCPU / 12 GB), 100 GB boot volume. Download the SSH key.
2. In the VM's subnet Security List add ingress rules for TCP 80 and 443 from 0.0.0.0/0.
3. On the Mac: `.venv/bin/python deploy/make_bundle.py` (≈10 GB of code, models and saved picks; SQLite copied
   safely while the service runs). The archive contains `.env` secrets — keep it private.
4. `scp data/bundles/iceedge-bundle-*.tar.gz deploy/oracle_setup.sh ubuntu@<VM_IP>:~/`, then
   `ssh ubuntu@<VM_IP> 'bash oracle_setup.sh iceedge-bundle-<stamp>.tar.gz <VM-IP-with-dashes>.sslip.io'`.
   The script installs Python 3.11, Caddy (HTTPS), the `iceedge` account, the systemd service, probe and backup timers.
5. Check `https://<domain>/health`, sign in, compare one day of picks with the Mac, then stop the Mac service
   (`launchctl bootout gui/$(id -u)/com.iceedge.nhl`) so only one server captures picks. Never run both at once.

## Google sign-in

Register a Google OAuth web application and the exact callback
`https://YOUR_DOMAIN/api/auth/google/callback`. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
and `GOOGLE_REDIRECT_URI` in the server environment. The flow uses `prompt=select_account`.
Local testing needs a separately registered `http://127.0.0.1:8000/api/auth/google/callback`.
See [Google's registration and web-server flow](https://developers.google.com/identity/protocols/oauth2/web-server).

## Apple sign-in

In your Apple Developer account, configure a Services ID, associated App ID and private key.
Register the domain and `https://YOUR_DOMAIN/api/auth/apple/callback`. Set `APPLE_CLIENT_ID` to
the Services ID, `APPLE_CLIENT_SECRET` to Apple's signed client-secret JWT, and `APPLE_REDIRECT_URI`
to the exact callback. Renew the signed secret before its expiry. Real Apple sign-in needs HTTPS
and cannot work at localhost. See [Apple's web setup](https://developer.apple.com/help/account/capabilities/configure-sign-in-with-apple-for-the-web).

Both redirect/callback routes pass isolated tests. Complete real account-provider login checks after
registration and secrets are configured. Do not paste credentials into chat or commit them.

Provider accounts are identified by provider + verified subject. Matching emails never silently
merge accounts. A customer who already has an IceEdge account must sign in using their existing
method, then choose Connect Google or Connect Apple under Your account. The original login session
must remain valid throughout provider exchange; logging out cancels the linking authorization.
Email signup stores salted password hashes, not plaintext passwords; provider passwords stay
with Google/Apple. The database is an account store, not a billing/customer-relationship system.

## Email ownership verification

Implemented, but real mail delivery is not activated. Configure the private settings
`ICEEDGE_SMTP_HOST`, `ICEEDGE_SMTP_PORT`, `ICEEDGE_SMTP_SECURITY`, `ICEEDGE_SMTP_USERNAME`,
`ICEEDGE_SMTP_PASSWORD` and `ICEEDGE_MAIL_FROM` from `.env.example`. Transport modes are
`starttls` (normally port 587) or `ssl` (normally port 465); plaintext SMTP is unsupported.
Set `ICEEDGE_PUBLIC_ORIGIN` to the exact public HTTPS origin for delivery links.
Never commit or paste mail credentials.

Alternatively set `ICEEDGE_MAIL_PROVIDER=resend`, `RESEND_API_KEY`, `ICEEDGE_MAIL_FROM` and
`ICEEDGE_PUBLIC_ORIGIN` privately. Use a sender under your verified sending domain; SMTP settings
are not required for this mode. The adapter posts to the fixed HTTPS endpoint and rejects redirects.
A provider acknowledgement means accepted for delivery, not guaranteed inbox arrival. See
[Resend's sending API](https://resend.com/docs/api-reference/emails/send-email) and
[domain verification](https://resend.com/docs/dashboard/domains/introduction).

Customers choose Your account → Verify my email, request a message, sign in to that same account
and explicitly confirm its link within 30 minutes. Opening it alone does not verify ownership;
resending replaces the previous link. Verification is optional account status, not a login gate
or permission to merge Google/Apple identities. Migration preserves existing accounts and hashes.

After setup, test actual inbox delivery, expiry, resend, signed-out return-to-verification and
wrong-account rejection over HTTPS. Current backend/offline UI tests use isolated accounts and
mocked SMTP/HTTPS responses, so they do not prove real-world delivery.

## Backups, recovery and monitoring

The Mac backup agent runs `operations.py scheduled-backup` daily at
04:30 local time. Scheduled copies have a decimal 10 GB aggregate storage budget.
Unchanged verified files share storage across immutable snapshots; the NHL telemetry
database is gzip-compressed and decompressed during recovery verification. The job
preserves existing backups and reports failure if another copy would exceed that
budget; no existing backups are automatically deleted. Move verified copies to an
off-device destination before the budget fills. The minute local probe fails for a
backup older than 48 hours or a failed latest backup job. Private job results are in
`data/operations/backup-status.json`. A local copy does not protect against losing
the Mac; off-device storage is still required.

Password recovery is available at `/reset-password` and uses the same mail setup
as email verification. Public requests return the same response for existing and
unknown accounts and enqueue bounded background delivery. A submitted reset link
expires after 30 minutes, works once, and revokes existing sessions and pending
provider-link flows. The link stays in a URL fragment until the browser removes it;
opening the page never changes the password. Real inbox delivery must be verified
after mail is configured. No delivery credentials are committed to the project.

Run `python operations.py backup` as the service user. It uses SQLite's online backup API,
copies active and previous data/model releases, checksums every file, and restores into a
temporary empty directory to verify recovery without touching production. Backups are private
under `data/backups`; `.env` and provider secrets are deliberately excluded. Keep secrets in
your hosting secret manager and maintain a separate encrypted off-server copy of the backups.
No backups are deleted automatically. Set a retention and storage-alert policy before launch.
Captured manifests are written without rereading a potentially promoted release, and every
referenced data/model file must be covered and verified before a backup is published.

Create `data/backups` owned by the service account before enabling the included
`iceedge-backup.timer` and `iceedge-probe.timer` with their matching services. The backup
timer runs nightly; the probe checks `/health` and `/ready` every minute and fails visibly
in the service journal if the app, database or live model is unavailable. Connect failures to
your hosting alert service; these timers and external notifications are not activated locally.
Recovery can be rechecked with `python operations.py verify --backup-dir PATH`.
After HTTPS is active, run `python operations.py probe --origin https://YOUR_DOMAIN` from outside
the host. It verifies health/readiness, no-store/CSP/HSTS/nosniff headers on account pages and
anonymous account rejection, without accepting redirects. This does not replace provider login,
real inbox, DNS/TLS renewal, recovery, penetration or production-load tests.
Recovery helpers refuse an existing destination; activation on a replacement server is a
separate operator action. Test disaster recovery on your chosen hosting platform before launch.

## Separate live model

`python live_model.py --train` trains from the local play-by-play snapshots. The live model
learns score difference, goal total, remaining regulation time and overtime; it does not yet
include team strength, injuries or lineups. Historical validation/test seasons are separated,
completed-game states excluded, and snapshots are weighted so each game contributes equally.
The daily worker fetches official play-by-play after a complete game day and retrains automatically.
Failed training leaves the last model active and retries; verified previous-model fallback is included.
Private evaluation reports distinguish in-game state metrics from pregame winner accuracy.
The early current-season holdout has only 43 games, and historical play-by-play coverage has
a gap between 2019–20 and 2026–27 in the active training dataset. Private research now caches
120 games from 2024–25 and 240 from 2025–26 without merging them into active training.
Run `python validate_models.py --live` to reuse the sample, or `--live --fetch-live` to fetch
the declared official NHL sample. Calibration increased evaluation log loss and was not promoted.
Wider coverage and prospective monitoring remain needed; state metrics are not pregame accuracy.
`--pregame` performs retrospective rolling research with serving-time goalie proxies, not a
replacement of active artifacts. Training and serving now share the same previous-game goalie
feature helper; the next normal training run uses this corrected code. Saved picks stay frozen.

## Local checks versus launch checks

Private model evaluation commands:
`python improve_models.py --folds 6` compares fixed pregame variants and writes private error
slices. It does not activate models or edit saved picks. The six-season comparison did not
support deploying the recent-window/feature-removal alternatives. The separate active-bundle
replacement fixes a training/serving mismatch; it is not an accuracy improvement claim.
Model configuration selection now uses earlier-validation probability log loss. The existing
worker also refreshes `data/evaluations/prospective_report.json` when completed/pending counters
or the UTC date change, with private permissions and retries. Restart alone no longer rewrites
existing picks. Keep model/research files private and retain previous verified releases.

`python validate_models.py --pregame --pregame-folds 6 --prospective` and
`python validate_models.py --live --fetch-live --live-validation-games 240 --live-test-games 600 --prospective`.
After the official sample is cached, omit `--fetch-live` for offline reproduction. Larger
sample registries/reports are kept separate from the original 120/240-game study; existing
sampling selections remain fixed. These are retrospective research candidates, not deployment
approval or guaranteed winner accuracy. Whole-game bootstrap comparisons estimate uncertainty.

The updated server's existing daily worker saves the first genuinely observed trained live
probability per five-minute bucket with its verified model checksum, independent of visitors.
After final-result reconciliation, `python validate_models.py --prospective` reads the private
SQLite records and reports game-weighted probability metrics. New database tables are additive;
existing accounts/picks are preserved. No future outcomes or historical live forecasts are
invented. Restart the server after this code update, keep the daily worker running, and repeat
the private report after completed game days. Check disk growth/retention before public launch.

Run `python test_email_verification.py`, `node test_verification_ui.js`,
`python test_request_quality.py`, `node test_web_pages.js` and `python local_load_check.py`.
The HTTP check uses 512 requests, 16 clients and isolated fixtures/accounts; it does not load-test
upstream NHL calls, retraining or a public proxy. HTML semantics and offline DOM checks do not
certify real-device accessibility or browser compatibility. Safari desktop archive rendering was
checked locally, along with narrow-window login and account-verification states; real phones and
other browser engines remain unverified. The prepared GitHub workflow
includes these checks but still needs an actual remote CI run.


## Match traffic check — October 14, 2026

`python test_capacity.py` checks 20000 admitted viewer identities, rate enforcement, viewers sharing
one IP, additive migrations, reads during writes, session revocation, one concurrent feed refresh,
bounded delayed responses and the combined predictions/score response. Schema initialization uses
SQLite `user_version`; WAL lets readers continue during ordinary writes. Existing SQLite backup
and restore tools remain the supported way to copy a live database, including WAL-backed data.

Prediction and performance pages now make one API request every 15 seconds: 20000 active viewers
produce about 1333 polling requests/second. Rate controls use verified user identities for signed-in
viewers and IPs for anonymous requests; signup/login and verification retain stricter controls.
Failed upstream refreshes back off for 15 seconds; live data over 60 seconds old is rejected.
Delayed data is labelled, and stale states do not create new private live-evaluation observations.

`python match_load_check.py` uses production WSGI routes and the real checkpoint, a temporary
20000-session database, a synthetic 16-game feed, two 15-second polling windows and an NHL outage
on every refresh after warmup. It binds port 0 and does not hit the running site or real accounts.
The local run completed all 40000 requests with HTTP 200, zero failures, p95 latency including
queueing of 10.7 ms, and 20425 responses labelled delayed. It limits in-flight origin requests to 256,
so it tests active polling sessions, not 20000 simultaneous origin connections. Combined generator
and origin peak RSS was about 430 MB. Evidence: `data/evaluations/match_load_report.json`.

This short backend test excludes public TLS/CDN, initial page/media bursts, separate client machines
and daily retraining. Validate Caddy on the chosen host and run a sustained test through the public
proxy with synchronized arrivals, slow upstream responses and retraining before certifying public
capacity. Local macOS poll tests emitted Waitress priority-event warnings on ordinary HTTP closes
without failed responses; verify logs on the target operating system as well.
