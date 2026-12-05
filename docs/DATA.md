# Data

None of the data is in git (`*.csv` and `data/` are ignored). The full raw folder is about 1.5 GB, but the
model only needs four small tables.

| Source | What | Used for |
| --- | --- | --- |
| [Kaggle: NHL Game Data](https://www.kaggle.com/datasets/martinellis/nhl-game-data) (free account) | 2000–2020 games, team and goalie box scores | Training history |
| [Official NHL stats API](https://api.nhle.com/stats/rest/en) (public, no key) | Recent regular seasons, schedules, live scores | Recent history + live site |
| ESPN public scoreboards | Other sports (beta) | Beta sports only |

## Build it

```bash
scripts/get_data.sh                       # Kaggle CSVs (if missing) + NHL API merge -> data/processed/
.venv/bin/python NHL.py --data-dir data/processed   # train, evaluate, save nhl_model_final.joblib (+ .sha256)
.venv/bin/python scripts/baselines.py     # naive baselines on the validation and test seasons
```

Only `game.csv`, `game_teams_stats.csv`, `game_goalie_stats.csv` and `team_info.csv` are read from the Kaggle
set. `update_data.py` validates season IDs, required fields, duplicate keys and team relationships, and writes
files atomically. Large play-by-play files (`game_plays*.csv`, `game_shifts.csv`) are only used by research scripts.

## Rules

- One row = one regular-season game. Target = home team wins (including overtime/shootout).
- Every feature must be known before puck drop. Splits are by season, oldest to newest — never shuffled.
- Runtime data (SQLite accounts, saved picks, model releases, backups) lives in `data/` and stays private.
