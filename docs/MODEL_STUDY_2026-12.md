# Model study, December 2026 (all sports)

Written for a beginner. Every number comes from a script in `research/` and a JSON file in `docs/`.
You can re-run them:

| What | Script | Results |
|---|---|---|
| NHL win model | `research/model_study_2026_12.py` | `docs/model_study_2026_12.json` |
| NHL goals / score model | `research/goal_model_study_2026_12.py` | `docs/goal_model_study_2026_12.json` |
| Other sports, winner models | `research/sports_model_study_2026_12.py` | `docs/sports_model_study_2026_12.json` |

## The rules we followed (why you can trust the numbers)

- **No peeking at the future.** Every input for a game uses only games that finished *before* it
  started. A test (`test_model_study_2026_12.py`) changes one game's result and checks that the
  inputs for that game and every earlier game stay exactly the same. We also broke a feature on
  purpose to make sure the test catches it. It does.
- **Time order only.** We train on older seasons, choose settings on the next season
  ("validation"), then score the final choice **once** on a later season it has never seen ("test").
  The scripts check this order in code.
- **Fair comparison.** The current production model is refit the same way and scored on the
  **same test games**. We use a "paired bootstrap" to get a 95% range for the difference.
- **Promotion rule.** A new model replaces production only if its test accuracy is at least as
  good **and** its log loss is lower. Log loss scores how honest the probabilities are. Lower is better.

## Summary table

| Sport / competition | Model | Production (test) | Best new (test) | Live record | Promoted? |
|---|---|---|---|---|---|
| NHL win | win | 55.4% | 54.0% | 59.1% (224-155) | **No** (accuracy lower) |
| NHL goals | score | exact 7.3%* | exact 4.6% (league avg 5.5%) | exact 1.5%, total MAE 1.94 (66) | **No** |
| NBA | winner | 70.3% | 69.9% | 63.6% (173/272) | No |
| WNBA | winner | 73.4% | 70.7% | 2/4 | No |
| Premier League (eng.1) | 3-way | 52.4% | 52.4% | 37.7% (23/61) | No |
| La Liga (esp.1) | 3-way | 53.5% | 53.1% | 51.7% (31/60) | No |
| Bundesliga (ger.1) | 3-way | 51.7% | 52.3% | 57.1% (28/49) | Yes (v4 offered) |
| Serie A (ita.1) | 3-way | 53.3% | 53.6% | 59.4% (41/69) | No (log loss worse) |
| Ligue 1 (fra.1) | 3-way | 51.7% | 52.2% | 51.8% (29/56) | Yes (v4 offered) |
| Champions League | 3-way | 61.6% | 61.4% | 55.6% (25/45) | No |
| Europa League | 3-way | 52.6% | 53.7% | 46.3% (25/54) | Yes (v4 offered) |
| Conference League | 3-way | 52.1% | 53.2% | 44.4% (24/54) | No (log loss worse) |
| Nations League | 3-way | 49.4% | 48.8% | 59.1% (26/44) | No |
| Int. friendlies | 3-way | 53.3% | 54.6% | 67.6% (25/37) | Yes (v4 offered) |
| Tennis ATP | winner | 64.6% | 64.6% | 64.8% (142/219)† | Yes (v4 offered) |
| Tennis WTA | winner | 63.4% | 64.7% | 67.2% (272/405)† | **Yes** (v4, clear gain) |
| Volleyball NCAA women | winner | 74.8% | 77.3% | 72.8% (1194/1641) | **Yes** (v4, clear gain) |
| Volleyball NCAA men | winner | 76.3% | 77.9% | none yet | Yes (v4 offered) |
| Rugby internationals | winner | skipped: 771 matches | | 1/4 | No |

† Tennis live figures corrected 2026-12-07: the earlier 53.3% (144/270) and 53.4% (272/509) divided correct picks by *all* stored picks, including 49 + 104 excluded ones (mostly forecasts made for undecided "TBD" draw slots). See [TENNIS_LIVE_GAP.md](TENNIS_LIVE_GAP.md).

\* The production NHL score model was scored by its own protocol on games from Dec 2021 onward,
so it is not a same-games comparison.

"v4 offered" means: the new features are now *offered* to that competition's normal nightly
retrain. The service's existing safety check (validation only, never the test) still decides.
It keeps the old model if the new one is worse. For the bold rows, the paired 95% range for the
accuracy gain is above zero. For the other "Yes" rows the gain is small and could be luck. They
passed the rule, so they are offered, but expect little change.

## 1. NHL win model (the main one)

**What we tried.** We added one family of inputs at a time to the production inputs and
measured on the 2024-25 validation season (lower log loss = better):

| Inputs | Validation accuracy | Validation log loss | Helped? |
|---|---|---|---|
| Production inputs only | 59.4% | 0.6649 | baseline |
| + rest / back-to-back / time-zone travel | 58.9% | 0.6632 | a little |
| + form at 5/20 games and decayed form | 59.1% | 0.6643 | a little |
| + power play % / penalty kill % | 59.4% | 0.6650 | no |
| + shot share | 58.1% | 0.6626 | a little |
| + standings (points %, goal difference) | 58.8% | 0.6639 | a little |
| + margin Elo with season regression | 58.2% | 0.6649 | no |
| + head-to-head | 59.1% | 0.6652 | no (noise, as expected) |
| + team goalie quality (last starter's GSAx, team save %) | 59.1% | 0.6642 | a little |
| + actual starting goalie (**not usable live**) | 59.5% | 0.6656 | no |
| All usable families | 59.1% | 0.6601 | yes, for probabilities |
| Only the helpful families | 59.5% | 0.6599 | best |

- **Goalie.** The live service does not know the confirmed starter before puck drop. So we could
  not use "who is actually starting". We tested it anyway as a ceiling. Even knowing the real
  starter did not help on this data.
- **Injuries.** Skipped. There is no reliable injury history to train on, and none live.
- **Travel distance.** There are no arena coordinates in the data, so we used the time-zone change.
- **Models.** We tried regularised logistic regression, gradient boosting and a 50/50 mix of the
  two. Settings were tuned on earlier seasons with rolling time-ordered folds. The best on
  validation was logistic regression with the helpful families.

**Final test (2025-26, 1,307 games, touched once):**

| Model | Accuracy (95% range) | Log loss | Brier | AUC |
|---|---|---|---|---|
| Always pick home | 52.1% | | | |
| Elo formula | 52.6% | 0.7005 | 0.2530 | 0.544 |
| **Production** | **55.4%** (52.7-58.2) | 0.6900 | 0.2483 | 0.556 |
| Best new model | 54.0% (51.2-56.8) | 0.6897 | 0.2482 | 0.561 |
| Best new + Platt calibration | 53.0% | 0.6921 | 0.2494 | 0.561 |
| Best new + isotonic calibration | 53.3% | 0.6959 | 0.2507 | 0.561 |

Paired difference, new minus production: accuracy **-1.4 points** (range -3.6 to +0.8). Log loss
-0.0004 (range -0.0059 to +0.0053). The new model's probabilities are a touch better, but it
picks the winner less often. **Decision: keep production.** This matches the July study
(`docs/model_study.json`). Extra inputs sharpen the probabilities, but they do not add correct picks.

**Calibration.** Fitting a calibrator on the validation season made the test worse. The 2025-26
season simply behaved differently from 2024-25. Production is already well calibrated
(calibration error 0.026).

### High-confidence picks

Accuracy by how sure the model was (production, held-out 2025-26 test):

| Picked team's probability | Share of games | Accuracy |
|---|---|---|
| 50-55% | 39% | 54.8% |
| 55-60% | 31% | 50.6% |
| 60-65% | 19% | 59.1% |
| 65-70% | 7% | 66.3% |
| 70%+ | 4% | 60.4% |

| Most confident | Games | Held-out test accuracy (95% range) | Live 2026-27 (95% range) |
|---|---|---|---|
| Top 10% | 131 / 38 | 64.9% (56-73) | 76.3% (61-87) |
| Top 20% | 261 / 76 | 62.5% (56-68) | 75.0% (64-83) |
| Top 30% | 392 / 114 | 61.0% (56-66) | 70.2% (61-78) |
| All | 1,307 / 379 | 55.4% | 59.1% |

Honest reading: on a full unseen season the surest ~30% of picks were right about **61%** of the
time. Live this season the same group is at **70%**, but on only 114 games, and the season has
run a bit hot overall. Plan on 60-65% for confident picks, not 75%.

**Website change (additive).** The Performance page already had a "Confident picks (60%+)" card.
It now also shows **coverage**: what share of settled picks were confident (e.g. "Covers 30% of
settled picks"), plus the held-out reference above. Nothing was removed.

### Why 65-75% overall is not realistic in hockey

- About 1 in 4 NHL games goes to overtime or a shootout. Those are close to coin flips.
- Hockey has few goals. One lucky bounce or a hot goalie decides many games.
- The NHL keeps teams level (salary cap, draft), so the gaps between teams are small.
- Betting markets, which use far more information, pick about 58-60% of NHL winners.
  Public models sit at 55-60%. A season-long 65%+ would beat the markets by a wide margin.
- A realistic goal is **57-60% overall** in a normal season, and about 60-65% on the confident picks.

## 2. NHL goals / exact score

**What we tried** (same seasons as above). We compared three things:

- a league-average Poisson model, which only knows home versus away;
- a team-strength Poisson model, which uses each team's decayed goals for and against;
- a richer model that adds shots, power play / penalty kill, opposing goalie save %, back-to-back and Elo.

We also checked a negative binomial model. Goals have variance 2.85 against a mean of 2.90, so
plain Poisson already fits. Negative binomial changed nothing.

| Test 2025-26 | Exact score | Total goals MAE | Over/under 5.5 right | Score log loss |
|---|---|---|---|---|
| League average Poisson | 5.5% | 1.846 | 57.5% | 3.879 |
| Team-strength Poisson | 4.6% | 1.838 | 56.8% | 3.859 |

The team model gives slightly better probabilities (log loss), but it does not hit more exact
scores. Exact NHL scores land only about 5-7% of the time even for good models. Live, the
production score picks hit 1 of 66 exact scores (1.5%), with a total-goals error of 1.94.
**Decision: no change.** The production score model was not refit on this split, so we claim no
same-games comparison. Score picks should be shown as rough guides, not forecasts to bet on.

## 3. Other sports (winner models)

All of these use the shared sports pipeline (`sports.py`). The test window is the same last 20%
of matches that the production check uses. We added four inputs, all computed from earlier days only:

- **Margin Elo:** an Elo rating that moves more after big wins.
- **Decayed margin form:** recent score margins, with older games counting less.
- **Last-20 win share:** the share of the last 20 games won.
- **Surface-blended Elo:** for tennis, where the court surface is known.

Football is scored 3-way (home / draw / away), against "always pick the most common result".

- **Basketball (NBA, WNBA).** Production is already strong on held-out games (NBA 70%). The new
  inputs did not help, so nothing changes. NBA live is 63.6% on 272 picks. That is lower than the
  test, but its 95% range (58-69%) is not far off.
- **Football.** The big leagues sit at 51-54% 3-way, against 41-45% for "always home". That is
  normal: draws are about 25% of games and nearly impossible to call. Small gains came in
  Bundesliga, Ligue 1, Europa League and friendlies (offered v4). Every one of them is inside
  the noise range. The Premier League's live 23/61 (38%) is poor, but 61 picks is a small sample.
  The held-out test says 52%.
- **Tennis.** Surface-aware Elo already existed. The blended surface Elo helped WTA clearly
  (+1.3 points, range +0.1 to +2.4) and was neutral on ATP. Surface is only known for Grand
  Slams, which limits this. Live tennis (53%) is well below the held-out 63-65%. That gap is
  worth a separate look at how live tennis fixtures are captured.
- **Volleyball (NCAA).** The clearest win: women +2.5 points (range +1.4 to +3.6), with better
  log loss. Live women's volleyball is 72.8% over 1,641 picks, close to the test.
- **Rugby and table tennis.** Skipped. They have too little data (771 rugby matches, 4 settled
  live picks) and are retired from the site.

**Score models for other sports (live ledger).**

| Sport | Picks | Exact score | Both within tolerance | Total MAE |
|---|---|---|---|---|
| Football | 325 | 10.2% | 59.1% (±1 goal) | 1.43 |
| Basketball | 244 | 0% | 36.5% (±10 pts) | 16.1 |
| Tennis (sets) | 170 | 9.4% | 95.9% | 0.45 |
| Volleyball (sets) | 1,217 | 20.5% | 79.6% | 0.65 |

We did not run a separate tuning study for these score models in this pass. They are reported as-is.

**How the promotion works.** `sports.py` gained feature version `sport_context_v4`. Only the
competitions marked "Yes" above get v4 candidates (`V4_COMPETITIONS`). The others keep v3. On
the next retrain, the existing validation-only gate compares the v4 candidate with the refitted
current model and keeps whichever is better. Old v3 releases still load and serve exactly as before.

**Owner decision (2026-12-07):** v4 is enabled only for the two competitions whose held-out gain is clearly above noise — WTA and women's college volleyball. The other "Yes" rows passed by margins that could be luck, so they keep v3 for now.


## 4. Honest whole-project rating

| Area | Rating | Why |
|---|---|---|
| NHL win | Good (7/10) | 55% held-out, 59% live, honest calibration. Near the ceiling for public data. |
| NHL goals | Weak (4/10) | Barely beats league average. Exact scores are mostly luck. |
| NBA | Good (7/10) | 70% held-out. Live is a bit lower. |
| Football | Fair (5/10) | Normal for 3-way. Draws cap accuracy. Live sample is small. |
| Tennis | Fair (5/10) | 64% held-out, but only 53% live. Surface data is thin. |
| Volleyball | Good (7/10) | 75-77% held-out, 73% live on a big sample. |
| Engineering / honesty | Strong (8/10) | Leakage tests, frozen picks, checksummed releases, validation-only gates. |

**What limits it most:**

1. **No lineup data.** There are no confirmed goalies or starters, and no injuries, before the game.
2. **No betting-market prices.** Markets are the strongest single predictor in every sport.
3. **Thin data for some sports.** Tennis surfaces, rugby, WNBA and the cup competitions are small.
4. **Small live samples.** Most sports have under 100 settled picks, so live records swing by
   ±10 points from luck alone.

The best next step for accuracy is a reliable pregame lineup source, starting with NHL goalies.
More model tuning will not do much.
