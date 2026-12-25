# Winner model data feed fix (26 Dec 2026)

Short version: three holes in the winner model's data are now filled, and the starting goalie is now saved before each game. **The goal model was not touched. The live winner model was not switched.** Retrained on the clean data, the same winner model is not clearly better (table below), so the switch stays off.

## What was broken
1. **Shootout scores.** Since 2020-21, the history stores shootout games with a tied score (for example 5-5). The fast Elo input skips tied scores. So for all 585 shootout games, the training rows had "fast Elo = 0", while the live server gives the real value. The model learned from a number that depended on the result.
2. **No venue time zone, fake start times.** Every game since 2020-21 had no venue time zone and a placeholder start of 12:00 UTC. The two travel inputs (time-zone change since the last game, distance in time zones from home) were 0 for six seasons.
3. **No saved starting goalie.** The goalie who really starts is not saved before the game, so the model can never use it later without cheating.

## What was fixed
All of this is in `nhl_winner_feed.py`. The file `game.csv` is **not changed**. The goal model reads its own history (`goals/…`) and never reads the new feed. A test proves this: every file outside `data/winner_feed/` stays byte-identical, and no goal-model file mentions the feed.

1. **Winner-only feed file:** `data/winner_feed/game_winner_feed.csv`. It holds, per game, the official start time (UTC), the venue UTC offset and time zone, neutral site, the last period (REG/OT/SO) and the official final score. In the official final score, the shootout winner gets +1 goal, which is the standard NHL rule and how the NHL API reports finals. The data comes from `api-web.nhle.com/v1/club-schedule-season/<club>/<season>`, which is free and needs no key. That is 32 small requests per season, with a 0.35 s pause between them.
   - **Backfill done locally:** 8,772 games, seasons 2020-21 to 2026-27 (868 + 1,312 × 5 + 1,344 scheduled this season). All 585 stored shootout games were found. The API's shootout winner agrees 100% with the stored winner flag. 8,003 games got their real venue time zone.
   - If the API ever misses a game, the stored winner flag is used as a fallback. Old genuine ties from before 2005 are left alone.
2. **The corrected copy is used only by a `clean_v1` winner model.** `clean_history()` returns a copy of the game table with the shootout winner +1 and the real venue offsets. It is used only when the active winner model's version contains `clean_v1`. The same applies to the nightly retrain (`app.py`). Today's live model is `adaptive_v1`, so nothing it reads has changed.
   - For an upcoming game, the server uses the home venue's real offset at puck drop, taking daylight saving into account. That is the same number training stores.
   - Tests check that serving equals training for shootout games. A one-off check on real data matched to 4 decimals for 5 recent shootout games, including travel inputs.
   - Start times inside the model were deliberately **not** changed. Rest and back-to-back inputs count calendar days, and the noon placeholder keeps that rule the same in training and serving.
3. **Starting goalie capture.** There is a new GitHub Actions step, `winner_feed`, after `inputs` and on every run:
   - For games starting within 2 hours, it reads the NHL's official roster report (the same free nhl.com source `nhl_pregame.py` already parses).
   - It saves the starting goalie of each team with `captured_at` to `data/winner_feed/starting_goalies.jsonl`. A line is written only when `captured_at` is before the start time, and again only if the starter changes.
   - The file is carried in the private HF state (`deploy/actions_state.py`). The model does not use it yet (`used_by_model: false`). `pregame_goalies()` returns only captures made before a given start time.
   - The log line looks like: `winner feed: … starting goalies saved N, checked N, not yet published N, errors N, games with a pregame starter so far N`.
   - Honest limit: the free NHL API has no "probable goalie" field. On 27 Dec, the landing, boxscore and right-rail pages had only season leaders, which are not starters. The official roster report usually appears shortly before puck drop, so some games may start before it is published. Those are counted as "not yet published". Paid feeds and scraping third-party sites were not used.
   - The schedule feed refreshes at most once every 20 hours (32 requests). The first live run backfills all seasons, about 224 requests and roughly 2 minutes. A provider failure never stops the run: the old feed is kept, and the failure is logged.

## Measurement (strict walk-forward, daily refit, data to 19 Dec 2026)
Script: `research/data_feed_eval_2026_12.py`. Output: `docs/data_feed_eval_2026_12.json`. The recipe is fixed (adaptive_v1: C=0.03, season half-life 4), so the seasons only report results and choose nothing. "Live" means trained like today and fed what the live server computes.

| Season | Games | Live acc | Clean acc | Live log loss | Clean log loss | Acc gain (95% range) | Log-loss gain (95% range) |
|---|---|---|---|---|---|---|---|
| 2024-25 (selection) | 1,309 | 59.3% | 59.2% | 0.6595 | 0.6591 | -0.1 (-0.9 to +0.8) | +0.0004 (-0.0007 to +0.0016) |
| 2025-26 (test) | 1,309 | 54.5% | 54.7% | 0.6874 | 0.6880 | +0.2 (-0.8 to +1.3) | -0.0005 (-0.0022 to +0.0011) |
| 2026-27 (test) | 575 | 61.7% | 61.0% | 0.6557 | 0.6563 | -0.7 (-1.9 to +0.4) | -0.0006 (-0.0024 to +0.0011) |

A positive log-loss gain means clean is better. **The clean retrain does not beat live on both test seasons. Every difference is inside noise, so no switch was prepared and nothing changes live.** The clean data still matters:
- Training and serving now compute the same values.
- The travel inputs are alive again: 41% / 59% of recent games now have a non-zero value.
- Any future retrain or new model should start from the clean feed.

## What comes next
- Let the starting goalie file fill up for a few weeks. Then test "starter vs usual starter" as a winner input, using only captures made before the game.
- At the next real winner model change, train on the clean feed (`clean_v1`) and gate it with the usual rule: better accuracy and log loss on both test seasons.
- Note for that later switch: goal picks use the winner probability. The v2 goal model reweights the score grid with it and keeps the picked score on the predicted winner's side. Any winner switch must re-check goal picks first.

## Rollback
Nothing changed for the live models. To stop the collection, remove the `winner_feed` step from `deploy/actions_job.py`. It is independent of every other step.
