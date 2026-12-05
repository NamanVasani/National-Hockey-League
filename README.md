# IceEdge — NHL game predictions

**IceEdge predicts who wins an NHL game before puck drop**, freezes that pick, and grades itself after the final
horn. It is a full product, not a notebook: a daily data pipeline, a retraining job with a promotion guard,
a web app with accounts, and an honest scoreboard of its own hits and misses.

NHL is the main story. The same engine was later stretched to football, basketball, tennis and volleyball —
those pages are clearly marked **Beta**.

![IceEdge demo: dashboard, today's frozen picks, live performance ledger, model page](docs/media/demo.gif)

<sub>53-second walkthrough recorded from the real app with real predictions ([mp4](docs/media/demo.mp4)).</sub>

## The problem

Hockey is one of the hardest sports to predict: low scoring, lots of luck, and a home-ice edge of only a few
points. Most "AI picks" sites quote big accuracy numbers with no baseline and no proof the pick was made before
the game. IceEdge's goal is the opposite: a modest model, measured honestly against simple baselines, with every
pick timestamped before the game starts.

## How it works

1. **Data** — 2000–2020 history (Kaggle) merged with recent seasons from the official NHL API ([docs/DATA.md](docs/DATA.md)).
2. **Features (pre-game only)** — last-10-game form for each team, the likely goalie's last 10 starts, season
   form, rest days and an Elo rating.
3. **Model** — scikit-learn logistic regression / tree ensembles; the configuration is chosen on the earlier
   validation season by log loss, then checked once on a later season it never saw.
4. **Daily loop** — after each full NHL game day the server pulls results, retrains, and only promotes the new
   model if it is no worse on validation accuracy, log loss, Brier score and calibration. The previous release is
   kept for instant rollback.
5. **Truth ledger** — the first pregame pick for each game is frozen in SQLite with the model's SHA-256. It turns
   TRUE/FALSE after the final; a game first seen after it started is never scored.

## Results vs baselines

All numbers are **time-ordered**: the model is fitted on earlier seasons and judged on later ones. Nothing is
shuffled, and the test season was not used to choose the model.

| Winner accuracy (regular season, incl. OT/SO) | 2024–25 validation | 2025–26 test |
| --- | ---: | ---: |
| Home team always wins | 56.3% | 52.2% |
| Better record so far this season wins | 56.4% | 53.9% |
| Better record last season wins | 56.3% | 51.4% |
| **IceEdge model** | **59.6%** | **55.0%** |

- Across four earlier walk-forward seasons (5,242 games) the model averaged **60.7%**.
- Live, this season, frozen-before-puck-drop picks: **58.4%** (216 of 370) as of 5 Dec 2026; 68% when the model
  gave a team 60%+.
- Takeaway: a real but small edge — roughly +1 to +3 points over the best naive rule. That is about what public
  hockey models achieve; anyone claiming 70–80% on every game is not being honest.

Baselines use all 1,312 games per season; the model is scored on the 1,309 with complete pre-game features.
Baselines are reproducible with `python scripts/baselines.py`; model metrics come from the saved release
(`promotion.json`, `test_metrics`).

**Goals (experimental).** A separate model predicts each team's goals with a mean absolute error of **1.42 goals**
per side. Exact final scores are right only about **7%** of the time, so the goal pages are labelled
*Experimental* and are not a headline claim.

## Limitations

- The edge is small and seasons vary (the 2025–26 test was harder than 2024–25 for every method).
- No confirmed starting goalies, injuries or line-ups as inputs yet; no betting odds are used.
- Beta sports reuse the same approach with less tuning and thinner history; treat them as experiments.
- Predictions are estimates, not betting advice.

## Run it locally

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
scripts/get_data.sh                          # data -> data/processed (see docs/DATA.md)
python NHL.py --data-dir data/processed      # train + save the model
python app.py                                # http://127.0.0.1:8000 (fails clearly if the port is busy)
python NHL.py --data-dir data/processed --home COL --away VGK   # one-off prediction in the terminal
```

Tests — every check script (54 Python + 12 JavaScript) runs under one runner, also in GitHub Actions:

```bash
python -m pytest
```

Deployment (Oracle Cloud free tier + Caddy HTTPS + systemd) is scripted and documented in [DEPLOY.md](DEPLOY.md).
Security notes: [SECURITY.md](SECURITY.md).

## Tech stack

Python 3.11 · pandas · scikit-learn · Waitress (WSGI) · SQLite · vanilla JS + Canvas · Three.js (3D football) ·
Playwright (demo recording) · pytest + GitHub Actions · Caddy + systemd.

```
app.py, production.py     web server, routes, daily worker
iceedge/                  config, page routes, result settling, sport catalogue
NHL.py, update_data.py    NHL features, training, data pipeline
goal_*.py, nhl_*.py       goal model (experimental) and NHL research
sports.py                 beta sports
web/                      frontend (canvas/3D animations, loop-safe mp4 assets)
scripts/                  data download, baselines, demo recording, loop-safe video encoder
docs/archive/             earlier audit, status and research notes
```
