"""Switch the fixed NHL goal pick to goal model v2 (run once, after the PR is merged and reviewed).

Walk-forward evidence: docs/MODEL_FIX_2026_12.md (owner rule 32.2%->35.5% on 2025-26, 35.0%->40.5% this season).
Writes a NEW fixed-pair release id, so every pick already saved stays in its own ledger untouched; the old config is
kept as fixed-pair.json.before-goal-v2 for rollback (copy it back + its sha256 to undo).
Usage: python enable_goal_model_v2.py
"""
from datetime import datetime, timezone
import hashlib
import json
import uuid

import nhl_goal_model_v2
from nhl_fixed_pair import fingerprints
from update_data import PROJECT_DIR

HALF_LIFE_DAYS, GOALIE_WEIGHT = 90.0, 0.0  # chosen on 2024-25 only (research/model_fix_2026_12.py)


def main():
    path = PROJECT_DIR / 'data/goals/fixed-pair.json'
    raw = path.read_bytes()
    if path.with_suffix('.json.sha256').read_text().strip() != hashlib.sha256(raw).hexdigest():
        raise SystemExit('fixed-pair.json checksum failed; review by hand.')
    config = json.loads(raw)
    if config.get('goal_model') == nhl_goal_model_v2.POLICY:
        print('Goal model v2 already enabled.')
        return
    path.with_name('fixed-pair.json.before-goal-v2').write_bytes(raw)
    path.with_name('fixed-pair.json.before-goal-v2.sha256').write_text(hashlib.sha256(raw).hexdigest())
    now = datetime.now(timezone.utc).isoformat()
    config.update({'release': uuid.uuid4().hex, 'name': 'Team strength Poisson v2 (owner-rule score, follows winner pick)',
                   'goal_model': nhl_goal_model_v2.POLICY, 'goal_half_life_days': HALF_LIFE_DAYS,
                   'goal_goalie_weight': GOALIE_WEIGHT, 'code_sha256': fingerprints(), 'enabled_at': now,
                   'previous_release': config['release'],
                   'goal_model_change': {'at': now, 'reason': 'Owner-rule score pick; see docs/MODEL_FIX_2026_12.md'}})
    data = json.dumps(config, indent=1).encode()
    path.write_bytes(data)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(data).hexdigest())
    print('Enabled', config['release'])


if __name__ == '__main__':
    main()
