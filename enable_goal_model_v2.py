"""Switch the fixed NHL goal pick to goal model v2, or roll it back (owner approved 24 Dec 2026).

Walk-forward evidence: docs/MODEL_FIX_2026_12.md (owner rule 32.2%->35.5% on 2025-26, 35.0%->40.5% this season).

Where it runs: the live fixed-pair config lives in the private pipeline state (deploy/actions_state.py), not in git,
so deploy/actions_job.py calls enable() right after it pulls the state and before the fixed-pair steps. It is safe to
run on every pipeline run:
  * it only switches the exact reviewed v1 release (REVIEWED_RELEASE) with a valid checksum; anything else is left
    alone and goal picks continue with the current model;
  * the new release id is derived from the previous one (uuid5), so a re-run, or a run that started before the
    switch and pushed the old config back, always lands on the SAME v2 release: the v2 ledger is never split;
  * the old config is kept INSIDE the state as goals/fixed-pair.before-goal-v2.json (+ .sha256) for rollback;
  * the new config is pinned to the current code, so the re-pin check never withholds a goal pick.
Picks already saved stay in the old release's ledger, untouched.

Roll back: set the GitHub repository variable ICEEDGE_GOAL_MODEL=v1 (the next pipeline run calls rollback()),
or locally: python enable_goal_model_v2.py --rollback
Usage:      python enable_goal_model_v2.py            # switch (same safety checks)
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import uuid

import nhl_goal_model
import nhl_goal_model_v2
from nhl_fixed_pair import fingerprints
from update_data import PROJECT_DIR

HALF_LIFE_DAYS, GOALIE_WEIGHT = 90.0, 0.0  # chosen on 2024-25 only (research/model_fix_2026_12.py)
# The fixed-pair release that was live (v1 goal model) when the owner approved the switch on 24 Dec 2026.
REVIEWED_RELEASE = '0a117ec8ffeb48ac9d33a76e3fa82710'
BACKUP = 'fixed-pair.before-goal-v2.json'
NAME = 'Team strength Poisson v2 (owner-rule score, follows winner pick)'


def _default_path():
    return PROJECT_DIR / 'data/goals/fixed-pair.json'


def _sha(path):
    return path.with_name(path.name + '.sha256')


def _write(path, config):
    data = json.dumps(config, indent=1).encode()
    path.write_bytes(data)
    _sha(path).write_text(hashlib.sha256(data).hexdigest())


def _verified(path):
    raw = path.read_bytes()
    if not _sha(path).is_file() or _sha(path).read_text().strip() != hashlib.sha256(raw).hexdigest():
        return raw, None
    return raw, json.loads(raw)


def v2_release(previous_release):
    return uuid.uuid5(uuid.NAMESPACE_URL, f'iceedge/fixed-pair/{previous_release}/{nhl_goal_model_v2.POLICY}').hex


def enable(path=None, reviewed_release=REVIEWED_RELEASE):
    """Returns 'absent', 'checksum_mismatch', 'already_v2', 'not_reviewed' or 'enabled'. Never raises on a mismatch."""
    path = path or _default_path()
    if not path.is_file():
        return 'absent'
    raw, config = _verified(path)
    if config is None:
        return 'checksum_mismatch'
    if config.get('goal_model') == nhl_goal_model_v2.POLICY:
        return 'already_v2'
    if config.get('release') != reviewed_release or config.get('goal_model') != nhl_goal_model.POLICY:
        return 'not_reviewed'
    backup = path.with_name(BACKUP)
    backup.write_bytes(raw)
    _sha(backup).write_text(hashlib.sha256(raw).hexdigest())
    now = datetime.now(timezone.utc).isoformat()
    config.update({'release': v2_release(config['release']), 'name': NAME,
                   'goal_model': nhl_goal_model_v2.POLICY, 'goal_half_life_days': HALF_LIFE_DAYS,
                   'goal_goalie_weight': GOALIE_WEIGHT, 'code_sha256': fingerprints(), 'enabled_at': now,
                   'previous_release': config['release'],
                   'goal_model_change': {'at': now, 'reason': 'Owner-rule score pick; see docs/MODEL_FIX_2026_12.md'}})
    _write(path, config)
    return 'enabled'


def rollback(path=None):
    """Restore the v1 config saved by enable(): 'absent', 'not_v2', 'no_backup', 'checksum_mismatch' or 'rolled_back'."""
    path = path or _default_path()
    if not path.is_file():
        return 'absent'
    _, config = _verified(path)
    if config is None:
        return 'checksum_mismatch'
    if config.get('goal_model') != nhl_goal_model_v2.POLICY:
        return 'not_v2'
    backup = path.with_name(BACKUP)
    if not backup.is_file():
        return 'no_backup'
    _, old = _verified(backup)
    if old is None:
        return 'checksum_mismatch'
    # Keep the old release id (its ledger continues); pin it to today's code so the re-pin check accepts it.
    old['code_sha256'] = fingerprints()
    old.setdefault('code_changes', []).append({'at': datetime.now(timezone.utc).isoformat(),
                                               'reason': f'Goal model v2 rolled back (v2 release {config["release"]})'})
    _write(path, old)
    return 'rolled_back'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--rollback', action='store_true', help='restore the v1 goal model config')
    args = parser.parse_args()
    print(rollback() if args.rollback else enable())


if __name__ == '__main__':
    main()
