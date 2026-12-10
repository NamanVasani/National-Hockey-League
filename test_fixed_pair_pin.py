"""Fails if any source fingerprinted by the permanent NHL fixed pair drifts from its pin.

`data/goals/fixed-pair.json` is local-only (gitignored), so the pinned hashes are copied here.
Changing a fingerprinted file withholds every NHL fixed-pair forecast in production
("Fixed model source changed; forecasts withheld."). Put new features in other modules
(e.g. score_service.py, score_totals.py) instead of editing these files.
"""
import json
import unittest

from nhl_fixed_pair import SOURCES, fingerprints
from update_data import PROJECT_DIR

PINNED = {
    'nhl_fixed_pair.py': 'ab2e760ddd1b34519376906e97c34f88222b8306641a2fbedf30c6e389093484',
    'research_nhl_combined.py': '9555eef79ccf40da694dd6a9b4b1b1b5ac7704ad8fb31bb8a8d7cf641509a3df',
    'goal_features.py': '390aa0b0a30dbfd41151338931cc22a99c67dad5e65c9cf172438c12aeefba55',
    'goal_performance.py': '948dcf72a4403bbe9190a84b4600d5af1a178d10123414f1a9a53896126f4d84',
    'nhl_distribution.py': '7e675721ef0f7f2e20ecd02824599bc5a65a2b5531088718982b0f67bd91caff',
    'goal_prediction.py': '3802f12e5e6e34a6edd6bc70207d60470783728f4c4a54a1feed869f62e6ff4b',
}


class FixedPairPin(unittest.TestCase):
    def test_fingerprinted_sources_match_pin(self):
        self.assertEqual(set(SOURCES), set(PINNED))
        drift = {name: digest for name, digest in fingerprints().items() if PINNED[name] != digest}
        self.assertEqual(drift, {}, 'Fingerprinted NHL fixed-pair sources changed; forecasts would be withheld.')

    def test_local_configuration_agrees_when_present(self):
        path = PROJECT_DIR / 'data/goals/fixed-pair.json'
        if not path.is_file():
            self.skipTest('No local fixed-pair configuration (CI).')
        self.assertEqual(json.loads(path.read_text())['code_sha256'], PINNED)


if __name__ == '__main__':
    unittest.main()
