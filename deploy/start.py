"""Container entry point: fetch + verify the slim data bundle, restore pick ledgers, run the site, save on exit.

Order at boot:
  1. deploy/slim.py fetch  (DATA_BUNDLE_URL + DATA_BUNDLE_SHA256; skipped when already unpacked and verified)
  2. verify the pinned NHL fixed pair (code + model hashes); a mismatch is logged loudly, and the app itself
     withholds fixed-pair forecasts exactly as on the Mac
  3. restore the latest ledger snapshot (only if HF_STATE_REPO is set)
  4. run `python production.py` as a child; snapshot ledgers every STATE_SYNC_HOURS and after it stops
"""
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'deploy'))
import slim  # noqa: E402
import state_sync  # noqa: E402

LOG = logging.getLogger('start')


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(message)s')
    data = PROJECT / 'data'
    url, digest = os.getenv('DATA_BUNDLE_URL', ''), os.getenv('DATA_BUNDLE_SHA256', '')
    if url:
        LOG.info('data bundle: %s', slim.fetch(url, data, digest, os.getenv('HF_TOKEN') or None))
    elif not (data / slim.MARKER).is_file():
        raise SystemExit('Set DATA_BUNDLE_URL and DATA_BUNDLE_SHA256 (see docs/DEPLOY.md).')
    LOG.info('fixed pair: %s', slim.verify_fixed_pair(PROJECT))
    if state_sync.configured():
        try:
            LOG.info('ledger restore: %s', state_sync.restore(data))
        except Exception as error:  # a broken snapshot must not keep the site down; the bundle copy is used
            LOG.error('ledger restore failed, using bundle copies: %s', error)
    child = subprocess.Popen([sys.executable, str(PROJECT / 'production.py')], cwd=PROJECT)
    stop = threading.Event()

    def forward(signum, _frame):
        stop.set()
        child.send_signal(signum)
    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    hours = float(os.getenv('STATE_SYNC_HOURS', '6'))
    while child.poll() is None:
        if stop.wait(hours * 3600) or child.poll() is not None:
            break
        if state_sync.configured():
            try:
                LOG.info('ledger snapshot: %s', state_sync.snapshot(data)['saved_at'])
            except Exception as error:
                LOG.error('ledger snapshot failed, will retry: %s', error)
    try:
        code = child.wait(timeout=25)
    except subprocess.TimeoutExpired:
        child.kill()
        code = child.wait()
    if state_sync.configured():
        try:
            LOG.info('final ledger snapshot: %s', state_sync.snapshot(data)['saved_at'])
        except Exception as error:
            LOG.error('final ledger snapshot failed: %s', error)
    raise SystemExit(code)


if __name__ == '__main__':
    main()
