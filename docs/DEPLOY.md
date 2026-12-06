# Hosting checklist (not published)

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
