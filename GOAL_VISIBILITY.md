# Goal prediction visibility — November 4, 2026

The strict exact-score policy intentionally withholds new forecasts: no candidate has passed its qualification checks, and fresh verified player inputs are required. Switching the board to this policy also removed the earlier whole-goal estimates from the game cards, even though they remained in `score_horizons` and Goal Performance. A generic model-history message then obscured the actual gate status at the top of the page.

The board now includes the original `goal_count_first` record on each matching fixture as `archived_goal_prediction`. The UI labels it **Archived goal prediction · saved earlier**, shows the original capture time, and links to the selected day's results. This applies to upcoming, live, and completed fixtures. Late captures, excluded records, and invalid integer scores are not displayed. New strict forecasts and archived estimates remain separate; model activation, probabilities, performance protocols, and frozen predictions are unchanged.

NHL status is displayed above the fixtures and refreshed from the board response, rather than overwritten by the older model's generic history description. The goal script asset version is now 18.

The isolated browser verification against the restarted server at `http://127.0.0.1:8000/goal-prediction?day=2026-11-03` found 11 fixtures and 11 visible archived predictions. There were no JavaScript errors; desktop/mobile layouts and the results link passed. Forecast payloads, original capture/start times, and protocol hashes were identical before and after. The temporary QA account and session were removed.

Evidence and regression results are under `data/operations/goal-visibility-20261104/`. This repair restores visibility; it does not validate a new model or improve forecast accuracy.
