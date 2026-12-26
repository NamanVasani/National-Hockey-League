# Put IceEdge online for ₹0: Render + GitHub Actions + Supabase

How it works, in one line each:

- **Supabase (free Postgres, 500 MB)** keeps accounts, saved picks, and a ready-made copy of every page and answer.
- **GitHub Actions (free for public repos)** does the heavy work every 30 minutes and once a day: saves picks 5 hours
  before each game, reads final scores, marks right/wrong, retrains, and refreshes the ready-made answers in Supabase.
- **Render (free web service, 512 MB)** runs a small web server: sign-in, sign-up and pages. It loads no models.
- **Hugging Face (free private dataset)** keeps the model and pipeline files between Actions runs.

Free-plan limits to know: Render sleeps after 15 minutes without visitors (the first visit then takes about a
minute). Live scores online update every 30 minutes (on the Mac they update every 15 seconds); the page says how
old the data is.

## 1. Supabase (already created: project "IceEdge", ref `nadqhkblxowbbezdrexf`, Mumbai)

1. Open supabase.com → project **IceEdge** → **Connect** (top bar).
2. Choose **Session pooler**. Copy the URI. It looks like
   `postgresql://postgres.nadqhkblxowbbezdrexf:[YOUR-PASSWORD]@aws-1-ap-south-1.pooler.supabase.com:5432/postgres`
   (tested 16 Dec: the host is `aws-1-ap-south-1`, not `aws-0`).
3. Replace `[YOUR-PASSWORD]` with the database password (saved in your Mac Keychain as
   "Supabase IceEdge DB password"). If the password has symbols like `@ # / ?`, they must be URL-encoded (Claude can do it). Add `?sslmode=require` at the end. This full line is your **DATABASE_URL**.
   Keep it secret: never put it in a file in the repository.

## 2. Hugging Face private dataset (keeps model files between runs)

1. Sign in at huggingface.co → avatar → **Settings → Access Tokens → Create new token** → type **Write** →
   name `iceedge-actions` → create → copy it. This is **HF_TOKEN**.
2. Pick a dataset name: `<your-hf-username>/iceedge-state`. This is **HF_STATE_REPO**. (The first upload creates
   it as **private**.)
3. First upload, on the Mac (Claude can run this for you; it takes ~10 minutes and uploads ~0.5 GB):

   ```
   cd /Volumes/ProjectsSSD/PROJECT/NHL_PREDICTION
   .venv/bin/python deploy/actions_state.py pack --out /Volumes/ProjectsSSD/work/iceedge-state
   HF_TOKEN=... HF_STATE_REPO=<you>/iceedge-state .venv/bin/python deploy/actions_state.py push --dir /Volumes/ProjectsSSD/work/iceedge-state
   ```

4. Copy the saved picks/accounts from the Mac into Supabase once:
   `DATABASE_URL='...' .venv/bin/python deploy/migrate_accounts.py`

## 3. GitHub secrets

GitHub → repository **National-Hockey-League → Settings → Secrets and variables → Actions → New repository
secret**. Add these four:

| Name | Value |
|---|---|
| `DATABASE_URL` | the Supabase line from step 1 |
| `HF_TOKEN` | the token from step 2 |
| `HF_STATE_REPO` | `<your-hf-username>/iceedge-state` |
| `ICEEDGE_ADMIN_EMAILS` | your sign-in email (admin page access) |

Then **Actions → NHL pipeline → Run workflow → mode `daily`** once. It fills Supabase with every page (about
10-25 minutes). After that it runs by itself every 30 minutes.

## 4. Render

1. Sign up at render.com with **GitHub** (free, no card).
2. **New → Blueprint** → pick the `National-Hockey-League` repository → Render reads `render.yaml` → **Apply**.
3. It asks for three values:
   - `DATABASE_URL`: the same Supabase line
   - `ICEEDGE_PUBLIC_ORIGIN`: `https://iceedge.onrender.com` (use the address Render shows for your service;
     if it differs, change this value to match and press **Save, rebuild and deploy**)
   - `ICEEDGE_ADMIN_EMAILS`: your email
4. Wait for **Live**. Open the address, sign up, and check every page.
   `https://<address>/health` should say `{"status":"ok"}`, `/ready` says whether Actions published recently.

## What runs where

| Job | Where | When |
|---|---|---|
| Sign-in, pages, JSON | Render (`deploy/render_web.py`) | on every visit; page design (`web/`, `page_render.py`) updates with each deploy |
| 5-hour picks, lineups, finals, right/wrong, learning | Actions (`deploy/actions_job.py cycle`) | every 30 min |
| Goal-model training + full page refresh | Actions (`deploy/actions_job.py daily`) | 10:15 UTC daily |
| Model and pipeline files | Hugging Face private dataset (`deploy/actions_state.py`) | saved after every run |

Missed or late runs: GitHub can start scheduled runs late or skip some. The next run notices the gap
(`catchup.py`, more than 90 minutes) and catches up; games that started during a gap without a saved pick are
recorded as missed, never back-filled — same rule as on the Mac.

Local Mac mode is unchanged: without `DATABASE_URL` the app uses the SQLite files exactly as before.
