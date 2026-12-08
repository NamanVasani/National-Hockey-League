# Goals, scores and winners: full audit (December 2026)

Plain-English summary for the owner. All numbers come from `research/goals_and_winners_2026_12.py`
(results in `docs/goals_and_winners_2026_12.json`) plus the earlier winner study
(`docs/sports_model_study_2026_12.json`, `docs/model_study_2026_12.json`). Data was read only from copies.

## The honest answer first

You asked for goal predictions at 50-70%. Here is what is realistic:

- **Exact score (e.g. "2-1")** cannot reach 50%. Held-out: NHL 7%, football 7-16%, basketball 0%.
  Even the best public models in the world sit at about 10-12% for football exact scores.
  Tennis and volleyball reach 33-40% only because there are just a few possible set scores.
- **Over/under and "total within ±1"** are the measures that *do* land in your 50-70% band:
  football total within ±1 goal is about 61-66%, NHL over/under 5.5 about 58%, volleyball
  over/under 3.5 sets about 78%. These are now shown on the site as a separate line.

## How we tested (why you can trust it)

- Every team's form uses only games from **earlier days**. A test changes one result and checks that
  no game on that day or before it changes (`test_goals_and_winners_2026_12.py`).
- We use the **same held-out test games** as the production score model (latest 20% of days; NHL: the
  full 2025-26 season). Settings were tuned only on the validation window before it. Test was run once.
- Baselines: **league average** and a **team-strength Poisson / Dixon-Coles** model (football, hockey),
  a **normal (bell-curve) points** model (basketball), and a **per-set strength** model (tennis, volleyball).
- 95% ranges from a paired bootstrap (1,000 resamples).
- **Promotion rule:** better held-out total-score error (MAE, range below zero) **and** better total-score
  log loss (an honest probability score).
- **Live numbers count only graded picks.** Excluded and pending picks are never in the denominator.

## Master table

"Held-out" = unseen test games. Live = this season, graded picks only (n). Score rows: exact / total within band /
over-under. Winner rows: accuracy (top-30% confidence accuracy).

| Sport | Competition | Prediction type | Current held-out | Current live (graded, n) | After improvement | Baseline | Can improve more? | Why |
|---|---|---|---|---|---|---|---|---|
| NHL | NHL | Winner | 55.4% (top30 61.0%) | 59.4% (389), top30 70.9% | 55.4% (no change) | Home 52.1% | No | OT/shootouts, no goalie/lineup feed |
| NHL | NHL | Score: exact / ±1 total / O-U 5.5 | 6.8% / 54.9% / 57.7% | 7.6% / 48.5% / 65.2% (66) | no change (team model 7.0% / 51.2% / 56.2%) | League 5.5%, MAE 1.86 | No | Goals are near-random; models tie league average |
| Basketball | NBA | Winner | 70.3% (top30 88.2%) | 63.3% (283), top30 76.5% | no change | Most common 55.8% | Small | Needs injuries/rest-day lineups |
| Basketball | NBA | Points: exact / total ±10 / ±5 / O-U 227.5 | 0.2% / 41.9% / – / 58.1% | 0.4% / 40.5% / 18.3% / 52.8% (252) | team model MAE 14.99 vs 15.19 (range crosses 0) | League MAE 15.92 | Small | Total spread ~19 pts is natural noise |
| Basketball | WNBA | Winner | 73.4% (top30 94.6%) | 2/4 | no change | 60.1% | No | Too few games |
| Basketball | WNBA | Points: total ±10 / O-U 165.5 | 47.5% / 75.2% | 3 graded | no change | League MAE 15.27 | No | Too few games |
| Football | 10 live comps (eng.1, esp.1, ger.1, ita.1, fra.1, UCL, UEL, UECL, Nations, friendlies) | Winner 3-way | 49-62% (top30 62-79%) | 38-68% (37-72 each; see notes) | Bundesliga, Ligue 1, UEL, friendlies v4 *offered* earlier | Most common 41-53% | Small | Draws ~25%, no market odds |
| Football | Premier League | Score: exact / ±1 total / O-U 2.5 | 11.7% / 64.5% / 55.3% | 4.3% / 66.0% / 46.8% (47) | no change | League MAE 1.28 | No | Model already = league average |
| Football | La Liga | Score | 15.9% / 66.0% / 55.8% | 8.2% / 61.2% / 49.0% (49) | Passed rule (MAE 1.25 vs 1.26) but exact drops to 14.6% | League MAE 1.31 | No | Gain tiny; not worth losing exact hits |
| Football | Serie A | Score | 13.7% / 63.5% / 50.2% | 8.6% / 62.1% / 56.9% (58) | Passed rule (MAE 1.27 vs 1.29, O-U 53.4%) but exact drops | League MAE 1.28 | No | Same as La Liga |
| Football | Champions League | Score | 7.3% / 54.9% / 56.5% | 0% / 42.3% / 53.8% (26) | **Clear pass**: MAE 1.56 vs 1.71, O-U 60.2%, exact 8.5% | League MAE 1.56 | Yes | Production is *worse than league average* here |
| Football | Bundesliga / Ligue 1 / friendlies | Score | 11.0 / 9.8 / 12.2% exact; ±1 61-62% | 4.7-18.5% exact; ±1 56-60% (27-43) | no change | League MAE 1.38-1.44 | No | Ties production |
| Football | Europa League | Score | 8.9% / 62.3% / 54.1% | 19.2% / 69.2% / 50% (26) | no change (team model worse) | League MAE 1.32 | No | Team model worse |
| Football | Conference L., Nations L., Copa, Euro, World Cup, CWC | Score | not testable (<100 supported games) | UECL 11.1% / 66.7% (18) | – | – | No | Too little history |
| Tennis | ATP | Winner | 64.6% (top30 74.3%) | 65.2% (221), top30 77.3% | v4 offered (neutral) | 52.1% | Small | Surface known only at Slams |
| Tennis | ATP | Sets: exact / total sets / O-U | 37.6% / 52.6% / 60.9% | 32.6% / 58.1% / 58.1% (43) | Team model: MAE 0.53 vs 0.60, exact 38.4%, but log loss worse | League MAE 0.54 | Small | Failed the probability check |
| Tennis | WTA | Winner | 63.4% → 64.7% (v4 on) | 67.2% (405), top30 84.4% | v4 live | 51.0% | Small | Thin surface data |
| Tennis | WTA | Sets | 33.5% / 63.5% / 63.5% | 24.4% / 68.5% / 68.5% (127) | Team model exact 40.4% but MAE/log loss worse | League MAE 0.50 | Small | Failed both checks |
| Volleyball | NCAA women | Winner | 74.8% → 77.3% (v4 on) | **76.7% (1,556)**, top30 92.9% | v4 live | 57.1% | Small | Already near ceiling |
| Volleyball | NCAA women | Sets: exact / total sets / O-U 3.5 | 39.9% / 46.8% / 78.3% | 37.4% / 42.1% / 77.4% (1,217) | no change (ties) | League MAE 0.72 | No | Ties production |
| Volleyball | NCAA men | Winner | 76.3% (top30 95.7%) | none yet | v4 offered | 58.3% | Small | No live data yet |
| Volleyball | NCAA men | Sets | 36.9% / 38.5% / 75.4% | none | no change (ranges cross 0) | League MAE 0.71 | No | Only 130 test games |
| Rugby | Internationals | Winner / score | not testable (771 matches; score pipeline has no rugby set-up) | 1/2 winner, 0 scores graded | – | – | No | Too little data; retired from site |

## What was promoted, and what was not

- **No served model was switched.** Production picks its score model by *exact-score* accuracy on
  validation. The team-strength model passed our rule in La Liga, Serie A and the Champions League,
  but in La Liga and Serie A it would lose exact hits for a tiny total-goals gain, and the log-loss
  ranges cross zero. **Champions League is the one clear case** (total MAE 1.56 vs 1.71, range
  -0.22 to -0.07; log loss range also below zero). It needs an owner decision because switching
  changes how UCL score picks are chosen. Recommended: yes.
- **Added to the site (additive):** on the score Performance page, a new line under the existing
  "Separate measure" text: *total within ±band* and *over/under at the fixed line*, counted over
  graded original pregame picks only. Exact-score accuracy is unchanged. Lines were fixed in advance
  (NHL 5.5, football 2.5, NBA 227.5, WNBA 165.5, sets 2.5 / 3.5).

## Counting errors found (graded-only rule)

- **Women's volleyball winner live:** the earlier study said 72.8% (1,194 / 1,641). That included
  85 excluded picks. Correct figure: **76.7% (1,194 / 1,556)**, right in line with the held-out 77%.
- Tennis (fixed earlier in PR #6) re-confirmed: ATP 65.2% (144/221), WTA 67.2% (272/405).
- Rugby: 1/4 was really 1/2 graded (2 excluded).
- Football, basketball, NHL: no excluded picks were being counted. NHL already filtered
  `excluded_from_performance`; graded record now 231/389 (59.4%).
- Score ledger: WTA (13) and volleyball (57) excluded score picks were already left out by the site;
  the numbers above also leave them out.

## Short notes per sport

- **NHL.** Winner is near the public-data ceiling (markets ~58-60%). Goals: production, team-strength
  and league-average all score total-goal MAE ≈1.85 on 2025-26. Nothing more to gain without starting
  goalies and lineups.
- **Basketball.** Winner is strong held-out (70%); live 63% is lower but within range. Points: typical
  total error 15 points is natural game noise; the bell-curve team model is slightly better on
  probabilities (log loss range just below 0) but not on MAE, so no change.
- **Football.** Total within ±1 goal (61-66%) is the honest "50-70%" measure. Exact score 10-16% is
  normal. Live calibration in small leagues looks off (error 0.11-0.19) but samples are 37-72 picks.
- **Tennis.** Winner live matches held-out once counted correctly. Set-score models: the per-set
  model hits more exact scores but gives worse probabilities, so it failed the rule.
- **Volleyball.** Best sport: 77% winner both held-out and live, 78% over/under 3.5 sets.
- **Rugby.** Too little data to test; no score model exists for it.

## What would actually move the numbers

1. Pregame lineups / starting goalies (NHL, NBA).
2. Betting-market prices as an input (all sports).
3. More history for cups, internationals, WNBA and rugby.
More model tuning alone will not change these results much.
