# Putting IceEdge online for ₹0 (step by step)

Nothing here has been published or bought yet. Follow the steps in order. Every step says what you click
and what you should see. Keep secret values (passwords, tokens, connection strings) only in the places
named below — never in git, never in chat.

## The plan in one picture

```
 your Mac ── deploy/slim.py build ──► private Hugging Face *dataset*  (1.3 GB of models/data, checksummed)
                                              │  downloaded + verified at every start
 GitHub repo (code) ──► Hugging Face *Space* (Docker, free CPU, 16 GB RAM) ──► https://<you>-iceedge.hf.space
                                              │
                         Supabase Postgres (free) ◄── accounts, sessions, NHL pick history
                         private HF dataset "state" ◄── other sports' pick ledgers, saved every 6 h
```

Why not put `data/` in the image? It is ~22–35 GB (backups, research, old releases, a 4.5 GB telemetry log).
We traced every file the running site opens (startup, all 7 background workers, every page and API):
only **~1.3 GB unpacked / ~0.32 GB compressed** is needed. `deploy/slim_rules.json` lists it.

## Which free host, and why

| Host | Free RAM | Disk | Sleeps? | Fits this app? |
|---|---|---|---|---|
| **Hugging Face Spaces (Docker)** | 16 GB, 2 vCPU | 50 GB, wiped on restart | after 48 h with no visitors | **Yes — recommended** |
| Render free web service | 512 MB | none persistent | after 15 min idle | No: the app uses ~1.1 GB RAM |
| Oracle Cloud Always Free VM | up to 24 GB | 200 GB persistent | never | Yes, best technically, but needs a card and Linux admin (`deploy/oracle_setup.sh`, section at the end) |

The app needs ~1.1 GB of memory (measured) and runs background jobs: pregame picks, the 04:00–08:00 UTC
grading/re-pick window, and daily retraining (on the Mac these run inside the server started by launchd
`com.iceedge.nhl`). HF Spaces keeps those threads running as long as the Space is awake, so:

- **Keep it awake**: a free uptime monitor (e.g. UptimeRobot, every 5 min) opening `https://<space>/health`.
  The 48-hour sleep rule only counts visits; the monitor counts as one.
- **The disk is wiped on restart**: the start script re-downloads the bundle, and pick ledgers come back from
  Supabase (NHL) and the "state" dataset (other sports). Anything from the last ≤6 hours before an
  *unexpected* crash can be lost; a normal restart saves first.
- Models retrained online go back to the bundle version after a restart (they retrain again within a day).
  Re-run step 3 now and then to refresh the bundle from your Mac.

## Step 1 — Supabase (accounts database)

1. Go to supabase.com → **Start your project** → sign in with GitHub.
2. **New project**. Name `iceedge`. Choose a strong database password (save it in your password manager).
   Region: the one closest to your users. Plan: Free. Click **Create new project** and wait ~2 minutes.
3. Click **Connect** (top bar) → **Connection string** → **Session pooler** (port 5432, works over IPv4).
   Copy it. It looks like `postgresql://postgres.abcd:[YOUR-PASSWORD]@aws-0-...pooler.supabase.com:5432/postgres`.
   Replace `[YOUR-PASSWORD]` with the password from step 2 and add `?sslmode=require` at the end.
   This whole line is your **`DATABASE_URL`** secret.
4. Copy your existing users and pick history (run on the Mac, from the project folder; safe to repeat):
   ```
   .venv/bin/pip install -r requirements-deploy.txt
   DATABASE_URL='paste-here' .venv/bin/python deploy/migrate_accounts.py --dry-run
   DATABASE_URL='paste-here' .venv/bin/python deploy/migrate_accounts.py
   ```
   You should see each table with `"sqlite"` and `"postgres_after"` equal (e.g. users 6/6, prediction_snapshots 440/440).
   Nothing is deleted on either side. Tables are created automatically.

## Step 2 — Hugging Face account, token, two private datasets

1. huggingface.co → **Sign up** (free). Verify your email.
2. Avatar → **New Dataset** → name `iceedge-data`, **Private** → Create. Repeat for `iceedge-state` (Private).
3. Avatar → **Settings → Access Tokens → Create new token** → **Fine-grained** → name `iceedge-space` →
   under *Repositories permissions* add both datasets with **Read** and **Write** → Create. Copy it once;
   this is your **`HF_TOKEN`** secret.

## Step 3 — Build and upload the slim data bundle (on the Mac)

```
.venv/bin/python deploy/slim.py build --out ~/iceedge-bundle
```
It prints e.g. `18044 files, 1.27 GB unpacked, 0.32 GB in 1 part(s)` and a line
`DATA_BUNDLE_SHA256=...` — copy that 64-character value: it is your **`DATA_BUNDLE_SHA256`** (not secret).
Your accounts file is never included. Old telemetry is trimmed to 7 days.

Upload the folder contents (manifest.json + part files) to the `iceedge-data` dataset:
```
.venv/bin/hf auth login            # paste HF_TOKEN
.venv/bin/hf upload <your-hf-name>/iceedge-data ~/iceedge-bundle . --repo-type dataset
```
(Or on the website: dataset → **Files and versions → Add file → Upload files**, drag everything in.)
Your **`DATA_BUNDLE_URL`** is `https://huggingface.co/datasets/<your-hf-name>/iceedge-data/resolve/main`.

Each start checks manifest.json against `DATA_BUNDLE_SHA256`, every part, and every unpacked file. If
anything differs the site does not start (a wrong or tampered upload can never be loaded).

## Step 4 — GitHub read token (the repo is private)

GitHub → avatar → **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
Generate new token**. Repository access: *Only select repositories* → `National-Hockey-League`.
Permissions: **Contents: Read-only**. Expiration: 90 days (renew later). Copy it: **`GITHUB_TOKEN`** (build secret).

## Step 5 — Create the Space

1. huggingface.co → **New Space**. Name `iceedge`. SDK: **Docker** → **Blank**. Hardware: **CPU basic (free)**.
   Visibility: **Public** (the site has its own login; private Spaces need an HF login to view). Create.
2. In the Space: **Files → Add file → Create new file** twice, copying from this repo:
   - `README.md` ← contents of `deploy/hf-space/README.md`
   - `Dockerfile` ← contents of `deploy/hf-space/Dockerfile`
   (They pull the code from GitHub at build time; no code is copied by hand.)
3. Your site address will be `https://<your-hf-name>-iceedge.hf.space` (shown under **⋮ → Embed this Space**).

## Step 6 — Secrets and variables in the Space

Space → **Settings → Variables and secrets**. Use **New secret** for secrets, **New variable** for the rest.

| Name | Type | Value |
|---|---|---|
| `GITHUB_TOKEN` | secret | step 4 (used only while building) |
| `DATABASE_URL` | secret | step 1 |
| `HF_TOKEN` | secret | step 2 |
| `ICEEDGE_ADMIN_EMAIL` | secret | your email (owner account, admin page) |
| `ICEEDGE_ADMIN_PASSWORD` | secret | 14+ characters, not your email name, not repeated letters |
| `ICEEDGE_PUBLIC_ORIGIN` | variable | `https://<your-hf-name>-iceedge.hf.space` (no slash at the end) |
| `DATA_BUNDLE_URL` | variable | step 3 |
| `DATA_BUNDLE_SHA256` | variable | step 3 |
| `HF_STATE_REPO` | variable | `<your-hf-name>/iceedge-state` |
| mail settings | secret | optional: `ICEEDGE_MAIL_PROVIDER`, `RESEND_API_KEY` or `ICEEDGE_SMTP_*`, `ICEEDGE_MAIL_FROM` (verification/reset emails) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | secret | optional, step 8 |

Then **Settings → Factory rebuild**. Watch **Logs**: you should see `verified iceedge-data.tar.gz.part000`,
`data bundle: fetched`, `fixed pair: {'status': 'ok', ...}`, `ledger restore: ...`, then Waitress serving on 7860.

Safety built in: with `ICEEDGE_ENV=production` (set by the Dockerfile) the server **refuses to start** if the
admin password is under 14 characters or easy to guess, or if `ICEEDGE_PUBLIC_ORIGIN` is missing; new
sign-ups need 14+ characters; session cookies are `Secure; HttpOnly; SameSite=Strict`. The admin account is
created only on first boot; later changes use password recovery or `set_password.py`.

## Step 7 — Check it

1. Open `https://<space>/health` → `{"status": "ok"}`.
2. Open the site, sign in with the admin email/password → `/admin` should open.
3. Performance page shows the same NHL numbers as on the Mac (they come from Supabase).
4. Add the uptime monitor (UptimeRobot → New monitor → HTTP(s) → the `/health` URL → 5 minutes).
5. Next morning: yesterday's picks are graded and today's appear (04:00–08:00 UTC window).

## Step 8 — Google sign-in (optional)

1. console.cloud.google.com → create project `iceedge` → **APIs & Services → OAuth consent screen** →
   External → app name, your email → add scopes `openid`, `email` → Publish.
2. **Credentials → Create credentials → OAuth client ID → Web application**.
   - Authorized JavaScript origin: `https://<space>`
   - Authorized redirect URI: `https://<space>/api/auth/google/callback`
3. Put the client ID/secret into Space secrets `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and
   `GOOGLE_REDIRECT_URI` = the redirect URI above (must match exactly). Restart the Space.
   The redirect URI must use the same origin as `ICEEDGE_PUBLIC_ORIGIN`; if you add your own domain later,
   change both.

## Updating

- **Code**: merge to `main` on GitHub → Space **Factory rebuild** (pulls `main`).
- **Models/data**: step 3 again → update `DATA_BUNDLE_SHA256` variable → the Space restarts and fetches it.
- Localhost is unchanged: no `DATABASE_URL` = SQLite file, no `ICEEDGE_ENV` = 10-character rule.

## Render instead (only with a paid 2 GB instance)

The root `Dockerfile` also works on Render (it reads `$PORT`): New → Web Service → connect the GitHub repo →
Docker → same environment variables as step 6 (no `GITHUB_TOKEN` needed) → health check path: leave empty (the app rejects unknown Host headers, including platform probes).
The free 512 MB plan will run out of memory.

---

## Appendix: own Linux server (Oracle Always Free or any VM)

This is a short, ordered checklist for putting IceEdge on a real server. The detailed
reference, with the systemd units, Caddy, backups and the Mac launch agents, is
[`deploy/README.md`](../deploy/README.md). Nothing here has been published or bought.

## What runs

- **One process**: `python production.py` (Waitress, 8 threads, `127.0.0.1:8000`). It serves the
  pages and API, and it runs the background worker that saves pregame picks, learns results and
  retrains daily. Do not run two copies against the same database.
- **A reverse proxy** (Caddy, `deploy/Caddyfile`) in front, for HTTPS on your domain.
- **Data that must travel with it, kept private and out of git**: `data/active_model.json`, the release
  folder it points to (model `.joblib` + `.sha256` + CSVs), `data/processed/`, and the SQLite
  database (`ICEEDGE_DB`, default `data/iceedge.sqlite3`).

## Steps

1. A Linux VM with Python 3.11 (any small VM works; `deploy/oracle_setup.sh` is a free-tier script).
2. Copy the project to `/srv/iceedge` as an unprivileged `iceedge` user. Copy the private data above with `scp`/`rsync` (or build a bundle with `deploy/make_bundle.py`).
3. `python3.11 -m venv .venv && .venv/bin/pip install pip==26.2 setuptools==84.1.0 && .venv/bin/pip install -r requirements.txt`
4. `.venv/bin/python audit_dependencies.py`. It must report no advisories.
5. Create `/srv/iceedge/.env` (mode 600) with at least:
   - `ICEEDGE_PUBLIC_ORIGIN=https://your-domain`
   - mail settings for verification/reset emails (`ICEEDGE_MAIL_PROVIDER`, `ICEEDGE_SMTP_*` or `RESEND_API_KEY`, `ICEEDGE_MAIL_FROM`)
   - optional: `ICEEDGE_ADMIN_EMAILS`, Google/Apple sign-in `*_CLIENT_ID` / `*_CLIENT_SECRET`
6. Install `deploy/iceedge.service`, plus the backup and probe `.timer`/`.service` units, then `systemctl enable --now`.
7. Point DNS at the VM. Put your domain into `deploy/Caddyfile` and reload Caddy.
8. Check: `https://your-domain/api/status` answers, you can sign up and log in, and the next day's
   picks appear on the schedule board. The Performance page should show "Is the model on track?".

## Things that matter for honest numbers

- The server must stay **online around 04:00-08:00 UTC**. That is when last night's results are
  learned and pending picks are re-made with fresh inputs. See `docs/LIVE_PERFORMANCE_CHECK.md`
  for what went wrong when the home Mac lost its network.
- Never edit `prediction_snapshots` by hand. Picks are frozen before puck drop and scored automatically.
- Keep the daily backup timer on. Restoring is covered in `deploy/README.md`.
