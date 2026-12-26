"""One GitHub Actions run of the NHL pipeline: the same work the Mac's background workers do, done once.

    python deploy/actions_job.py cycle   # every ~30 min: catch-up, 5-hour picks, lineups, finals, learning
    python deploy/actions_job.py daily   # once a day: cycle + goal-model training + full page refresh

Steps (each step's failure is logged and the next step still runs, like the Mac workers):
  1. pull the pipeline files from the private HF dataset (deploy/actions_state.py), unless --no-state
  2. build the full app (app.LocalServer) without its background threads
  3. run each worker cycle exactly once (OnePass stops the loop after its first pass)
  4. publish every page / JSON answer to Postgres for the Render web server (deploy/publish.py)
  5. push the pipeline files back, then record the run in web_snapshot_runs

Idempotent: picks are frozen by the app's own rules (5 hours before puck drop, never back-filled), results and
snapshots are upserts, and a late or missed run is caught up by catchup.py on the next run.
Secrets come only from environment variables (GitHub Actions secrets); nothing here prints them.
"""
import argparse
from datetime import datetime, timezone
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / 'deploy'))

LOG = logging.getLogger('actions_job')
LEARNING_WAIT_SECONDS = 45 * 60


class OnePass:
    """Stand-in for a threading.Event: the worker loop runs one full pass, then its wait() ends the loop."""

    def __init__(self):
        self.done = False

    def is_set(self):
        return self.done

    def wait(self, _timeout=None):
        self.done = True
        return True


DAILY_EVERY_HOURS = 20


def effective_mode(mode, event, now=None):
    """The outside timer starts a run every 30 minutes and always asks for 'daily' (~40 min), so quick updates waited
    behind back-to-back daily runs (26 Dec 2026). A requested daily becomes a quick cycle while the last full one is
    under 20 hours old. GitHub's own 10:15 UTC daily always runs, and any doubt keeps the requested mode."""
    if mode != 'daily' or event != 'workflow_dispatch':
        return mode
    import web_snapshots
    try:
        finished = web_snapshots.last_full_run()
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(finished) if finished else None
    except Exception:
        LOG.exception('last daily run unknown; running the daily job')
        return mode
    if age is None or age.total_seconds() >= DAILY_EVERY_HOURS * 3600:
        return mode
    LOG.info('daily job already done %.1f h ago; running a quick cycle instead', age.total_seconds() / 3600)
    return 'cycle'


def step(name, action, timings):
    started = time.monotonic()
    try:
        action()
        result = 'ok'
    except Exception as error:  # one failed step must not stop the later ones (same rule as catchup.py)
        LOG.exception('%s failed; the next run retries', name)
        result = f'failed: {str(error)[:160]}'
    timings[name] = {'result': result, 'seconds': round(time.monotonic() - started, 1)}
    LOG.info('%s: %s (%.1fs)', name, result, timings[name]['seconds'])
    return result == 'ok'


def build_service():
    from app import LocalServer, AppHandler, configured_predictor, configure_environment
    configure_environment()
    service = LocalServer(('127.0.0.1', 8000), AppHandler, configured_predictor(), bind_and_activate=False)
    service.server_port = 8000
    return service


def inputs_cycle(service):
    """The 'inputs' worker body from app.LocalServer.start_worker."""
    service.input_status = service.predictor.collect_pregame_inputs()
    from nhl_starter_model import refresh_current
    service.input_status['starter_statistics'] = refresh_current(service.goals.root / 'starters')
    service._inputs_checked = time.monotonic()


def winner_feed_cycle(service):
    """Winner-only data feed (docs/DATA_FEED_FIX_2026_12.md): official start times, venue time zones, shootout
    winners and the official starting goalie saved BEFORE puck drop. Collected only; the live model ignores it."""
    from datetime import timedelta
    import nhl_winner_feed
    from NHL import load_and_clean
    from app import current_game_day
    from update_data import current_season
    predictor = service.predictor
    game, _, _, team_info = load_and_clean(predictor.data_dir)
    today = current_game_day()
    fixtures = [g for day in (today, today + timedelta(days=1)) for g in predictor.fixtures(day)
                if g.get('game_type') == 'Regular season']
    result = nhl_winner_feed.pipeline_step(PROJECT / 'data', game, team_info, current_season(), fixtures)
    goalies = result['goalies'] or {}
    LOG.info('winner feed: schedule %s; starting goalies saved %s, checked %s, not yet published %s, errors %s, '
             'games with a pregame starter so far %s (not used by the model yet)', result['feed'], goalies.get('saved'),
             goalies.get('checked'), goalies.get('not_published'), goalies.get('errors'),
             goalies.get('total_games_with_starter'))
    return result


def wait_for_learning(service, limit=LEARNING_WAIT_SECONDS):
    deadline = time.monotonic() + limit
    while (service._learning_running or service._live_learning_running) and time.monotonic() < deadline:
        time.sleep(5)
    if service._learning_running or service._live_learning_running:
        raise RuntimeError('model learning still running at the time limit; the next run retries')


def score_history_stale(service):
    """True when the NHL score history stops before yesterday (New York): a daily run was skipped or cancelled.

    GitHub cancels a queued run when a newer one is queued (concurrency group), so the 10:15 'daily' run - the only
    one that retrains the score history - was lost on several days. The fixed goal pick needs that history, so a
    cycle run now does the goal training itself whenever the history is behind."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    try:
        loaded = service.goals.load('nhl', 'nhl')
    except Exception:
        return True
    if loaded is None:
        return True
    yesterday = datetime.now(ZoneInfo('America/New_York')).date() - timedelta(days=1)
    return datetime.fromisoformat(loaded[1]['data_cutoff']).date() < yesterday


def repin_fixed_pair():
    from nhl_fixed_pair_repin import repin
    result = repin()
    LOG.info('fixed-pair pins: %s', result)
    if result in ('checksum_mismatch', 'unknown_pins'):
        raise RuntimeError(f'fixed-pair configuration needs review ({result}); goal picks are withheld')


def goal_model_switch():
    """Owner-approved goal model v2 (24 Dec 2026), applied to the pulled state; ICEEDGE_GOAL_MODEL=v1 rolls back.

    Runs before the fixed-pair re-pin/poll steps. Idempotent and never withholds goal picks: an unexpected config is
    left alone (picks continue with the current model) and the switched config is pinned to the current code."""
    import enable_goal_model_v2
    if os.environ.get('ICEEDGE_GOAL_MODEL', '').strip().lower() == 'v1':
        result = enable_goal_model_v2.rollback()
    else:
        result = enable_goal_model_v2.enable()
    LOG.info('goal model switch: %s', result)
    return result


def winner_model_switch():
    """Owner-approved NEW winner model (adaptive_v1), applied to the pulled state BEFORE the app loads its model;
    ICEEDGE_WINNER_MODEL=previous rolls back. Decided once (data/winner_switch.json); later runs skip it."""
    import adopt_adaptive_win_model
    if os.environ.get('ICEEDGE_WINNER_MODEL', '').strip().lower() == 'previous':
        result = adopt_adaptive_win_model.rollback(PROJECT)
    else:
        result = adopt_adaptive_win_model.switch(PROJECT, apply=True, log=LOG.info)
    LOG.info('winner model switch: %s', result)
    return result


GOAL_ALERT_HOURS = 6.0


def goal_pick_alert(service, hours=GOAL_ALERT_HOURS, now=None):
    """Loud alert (GitHub ::error:: annotation + failed step) for any game starting within `hours` with no frozen pick.

    The fixed goal pick is frozen in the window that ends 5 hours before puck drop, so at 6 hours every game that is
    still unpicked is at risk; past the deadline it is missed. Never changes a saved row."""
    import nhl_goal_display
    missing = nhl_goal_display.missing_picks(service.fixed_pair, hours, now)
    for row in missing:
        message = (f"Goal pick missing for game {row['game_id']} ({row['game_date']}, starts {row['start_time_utc']}): "
                   f"status {row['status']}; {row['reason'] or 'no reason saved'}")
        LOG.error(message)
        print(f'::error title=Goal pick missing::{message}', flush=True)
    if missing:
        raise RuntimeError(f'{len(missing)} game(s) within {hours:g} h of puck drop have no goal pick')
    LOG.info('goal pick alert: every game within %g h of puck drop has a frozen pick (or none is due)', hours)
    return missing


def run_pipeline(service, mode, timings):
    from app import PROJECT_DIR
    from catchup import CatchUp
    service.catchup = CatchUp(service, PROJECT_DIR / 'data' / 'operations')
    step('catch_up', lambda: service.catchup.loop(OnePass()), timings)
    step('pregame_capture', service.capture_cycle, timings)
    step('inputs', lambda: inputs_cycle(service), timings)
    step('winner_feed', lambda: winner_feed_cycle(service), timings)
    trained = False
    if score_history_stale(service):
        # Train BEFORE the fixed-pair step so today's goal picks use fresh history instead of failing as stale.
        step('goal_training_catch_up', lambda: service.goals.training_cycle(OnePass()), timings)
        trained = True
    if service.fixed_pair.enabled:
        step('goal_model_switch', goal_model_switch, timings)
        step('fixed_pair_repin', repin_fixed_pair, timings)
        step('fixed_pair', service.fixed_pair.poll, timings)
    step('goals', lambda: service.goals.cycle(OnePass()), timings)
    if service.fixed_pair.enabled:
        # Second chance in the same run: a pick that failed above (slow feed, busy winner model) is retried now
        # instead of waiting ~40 min for the next run, which GitHub may cancel.
        step('fixed_pair_retry', service.fixed_pair.poll, timings)
        step('goal_pick_alert', lambda: goal_pick_alert(service), timings)
    step('results_and_learning', lambda: (service.daily_cycle(capture=False), wait_for_learning(service)), timings)
    if mode == 'daily' and not trained:
        step('goal_training', lambda: service.goals.training_cycle(OnePass()), timings)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=('cycle', 'daily', 'publish'))
    parser.add_argument('--no-state', action='store_true', help='use data/ as it is (local dry run)')
    parser.add_argument('--timings', type=Path, help='write step timings as JSON here')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    os.environ.setdefault('ICEEDGE_CATCHUP_GAP_SECONDS', '5400')  # runs are ~30 min apart; >90 min = missed runs
    import actions_state
    import db_backend
    import web_snapshots
    if not db_backend.using_postgres():
        raise SystemExit('DATABASE_URL (Postgres) is required: picks, accounts and pages are stored there.')
    started_at, started = datetime.now(timezone.utc).isoformat(timespec='seconds'), time.monotonic()
    args.mode = effective_mode(args.mode, os.environ.get('GITHUB_EVENT_NAME', ''))
    timings, ok = {}, True
    use_state = not args.no_state
    if use_state:
        ok = step('state_pull', lambda: actions_state.pull(PROJECT / 'data'), timings)
        if not ok:
            raise SystemExit('Could not restore pipeline files; nothing was changed.')
    if args.mode != 'publish':
        step('winner_model_switch', winner_model_switch, timings)  # before build_service: the app loads the model
    service = build_service()
    if args.mode != 'publish':
        run_pipeline(service, args.mode, timings)
    counts = {}

    def publish():
        import publish as publisher
        counts.update(publisher.publish(service, 'full' if args.mode in ('daily', 'publish') else 'recent'))
    ok = step('publish', publish, timings) and ok
    if use_state:
        def save():
            with tempfile.TemporaryDirectory() as temporary:
                actions_state.pack(PROJECT / 'data', temporary)
                actions_state.push(temporary)
        ok = step('state_push', save, timings) and ok
    seconds = round(time.monotonic() - started, 1)
    failed = [name for name, value in timings.items() if value['result'] != 'ok']
    try:
        web_snapshots.record_run(args.mode, started_at, counts, seconds, not failed, ', '.join(failed))
    except Exception:
        LOG.exception('could not record the run')
    summary = {'mode': args.mode, 'seconds': seconds, 'steps': timings, 'snapshots': counts}
    if args.timings:
        args.timings.write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    service.server_close()
    # Step failures that the next run retries (e.g. a slow NHL feed) do not fail the workflow; publish/state do.
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
