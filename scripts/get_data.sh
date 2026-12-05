#!/usr/bin/env bash
# Fetch and build the NHL training data. Nothing here is committed to git (*.csv and data/ are ignored).
#
# 1. Legacy history (2000-2020): Kaggle "NHL Game Data" (martinellis/nhl-game-data), free account needed.
#    Only 4 of its files are used by the model: game, game_teams_stats, game_goalie_stats, team_info.
# 2. Recent seasons: pulled from the official public NHL stats API by update_data.py and merged.
#
# Usage: scripts/get_data.sh            (needs ~/.kaggle/kaggle.json, or place the CSVs in the repo root yourself)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
NEEDED=(game.csv game_teams_stats.csv game_goalie_stats.csv team_info.csv)

missing=0
for f in "${NEEDED[@]}"; do [[ -f "$f" ]] || missing=1; done
if [[ $missing == 1 ]]; then
  if ! command -v kaggle >/dev/null; then
    echo "Missing legacy CSVs. Either:"
    echo "  pip install kaggle && put your API token in ~/.kaggle/kaggle.json, then re-run, or"
    echo "  download https://www.kaggle.com/datasets/martinellis/nhl-game-data and copy ${NEEDED[*]} here."
    exit 1
  fi
  tmp="$(mktemp -d)"
  kaggle datasets download -d martinellis/nhl-game-data -p "$tmp"
  for f in "${NEEDED[@]}"; do unzip -o -q "$tmp"/*.zip "$f" -d .; done
  rm -rf "$tmp"
fi

# Merge legacy CSVs with completed regular-season games from api.nhle.com -> data/processed/
"$PY" update_data.py
echo "Data ready in data/processed/. Train with: $PY NHL.py --data-dir data/processed"
