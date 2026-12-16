# Letting the Mac sleep: catch-up on wake

## What changed
- `app.py` no longer starts `caffeinate` by default. Set `ICEEDGE_KEEP_AWAKE=1` in `.env` to get the old always-awake behaviour back.
- `deploy/local_service.py` no longer installs the `com.iceedge.nhl.awake` (caffeinate) agent unless `ICEEDGE_KEEP_AWAKE=1`; a re-install removes an old one.
- New `catchup.py` thread (`nhl-catchup`) inside the server.

## How catch-up works
Every minute the server writes the current time to `data/operations/catchup_state.json`.
If the next check (after wake, or at app start) sees that more than 10 minutes passed, one catch-up runs:
1. Save pregame picks for games that have not started yet.
2. Games that started during the gap with no saved pregame pick are written to `data/operations/missed_pregame.jsonl` as **missed**. They are never back-filled, so the track record stays honest (the existing code also refuses to save a pick after puck drop).
3. Download missed results and run the normal learning/retrain step (already-learned games are skipped).

One run at a time; overlapping triggers are skipped, already-marked games are not re-marked. A failed step is logged and the later steps still run (the normal workers keep retrying).

## Where to see it
- `data/operations/catchup_history.jsonl` (one line per run: gap, steps, missed games).
- `data/operations/local-service.log` lines starting `Catch-up started` / `Catch-up finished`.
- Status API: `learning.catchup` (last 5 runs), next to `learning.history`.

## launchd
No new plist is needed: the server (`com.iceedge.nhl`, `KeepAlive`) keeps running across sleep and the catch-up thread fires within a minute of wake. The existing `backup` and `offsite` jobs already use `StartCalendarInterval`, which launchd runs on wake if their time passed while asleep.
Only change: the `com.iceedge.nhl.awake` caffeinate agent should be removed:

```
launchctl bootout gui/$(id -u)/com.iceedge.nhl.awake 2>/dev/null
rm -f ~/Library/LaunchAgents/com.iceedge.nhl.awake.plist
```

## Limit
Picks can only be saved while the Mac is awake. The capture step saves picks for today AND tomorrow, so one awake moment the day before is usually enough. Games whose pick was never saved before puck drop are honestly marked missed. For extra safety, schedule a wake shortly before puck drop, e.g. `sudo pmset repeat wakeorpoweron MTWRFSU 18:00:00` (optional, owner's choice).
