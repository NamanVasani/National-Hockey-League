# Football accuracy target study — October 25, 2026

**The target was not met: 2 of 18 validation-selected research configurations exceeded 65% on their later historical test. None had a descriptive 95% accuracy interval entirely above 65%. No live model was replaced.**

The isolated collector expanded 9,971 stored football records to 50,049, adding 40,078 records from public ESPN scoreboards. Requested history starts in 2010; earlier existing records were preserved. Some competitions or periods are unavailable, and recorded history is not certified exhaustive. Raw provider responses were cached and compressed losslessly from 507.4 MB to 38.6 MB.

## What was tested

- All eligible completed fixtures retain the 90-minute home-win/draw/away-win target. Draws remain included; no confidence threshold or fixture selection raises the reported accuracy.
- Each competition selects its own configuration on three expanding forward-validation periods. Winner accuracy is the primary research selection measure; log loss breaks ties. Only the selected configuration and the incumbent configuration are evaluated on the later test. The later outcomes do not select a configuration.
- Twenty configurations per competition: prior/Elo benchmarks; three logistic settings on existing features and three on richer scoring inputs; two histogram boosting settings; random forest; extra trees; the incumbent configuration; two goal-count models; three declared goal-model blends; and two classifiers trained on compatible pooled history.
- Added inputs use only previous UTC-day results: five- and twenty-match absolute scoring/conceding rates, venue scoring/conceding rates, and observed sample counts. Existing Elo, form, rest and experience inputs are reused.
- The goal-count trials fit regularized team attack/defence and home advantage with a two-year half-life. Independent Poisson goal rates yield win/draw/loss probabilities through the Skellam distribution. Extra-time totals are excluded from regulation goal labels. This is an independent-goals trial, not a complete Dixon–Coles implementation.
- Pooled classifiers share compatible club or national-team match history, while each competition retains its own validation and test dates. Every training period ends before its evaluation period.
- Comparisons below use a refitted incumbent on the same expanded cohort. They cover different test periods from the smaller production reports, so increases relative to the earlier chat percentages would not be a fair comparison. Previously inspected history remains revisited evidence, not a fresh blind test.

## Competition results

Each line shows the validation-selected research model, its later test winner accuracy, test sample, and the incumbent refitted on those same games.

- **Premier League** (`eng.1`): **53.02%** on 1,309 test matches; refitted incumbent 53.02%. Selected `incumbent`. Test period 2023-04-08–2026-10-24. Descriptive 95% interval 50.3%–55.7%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **FIFA World Cup** (`fifa.world`): **55.41%** on 74 test matches; refitted incumbent 62.16%. Selected `incumbent_goal_blend`. Test period 2026-06-20–2026-07-19. Descriptive 95% interval 44.1%–66.2%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **FIFA Club World Cup** (`fifa.cwc`): **61.36%** on 44 test matches; refitted incumbent 56.82%. Selected `pooled_histogram_7`. Test period 2025-06-20–2025-07-13. Descriptive 95% interval 46.6%–74.3%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Champions League** (`uefa.champions`): **62.78%** on 626 test matches; refitted incumbent 61.50%. Selected `scoring_random_forest`. Test period 2022-10-12–2026-10-21. Descriptive 95% interval 58.9%–66.5%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **La Liga** (`esp.1`): **53.47%** on 1,283 test matches; refitted incumbent 52.84%. Selected `scoring_logistic_C0.01`. Test period 2023-05-13–2026-10-24. Descriptive 95% interval 50.7%–56.2%. Below the 65% target.Does not pass the existing joint validation accuracy/loss comparison.

- **Bundesliga** (`ger.1`): **52.64%** on 1,024 test matches; refitted incumbent 52.73%. Selected `scoring_extra_trees`. Test period 2023-04-28–2026-10-24. Descriptive 95% interval 49.6%–55.7%. Below the 65% target.Does not pass the existing joint validation accuracy/loss comparison.

- **Serie A** (`ita.1`): **53.61%** on 1,276 test matches; refitted incumbent 52.74%. Selected `scoring_logistic_C0.1`. Test period 2023-05-03–2026-10-24. Descriptive 95% interval 50.9%–56.3%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Ligue 1** (`fra.1`): **51.08%** on 1,206 test matches; refitted incumbent 51.16%. Selected `pooled_logistic_C0.1`. Test period 2022-12-29–2026-10-24. Descriptive 95% interval 48.3%–53.9%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Europa League** (`uefa.europa`): **54.35%** on 1,207 test matches; refitted incumbent 54.27%. Selected `scoring_random_forest`. Test period 2019-10-24–2026-10-22. Descriptive 95% interval 51.5%–57.1%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Conference League** (`uefa.europa.conf`): **54.90%** on 153 test matches; refitted incumbent 54.90%. Selected `incumbent_goal_blend`. Test period 2025-11-06–2026-10-22. Descriptive 95% interval 47.0%–62.6%. Below the 65% target.Does not pass the existing joint validation accuracy/loss comparison.

- **UEFA EURO** (`uefa.euro`): **35.90%** on 39 test matches; refitted incumbent 35.90%. Selected `pooled_histogram_7`. Test period 2024-06-19–2024-07-14. Descriptive 95% interval 22.7%–51.6%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **European Qualifiers** (`uefa.euroq`): **65.87%** on 208 test matches; refitted incumbent 65.38%. Selected `incumbent_goal_blend`. Test period 2023-03-27–2024-03-26. Descriptive 95% interval 59.2%–72.0%. Above the 65% point target.Does not pass the existing joint validation accuracy/loss comparison.

- **World Cup · Europe Qualifiers** (`fifa.worldq.uefa`): **69.61%** on 204 test matches; refitted incumbent 67.65%. Selected `scoring_random_forest`. Test period 2025-03-21–2026-03-31. Descriptive 95% interval 63.0%–75.5%. Above the 65% point target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **World Cup · South America Qualifiers** (`fifa.worldq.conmebol`): **42.86%** on 70 test matches; refitted incumbent 50.00%. Selected `goal_poisson_0.01`. Test period 2023-11-16–2025-09-09. Descriptive 95% interval 31.9%–54.5%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **World Cup · Asia Qualifiers** (`fifa.worldq.afc`): **62.94%** on 170 test matches; refitted incumbent 61.76%. Selected `pooled_logistic_C0.1`. Test period 2024-03-21–2025-11-18. Descriptive 95% interval 55.5%–69.8%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Nations League** (`uefa.nations`): **50.00%** on 154 test matches; refitted incumbent 51.95%. Selected `pooled_logistic_C0.1`. Test period 2024-11-18–2026-10-06. Descriptive 95% interval 42.2%–57.8%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **Copa América** (`conmebol.america`): **58.82%** on 34 test matches; refitted incumbent 52.94%. Selected `pooled_logistic_C0.1`. Test period 2021-07-10–2024-07-15. Descriptive 95% interval 42.2%–73.6%. Below the 65% target. Passes the existing accuracy/loss comparison measures; deployment was not attempted.

- **International Friendlies** (`fifa.friendly`): **54.29%** on 921 test matches; refitted incumbent 52.88%. Selected `scoring_logistic_C0.01`. Test period 2023-10-18–2026-10-07. Descriptive 95% interval 51.1%–57.5%. Below the 65% target.Does not pass the existing joint validation accuracy/loss comparison.

## Verification and limits

57 research/backend tests passed, including no same-day/future scoring leakage, unseen teams, neutral venues, exclusion of future/extra-time goal labels, validation-only selection, finite JSON reporting and preservation of an isolated active manifest. Syntax and whitespace checks passed. Every research row confirms the active release was not changed. NHL models, the account database and the source sports prediction ledger were not written by this study.

Current live probabilities and saved picks remain unchanged by the study. Many historical gains are modest or do not transfer to the later period. Several international tests remain small; the reported Wilson intervals are descriptive and do not assume away dependence between matches.

Proving reliable future accuracy above 65% for every competition requires new prospective results. Further improvement may require verified pregame lineups, injuries, team/player strength or expected-goal inputs that are not currently available across all 18 competitions. Adding more algorithms alone has not achieved the requested target.

## Reproduce

Run `.venv/bin/python research_football.py` against the frozen isolated history for the first 18-configuration pass. Then run `.venv/bin/python data/operations/football_65_study_20261025/pool_refinement.py` for the two pooled-history candidates. The private machine-readable results are `data/evaluations/football_accuracy_study.json`; raw input provenance and the first-pass report remain under `data/operations/football_65_study_20261025/`. Research never activates models.

Implementation references: [scikit-learn PoissonRegressor](https://scikit-learn.org/1.6/modules/generated/sklearn.linear_model.PoissonRegressor.html), [SciPy Skellam distribution](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.skellam.html), and the [original Dixon–Coles paper](https://rss.onlinelibrary.wiley.com/doi/pdf/10.1111/1467-9876.00065) for context on football score modelling.
