"""Switch the selected NHL goal pair to the team-strength Poisson goal model (run once, after review).

Writes a new fixed-pair release id so old picks stay in their own archived ledger; the old config is kept
as fixed-pair.json.before-goal-model. Usage: python enable_goal_model.py
"""
from datetime import datetime, timezone
import hashlib
import json
import uuid

import nhl_goal_model
from nhl_fixed_pair import fingerprints
from update_data import PROJECT_DIR


def main():
    path = PROJECT_DIR/'data/goals/fixed-pair.json'
    raw = path.read_bytes()
    config = json.loads(raw)
    if config.get('goal_model') == nhl_goal_model.POLICY and config['code_sha256'] == fingerprints():
        print('Goal model already enabled.')
        return
    path.with_name('fixed-pair.json.before-goal-model').write_bytes(raw)
    now = datetime.now(timezone.utc).isoformat()
    config.update({'release': uuid.uuid4().hex, 'name': 'Team attack/defence Poisson (home ice, rest, recent form)',
                   'goal_model': nhl_goal_model.POLICY, 'code_sha256': fingerprints(), 'enabled_at': now,
                   'previous_release': config['release'],
                   'goal_model_change': {'at': now, 'reason': 'Old decision rule picked only 4-2 / 2-4; see docs/GOAL_MODEL_2026_12.md'}})
    data = json.dumps(config, indent=1).encode()
    path.write_bytes(data)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(data).hexdigest())
    print('Enabled', config['release'])


if __name__ == '__main__':
    main()
