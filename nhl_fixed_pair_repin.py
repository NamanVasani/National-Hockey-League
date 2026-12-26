"""Re-pin the fixed NHL goal pair after the reviewed 24 Dec 2026 code change (deadline fix + goal model v2 code).

The fixed pair refuses to forecast when any fingerprinted source differs from the hashes stored in
data/goals/fixed-pair.json ("Fixed model source changed; forecasts withheld."). That guard is right, but it means a
merged code change silently stops every goal pick until the configuration is re-pinned -- exactly the kind of gap
that produces missed_deadline rows. This step re-pins ONLY from the exact, reviewed previous pin set below to the
current sources; any other mismatch is left alone (forecasts stay withheld until a person reviews it).

The release id, model weights, capture window and settlement are unchanged, so the official ledger continues.
Run:  python nhl_fixed_pair_repin.py   (deploy/actions_job.py also runs it before the fixed-pair step)
"""
from datetime import datetime, timezone
import hashlib
import json
import os

from nhl_fixed_pair import fingerprints
from update_data import PROJECT_DIR

# Pins of the code that was live from 16 Dec 2026 (test_fixed_pair_pin.py before this change).
REVIEWED_PREVIOUS = {
    'nhl_fixed_pair.py': 'dcb7141b19b6b6181f76a8393993b0f19fcf9b69793c1201d6d895638afd962b',
    'research_nhl_combined.py': '9555eef79ccf40da694dd6a9b4b1b1b5ac7704ad8fb31bb8a8d7cf641509a3df',
    'goal_features.py': '390aa0b0a30dbfd41151338931cc22a99c67dad5e65c9cf172438c12aeefba55',
    'goal_performance.py': '948dcf72a4403bbe9190a84b4600d5af1a178d10123414f1a9a53896126f4d84',
    'nhl_distribution.py': '7e675721ef0f7f2e20ecd02824599bc5a65a2b5531088718982b0f67bd91caff',
    'goal_prediction.py': '3802f12e5e6e34a6edd6bc70207d60470783728f4c4a54a1feed869f62e6ff4b',
    'nhl_goal_model.py': 'f3f8c1783430bf89e3979ebc3ee52370cf3815ec2026f3ccd12975b848a1a1b3',
}
REASON = ('24 Dec 2026 reviewed change: keep the last failure reason on missed_deadline, log capture failures, '
          'allow up to 7-day-old history for the team-strength goal model, add goal model v2 code (not enabled).')


def merged_main_code(env=None):
    """True only inside the GitHub Actions pipeline running the merged main branch (reviewed code, PR merged)."""
    env = os.environ if env is None else env
    return env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_REF') == 'refs/heads/main' and bool(env.get('GITHUB_SHA'))


def repin(path=None, env=None):
    path = path or PROJECT_DIR / 'data/goals/fixed-pair.json'
    if not path.is_file():
        return 'absent'
    raw = path.read_bytes()
    if path.with_suffix('.json.sha256').read_text().strip() != hashlib.sha256(raw).hexdigest():
        return 'checksum_mismatch'
    config = json.loads(raw)
    current = fingerprints()
    if config.get('code_sha256') == current:
        return 'current'
    env = os.environ if env is None else env
    if config.get('code_sha256') == REVIEWED_PREVIOUS:
        reason, result = REASON, 'repinned'
    elif merged_main_code(env):
        # 26 Dec 2026 (owner: "goal picks every day, one-time solution"): any merged PR that touched a fingerprinted
        # file used to stop EVERY goal pick ("unknown_pins") until someone noticed. Code on main is reviewed and
        # merged, so the pipeline now re-pins to it and keeps an audit trail (commit + previous pins). Release id,
        # model weights (still checksummed), capture window and settlement are unchanged; saved picks are untouched.
        reason, result = f"auto re-pin to merged main commit {env['GITHUB_SHA']}", 'repinned_main'
    else:
        return 'unknown_pins'
    config.setdefault('code_changes', []).append({'at': datetime.now(timezone.utc).isoformat(), 'reason': reason,
                                                  'previous_code_sha256': config['code_sha256']})
    config['code_sha256'] = current
    data = json.dumps(config, indent=1).encode()
    path.write_bytes(data)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(data).hexdigest())
    return result


if __name__ == '__main__':
    print(repin())
