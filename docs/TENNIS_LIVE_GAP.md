# Why tennis looked worse live than in testing (and what was really going on)

*Investigation of 7 December 2026, on a read-only copy of the pick ledger (`data/sports/predictions.sqlite3`)
and the tennis history files. Picks covered: 19 Oct – 5 Dec 2026.*

## The short answer

The tennis model was **not** doing worse live. The "about 53% live" number in the model study was a
counting mistake, and the mistake hid a real bug.

| | Backtest (held-out) | "Live" in the study | Live, counted correctly |
|---|---|---|---|
| ATP | 64.6% | 53.3% (144 / 270) | **64.8% (142 / 219)** |
| WTA | 64.7% | 53.4% (272 / 509) | **67.2% (272 / 405)** |

- **The counting mistake:** 270 and 509 were *all* stored picks, including 49 (ATP) and 104 (WTA) picks
  that the app itself had already marked "excluded" (not scored). The right denominator only counts
  picks that were graded as a hit or a miss.
- **The real bug behind most exclusions:** the app made forecasts for matches whose players were not
  decided yet. ESPN shows those draw slots as a player called **"TBD"** with a negative id (`-3`, `-4`).
  117 tennis picks (47 ATP, 70 WTA) were "TBD vs player" or even "TBD vs TBD". When the real players
  were filled in, the pick no longer matched the match, so it was excluded. Worse, because the app
  never overwrites a stored pick, the **real** match then got **no forecast at all**. One ATP TBD pick
  (Cobolli vs TBD) was even graded as a win; it is now excluded.

## Every check, with numbers

1. **Grading correct?** Yes. All 221 ATP and 404 WTA graded picks were compared with the history file:
   0 disagreements on the winner. Walkovers are excluded (no match was played). Retirements (4 ATP,
   9 WTA) are graded on the official winner. No doubles or women's matches appear in the ATP feed
   (`normalize()` only keeps the `mens-singles` / `womens-singles` grouping).
2. **Pick made before the match? Sides recorded right?** Yes. 0 picks were captured after the start
   time. 0 graded picks had home/away flipped compared with the final match record.
3. **New players with little history (cold start)?** Not a problem. Picks where one player had fewer
   than 20 past matches were actually *more* accurate (WTA: 149 picks, about 80% right; ATP: 18 picks,
   about 83%). Players with 20+ matches: ATP 63.7% (160), WTA 58.1% (241).
4. **Different kinds of tournaments live?** Live picks came from regular tour events (Paris, Vienna,
   Basel, WTA 250/500s in Asia and South America). The weakest events were Paris Masters (54.8% of 62)
   and Tokyo/Guangzhou (about 56–58% of 34–36). These are small samples and within normal ups and
   downs; no tier is clearly broken. A few WTA events (Cali, Curitiba, Luanda…) were new to the
   history file, and the model still scored 60–75% there.
5. **Is the backtest too optimistic (leakage)?** No sign of it. Features use only results from
   *earlier days* (there is a test for this), Elo uses no future rankings, and live accuracy matches the
   backtest almost exactly.
6. **Are the probabilities honest (calibration)?**
   - ATP: said ~55% → right 60%; said ~65% → right 60%; said ~74% → right 74%; said ~84% → right 88%.
     Good. Live log loss 0.638.
   - WTA: said ~65% → right 74%; said ~75% → right 80%. The model is a bit **too modest** on WTA
     (it is right more often than it claims). Live log loss 0.589. This is the safe direction, so no
     change was made; it should be re-checked when there are more picks.
   - "Confident" picks (60%+): ATP 68.0% (87/128), WTA 78.9% (180/228).

## What was fixed (branch `fix/tennis-live-gap`)

- `sports.py`: a match with a **TBD placeholder** player (negative id, or name TBD/TBA) is now marked
  "not eligible" with the reason *"Players not decided yet (TBD placeholder)"*. No forecast is made,
  and it is never counted as a hit or a miss.
- If an old TBD pick is still stored and the real players are now known **before the match starts**,
  that useless pick is replaced by a real forecast. Picks are never changed after the start.
- Old TBD picks stay in the ledger and show up in the score summary as `excluded_placeholder`, so
  nothing is hidden.
- `docs/MODEL_STUDY_2026-12.md`: tennis live numbers corrected, with a note explaining the old ones.
- A test (`test_tbd_draw_slots_are_never_forecast_or_scored` in `test_sports.py`) covers all of this.

No model change was made, so nothing needed promotion: the model already performs as tested.

## What to expect from now on

- Live accuracy should stay around **64–67%** (95% range today: ATP 58–71%, WTA 62–72%).
- About **10–20% more** tennis matches should get a forecast, because matches that used to be
  blocked by a TBD pick will now get a real one.
