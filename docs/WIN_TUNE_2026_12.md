# Winner model tuning study (26 Dec 2026): nothing ships

Script: `research/win_tune_2026_12.py`, which writes `docs/win_tune_2026_12.json`. The goal model was not touched, and no live file or saved pick was changed.

## How it was tested
- Strict walk-forward with a daily refit. For each game day, every model is trained only on games from earlier days and then predicts that day.
- Every choice was made on season 2024-25 only. The test seasons are 2025-26 (1,309 games) and 2026-27 up to 19 Dec (575 games, the newest data copy). The test seasons chose nothing.
- Ship rule: a new model must beat live `adaptive_v1` on both test seasons in accuracy and log loss. It must also pick home closer to how often home really wins, and its calibration must not be worse.

## What was tried (all chosen on 2024-25)
- An Elo grid of 240 settings: K 6-30, home bonus 0/25/35/50 or following the season, season-start pull to the mean 0/25/50%, and with or without goal margin. Best: K=6, home +50, keep 75% between seasons, with margin. Alone, it is clearly better than the old Elo settings (K=20, +35): log loss 0.666 vs 0.6755 on 2024-25.
- Logistic regression on all inputs plus the tuned Elo. Also a lean set of 15 inputs. C 0.003-0.1, with season weights (half-life 2 or 4 seasons, or none).
- Gradient boosting, and a logistic + boosting blend.
- Platt recalibration fitted on the season before. It did not help on 2024-25 (0.6572 both ways), so it was not used.
- Rest, back-to-back, time-zone travel, GSAx, PP%/PK%, save % and shot share were already in the live inputs. No starting goalie that was known before the game exists in the history, so goalie inputs stay "recent team / last starter".
- Chosen on 2024-25: lean logistic, C=0.03, season half-life 4 (log loss 0.6572 vs adaptive_v1 0.6595).

## Results on the test seasons
"adaptive_v1 (live)" is trained exactly like live and fed the values the live server really computes (see the leak below).

| Model | 2025-26 acc | 2025-26 log loss | 2025-26 home picks | 2026-27 acc | 2026-27 log loss | 2026-27 home picks |
|---|---|---|---|---|---|---|
| Always home | 52.2% | 0.6930 | 100% | 52.0% | 0.6932 | 100% |
| OLD (before 24 Dec) | 54.1% | 0.6866 | 66.5% | 60.9% | 0.6567 | 65.4% |
| **adaptive_v1 (live)** | **54.5%** | **0.6874** | 65.6% | **61.7%** | **0.6557** | 63.5% |
| adaptive_v1, retrained without the leak | 54.9% | 0.6877 | 66.5% | 61.4% | 0.6561 | 63.5% |
| NEW candidate (lean + tuned Elo) | 53.9% | 0.6888 | 66.8% | 61.0% | 0.6573 | 63.5% |

Home teams really won 52.2% (2025-26) and 52.0% (2026-27).

NEW vs live, with 95% bootstrap ranges: accuracy -0.6 points (-2.1 to +0.8) and -0.7 points (-2.8 to +1.2). Log loss is worse by 0.0013 and 0.0016. **It fails the ship rule, so nothing ships.** The leak-free retrain is the same within noise: +0.4 / -0.4 points.

Overfitting check: training log loss is about 0.666 vs 0.687 / 0.656 on the tests. This is a normal gap, and it is not overfitting.

## Where the winner model really lacks
1. **Leak in the adaptive_v1 training rows (found here).** In recent data, shootout games are stored with a tied score, for example 5-5. `nhl_win_adaptive.fast_elo` skips tied scores, so `diff_elo_fast` is exactly 0 for all 585 shootout games in training and backtests. The live server computes the real pregame value for the same games, for example 96.8. The model therefore learns that "0 means coin flip", which the result decided. The 24-Dec backtest (54.7 / 62.1%) was slightly flattering. Measured honestly, live adaptive_v1 is about 54.5 / 61.7%. Retraining without the leak does not change accuracy in a measurable way. The fix is cheap and is worth doing with the next real model change, but on its own it does not pass the ship rule.
2. **Travel inputs have been dead since 2020.** Every game since 2020-21 has no venue time zone and a placeholder 12:00 UTC start in `game.csv`, so `diff_tz_shift` / `diff_tz_from_home` are 0 for six seasons. If the live schedule gives real time zones, training and serving disagree.
3. **The hard limit is the sport.** Coin-flip games (50-55% confidence) are about a third of all games, and every model gets about 49-59% of them right. Most of the variation is luck: shootouts, goalies and bounces. Home over-picking (about 64-67% home picks) comes from many games leaning slightly home, not from a bad home bonus. Every honest calibrated model here does it.

## What to watch live
- The settled live record by confidence band. 65%+ picks should stay around 70-75%, and 50-55% picks around 50-55%.
- After the Christmas break, compare the 24-Dec switch on at least 150 new settled games before judging it.
- Next improvement ideas with real signal: the probable starting goalie (the daily lineup feed, saved before puck drop), then fixing the shootout score and venue time zone in the data feed. Retrain only after enough clean data exists.

## Rollback
Nothing changed live, so there is nothing to roll back. The existing switch still works: GitHub variable `ICEEDGE_WINNER_MODEL=previous`.
