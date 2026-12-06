# Non-NHL model review — October 26, 2026

## Latest search: individual choices for the 20 models at or below 65%

The follow-up searched all 20 target competitions independently, allowing different model families for each one. There were 27 comparisons per competition (540 total): 21 learned configurations, prior/Elo baselines, three equal-weight pairs of the top earlier-validation learned candidates, and the incumbent. Additional families include random forests, extra trees, nearest neighbours, random Fourier kernel features with logistic regression, neural networks, discriminant analysis and Gaussian naive Bayes. Existing dependencies and production features were reused. NHL was excluded.

Each search uses three expanding earlier-validation periods. Winner accuracy ranks candidates, with probability error breaking ties. Temperature calibration is fitted only on earlier out-of-fold predictions, accepted only when cross-fitted probability error improves, and preserves the winning class. The highest-accuracy candidate is recorded even when it fails the release quality checks. The later test does not select or promote candidates; only frozen finalists and benchmarks are evaluated there. Validation baseline comparisons allow the same calibration trial; the reported later prior/Elo benchmarks retain their raw probability definitions used by the live ledger.

Four model replacements passed both strict earlier-validation accuracy improvement and the existing probability-quality checks:

- **FIFA World Cup:** 45-neighbour classification; matched validation accuracy 50.69% → 53.47%. Later accuracy 62.16% → 60.81% on 74 matches.
- **South America World Cup qualifying:** a 32-unit neural network; matched validation accuracy 53.96% → 54.68%. Later accuracy 50.00% → 54.29% on 70 matches.
- **Asia World Cup qualifying:** a neural-network/discriminant-analysis blend; matched validation accuracy 66.06% → 66.97%. Later accuracy unchanged at 62.35% on 170 matches.
- **Copa América:** a naive-Bayes/random-forest blend; matched validation accuracy 47.83% → 52.17%. Later accuracy unchanged at 52.94% on 34 matches.

The other 16 incumbents were retained. Some alternatives had higher validation winner accuracy but failed the probability-quality guard; other searches found the incumbent strongest. For example, ATP's highest validation candidate reached 64.06%, followed by 63.18% on 1,540 later matches; WTA's reached 63.35%, followed by 63.61% on 2,377 later matches. Men's table tennis and the Rugby Championship retained their incumbents as the highest validation choices.

**None of the 20 validation winners exceeded 65% on its later historical test.** The active total remains 10 of 30 above 65%. These experiments do not establish fresh prospective improvement, acquisition value or readiness for commercial betting. Their value is a reproducible selection record with explicit failure cases and intact outcome history, rather than an unsupported accuracy claim.

`research_sports.py` repeats the isolated search, and `test_research_sports.py` checks chronological folds, test-label independence, calibration independence, player symmetry, and compatible immutable release export. `data/operations/accuracy_search_20261026/results.json` records every competition's highest validation candidate, later result, eligible selection and incumbent comparison. The same directory holds the earlier uncalibrated comparison, promotion script, promotion decisions, and backups of the four prior releases and prediction ledger. All 747 original frozen predictions and capture timestamps were verified unchanged. No history was replaced in this follow-up. All 30 active release/module checks passed after applying the four replacements; 63 backend tests and the 54 sport/page checks pass, including research rows with no test evaluation. No new dependency or server restart was included; commercial data rights and sale valuation were not assessed.

## October 26 accuracy repairs

The target of more than 65% accuracy for every competition remains unmet. NHL was excluded. The non-NHL selector now prioritizes winner accuracy among candidates whose earlier validation probability error is no worse than either baseline or the refitted incumbent. Previously it minimized probability error alone. A candidate that loses winner accuracy now falls back to a refitted incumbent, allowing history updates instead of leaving the active model stale. Both the current and previous validation versions retain the accuracy promotion guard. Model & data describes the selection rule used by the individual release.

All 30 competitions were retrained in an isolated copy of existing history. This alone produced no strict matched-validation accuracy gains. A second isolated football trial reused the previous study's cached history and merged current corrections, adding 40,078 stored records without new provider requests. Seven candidates improved matched earlier-validation accuracy without increasing probability error: Champions League, La Liga, UEFA EURO, World Cup Europe qualifiers, Europa League, World Cup Asia qualifiers and International Friendlies. Only those seven candidates were activated locally. Other configurations and all NHL artifacts were retained. The expanded histories preserve every previous local record and provider coverage field.

The seven changes range from +0.39 to +15.28 percentage points on their earlier validation cohorts. Their later historical tests improved for three competitions, tied for two and declined for two; later outcomes did not select or promote the candidates. For example, Champions League validation accuracy increased from 57.43% to 58.63%, with later accuracy 61.50% to 62.46% on 626 matches. World Cup Europe qualifiers increased from 68.78% to 69.27% on validation, but declined from 67.65% to 66.18% on 204 later matches. These are matched-cohort comparisons, not comparisons against the older reports' different test periods, and repeated history is not fresh prospective evidence.

Current active checks put 10 of 30 competitions above 65% on their respective later historical tests; this does not establish future accuracy. Tennis, several football competitions and men's table tennis still require better signal and fresh evaluation. No scores, confidence thresholds, or reported fixture coverage were changed to manufacture the target.

All original 747 frozen predictions and capture timestamps were verified unchanged. Prior football histories, coverage, release pointers, model artifacts and a SQLite backup are saved under `data/operations/non_nhl_accuracy_20261026/before-promotion-*`. Reproducible trial scripts, matched results and the promotion log are in `data/operations/non_nhl_accuracy_20261026/`. All 30 active release checks passed after promotion, covering checksums, immutable inputs, inference, player symmetry, and status/archive/history/performance actions. Backend regression checks and the 54 sport/page combinations pass, including both selection-rule descriptions; motion and film-control checks pass. No server restart, fresh provider completeness audit, new film work or new dependency was included.

## Previous review

Offline model check: 2026-10-25T16:37:13.712271+00:00. Scope: all 30 active models across six sports; NHL excluded.

## Accuracy follow-up

The 30-model isolated trial added two blends with prior/Elo baselines. Seven configurations improved earlier validation probability error. Four reduced winner accuracy on those same validation games, so their incumbents were restored. Champions League, NBA and WNBA retain blends improving both measures. The promotion guard now refuses a validation winner-accuracy decrease. Validation changes were 52.43% → 52.97% for Champions League, 65.48% → 65.55% for NBA, and 62.94% → 64.31% for WNBA. These are earlier validation results, not future or later-test accuracy promises. Later historical changes are mixed.

The blend implementation preserves outcome names and aligns missing classes so Elo draw frequencies survive ensemble fitting. All 52 backend tests, 54 sport/page checks and 30 real-model checks passed. All 685 original frozen predictions and capture timestamps are preserved; previous releases and the ledger were backed up. See `data/operations/non_nhl_followup_20261025/accuracy-protection.json` and `baseline-blend-trial.json` for the private evidence.

A fresh free basketball render was reviewed and rejected: floating ball, no completed dunk, synthetic scene and visible lettering. HeyGen still reports exhausted monthly free videos, and the other free LTX attempt was quota-refused (170s requested, 61s remaining). No new film was installed and no payment occurred. Safari dashboard rendering and pause/play labels were checked; continuous native playback was not established. Fresh tennis scoreboards still omitted surface data; the sampled volleyball response contained no missing eligible final, which does not prove exhaustive coverage.

## Fixed in the shared non-NHL pipeline

1. **Rescheduled picks inflated coverage.** A frozen pick from a different game day now stays unscored across boards, archives, participant history and coverage. Sixteen date mismatches were present in the inspected tennis ledger; original predictions and capture dates are preserved.
2. **Changed participants could score the wrong matchup.** Saved participant IDs are now checked consistently against the fixture before a pick can count toward coverage or performance. Legacy records without participant IDs retain their existing compatibility behavior.
3. **Stale finals could settle results.** Cached/stale boards no longer finalize either pregame picks or collected live observations.
4. **Corrected final outcomes were ignored.** A fresh corrected final can update a settled outcome without changing its frozen prediction. Explicitly excluded picks remain excluded.
5. **Tennis retirements could use the set leader as the winner.** A retirement without an explicit provider winner stays unverified; a verified winner is accepted even when trailing in sets.
6. **Cancellation corrections could leave played history active.** A verified cancellation now replaces the old played record in the next history refresh while preserving the excluded match in the archive.
7. **Capped yearly responses could leave holes.** Daily reconciliation now starts at the beginning of the requested period, rather than the latest match returned by the capped sample. Large backfills make more provider requests. Historical periods were not downloaded again during this offline review.

The pipeline fixes apply when the updated process handles requests or refreshes history. Frozen probabilities and old release files remain unchanged; the follow-up above changes active release pointers only after validation.

## Model findings and work still needed

- **Football:** historical test accuracy ranges from 34.3% to 65.4% across 18 competitions. Several competitions rarely or never rank a draw first. This is a diagnostic, not proof that draw probabilities should be artificially increased. Seven football models have test probability error worse than at least one baseline. Research must continue using earlier forward validation; these inspected test results must not select a replacement.
- **Basketball:** active NBA/WNBA historical test accuracies are 70.9%/73.2%. Their earlier validation winner accuracies and probability losses improved in the retained blends. Genuine prospective samples are still small (24 scored NBA and 1 scored WNBA picks in this check), so reliable future improvement remains unproven. Preseason exclusions remain in place; injuries and confirmed lineups are absent.
- **Tennis:** ATP/WTA historical tests are 64.1%/63.7%. Stored tennis records lack verified surface metadata, so surface-specific strength is inactive. The retirement and rescheduling fixes above protect labels and reporting; full surface coverage needs a verified source.
- **Volleyball:** women’s/men’s college historical tests are 72.7%/76.3%. Provider history is not verified as exhaustive; 8,393 stored matches lack season-phase metadata. The men’s target-history cutoff is May 11, 2026; a cutoff alone does not establish missing off-season matches. In-game prediction models remain unavailable.
- **Table tennis:** men’s/women’s historical tests are 61.4%/65.5%. Models use official WTT archive history. Live/upcoming fixtures and automatic pregame capture remain unavailable until a reliable fixture response is verified. The active snapshots run through October 11, 2026; completeness through today was not checked online.
- **Rugby:** historical accuracy ranges from 64.3% to 72.4%, but three competition tests contain only 28–45 matches. World Cup and Rugby Championship test probability error is worse than Elo. Rare draws are weakly represented. Reliable improvement needs more fresh results and validation evidence.
- **Across sports:** 14 competition tests contain fewer than 100 matches; nine models lose to at least one test baseline on probability error. Most existing prospective picks lack frozen baseline probabilities, so matched baseline evidence is still limited. No non-NHL in-game probability model is active. None of these historical percentages guarantees future performance.

## Every active competition

Accuracy below is retrospective winner accuracy on each model’s later chronological test, not prospective accuracy. Log loss is probability error; lower is better.

- **football / Premier League** (`eng.1`): 44.9% of 205 test matches; log loss 1.038 (prior 1.093, Elo 1.058). Target training through 2026-10-24. No draw was the highest-probability test prediction despite observed draws.

- **football / FIFA World Cup** (`fifa.world`): 63.5% of 74 test matches; log loss 0.916 (prior 1.082, Elo 1.018). Target training through 2026-07-19. Fewer than 100 historical test matches.

- **football / FIFA Club World Cup** (`fifa.cwc`): 56.8% of 44 test matches; log loss 0.985 (prior 1.104, Elo 0.985). Target training through 2025-07-13. Fewer than 100 historical test matches. No draw was the highest-probability test prediction despite observed draws.

- **football / Champions League** (`uefa.champions`): 66.3% of 95 test matches; log loss 0.879 (prior 0.962, Elo 0.900). Target training through 2026-10-21. Fewer than 100 historical test matches. No draw was the highest-probability test prediction despite observed draws.

- **football / La Liga** (`esp.1`): 48.8% of 213 test matches; log loss 1.001 (prior 1.049, Elo 1.024). Target training through 2026-10-24. No draw was the highest-probability test prediction despite observed draws.

- **football / Bundesliga** (`ger.1`): 49.1% of 169 test matches; log loss 1.021 (prior 1.071, Elo 1.015). Target training through 2026-10-24. Historical test probability error exceeds elo. No draw was the highest-probability test prediction despite observed draws.

- **football / Serie A** (`ita.1`): 53.6% of 207 test matches; log loss 0.981 (prior 1.073, Elo 1.007). Target training through 2026-10-24. No additional failure found in this offline model check.

- **football / Ligue 1** (`fra.1`): 48.8% of 168 test matches; log loss 1.056 (prior 1.087, Elo 1.048). Target training through 2026-10-24. Historical test probability error exceeds elo. No draw was the highest-probability test prediction despite observed draws.

- **football / Europa League** (`uefa.europa`): 49.5% of 99 test matches; log loss 1.028 (prior 1.065, Elo 1.027). Target training through 2026-10-22. Fewer than 100 historical test matches. Historical test probability error exceeds elo. No draw was the highest-probability test prediction despite observed draws.

- **football / Conference League** (`uefa.europa.conf`): 53.1% of 81 test matches; log loss 0.969 (prior 1.043, Elo 1.034). Target training through 2026-10-22. Fewer than 100 historical test matches. No draw was the highest-probability test prediction despite observed draws.

- **football / UEFA EURO** (`uefa.euro`): 41.0% of 39 test matches; log loss 1.139 (prior 1.142, Elo 1.134). Target training through 2024-07-14. Fewer than 100 historical test matches. Historical test probability error exceeds elo.

- **football / European Qualifiers** (`uefa.euroq`): 65.4% of 208 test matches; log loss 0.822 (prior 1.045, Elo 0.996). Target training through 2024-03-26. No draw was the highest-probability test prediction despite observed draws.

- **football / World Cup · Europe Qualifiers** (`fifa.worldq.uefa`): 56.5% of 46 test matches; log loss 0.896 (prior 1.087, Elo 1.014). Target training through 2026-03-31. Fewer than 100 historical test matches.

- **football / World Cup · South America Qualifiers** (`fifa.worldq.conmebol`): 47.1% of 70 test matches; log loss 1.011 (prior 1.007, Elo 1.066). Target training through 2025-09-09. Fewer than 100 historical test matches. Historical test probability error exceeds baseline. No draw was the highest-probability test prediction despite observed draws.

- **football / World Cup · Asia Qualifiers** (`fifa.worldq.afc`): 34.3% of 35 test matches; log loss 1.083 (prior 1.081, Elo 1.065). Target training through 2025-11-18. Fewer than 100 historical test matches. Historical test probability error exceeds baseline. Historical test probability error exceeds elo.

- **football / Nations League** (`uefa.nations`): 54.8% of 62 test matches; log loss 0.976 (prior 1.090, Elo 1.029). Target training through 2026-10-06. Fewer than 100 historical test matches.

- **football / Copa América** (`conmebol.america`): 47.1% of 34 test matches; log loss 1.194 (prior 1.058, Elo 1.018). Target training through 2024-07-15. Fewer than 100 historical test matches. Historical test probability error exceeds baseline. Historical test probability error exceeds elo.

- **football / International Friendlies** (`fifa.friendly`): 58.1% of 191 test matches; log loss 0.934 (prior 1.020, Elo 1.017). Target training through 2026-10-07. No draw was the highest-probability test prediction despite observed draws.

- **basketball / NBA** (`nba`): 70.9% of 704 test matches; log loss 0.578 (prior 0.688, Elo 0.589). Target training through 2026-10-24. No additional failure found in this offline model check.

- **basketball / WNBA** (`wnba`): 73.2% of 190 test matches; log loss 0.559 (prior 0.682, Elo 0.575). Target training through 2026-10-24. No additional failure found in this offline model check.

- **tennis / ATP · Men’s Singles** (`atp`): 63.9% of 1530 test matches; log loss 0.641 (prior 0.693, Elo 0.671). Target training through 2026-10-24. Verified court-surface metadata is missing.

- **tennis / WTA · Women’s Singles** (`wta`): 63.5% of 2356 test matches; log loss 0.630 (prior 0.693, Elo 0.674). Target training through 2026-10-24. Verified court-surface metadata is missing.

- **volleyball / NCAA · Women** (`womens-college-volleyball`): 72.8% of 1841 test matches; log loss 0.537 (prior 0.686, Elo 0.604). Target training through 2026-10-24. No additional failure found in this offline model check.

- **volleyball / NCAA · Men** (`mens-college-volleyball`): 76.3% of 384 test matches; log loss 0.465 (prior 0.683, Elo 0.580). Target training through 2026-05-11. No additional failure found in this offline model check.

- **table-tennis / Men’s Singles** (`MS`): 61.4% of 754 test matches; log loss 0.630 (prior 0.693, Elo 0.669). Target training through 2026-10-11. Live/upcoming fixtures and automatic pregame capture are unavailable.

- **table-tennis / Women’s Singles** (`WS`): 65.5% of 615 test matches; log loss 0.636 (prior 0.693, Elo 0.658). Target training through 2026-10-11. Live/upcoming fixtures and automatic pregame capture are unavailable.

- **rugby / Six Nations** (`180659`): 71.1% of 45 test matches; log loss 0.585 (prior 0.740, Elo 0.650). Target training through 2026-03-14. Fewer than 100 historical test matches. No draw was the highest-probability test prediction despite observed draws.

- **rugby / Rugby World Cup** (`164205`): 72.4% of 29 test matches; log loss 0.898 (prior 1.157, Elo 0.747). Target training through 2023-10-28. Fewer than 100 historical test matches. Historical test probability error exceeds elo. No draw was the highest-probability test prediction despite observed draws.

- **rugby / The Rugby Championship** (`244293`): 64.3% of 28 test matches; log loss 0.751 (prior 0.746, Elo 0.676). Target training through 2025-10-04. Fewer than 100 historical test matches. Historical test probability error exceeds baseline. Historical test probability error exceeds elo.

- **rugby / International Tests** (`289234`): 70.3% of 148 test matches; log loss 0.653 (prior 0.782, Elo 0.711). Target training through 2026-10-24. No draw was the highest-probability test prediction despite observed draws.

## Animation status

- **Football:** the reviewed six-second video and poster are installed. The local trajectory correction remains in place. Its 3840 × 2160 export is upscaled from 1344 × 768, not native 4K.
- **Basketball:** no approved video/poster pair is installed. Two free candidates failed visual review due to synthetic appearance and branding. The existing illustrated motion scene remains active.
- **Tennis, volleyball and rugby:** no approved video/poster pairs are installed; recorded free generation attempts failed. Existing illustrated motion scenes remain active.
- **Table tennis:** the existing illustrated motion scene remains active; it was outside the four pending film requests.
- The previous HeyGen attempt exhausted the free allowance. No new generation, purchase or billing change was made during this review. Free availability was checked again on October 25; the new attempts and their outcomes are described above.

## Verification

Run `.venv/bin/python check_sports.py` to repeat all 30 checksum, immutable snapshot, training cohort, finite-probability, player-symmetry and served-feature checks, plus status/archive/history/performance actions using a read-only ledger. The machine-readable report is `data/evaluations/non_nhl_check.json`.

Backend regression checks cover the seven pipeline fixes. Browser-script checks cover all 54 sport/page combinations, illustrated motion and video controls. Native browser playback, current provider completeness, full historical backfills and new model training were not performed in this review.
