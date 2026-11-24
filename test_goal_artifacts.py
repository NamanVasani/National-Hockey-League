"""Reference releases fail closed on malformed metadata, including warm caches."""
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import joblib

from goal_prediction import GoalPrediction, model_policy


class GoalArtifactChecks(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service = GoalPrediction(root=temporary.name)
        self.directory = self.service.directory('nhl', 'nhl')
        self.release = self.directory / 'releases' / ('a' * 32)
        self.release.mkdir(parents=True)
        joblib.dump(None, self.release / 'model.joblib')
        (self.release / 'history.json.gz').write_bytes(gzip.compress(b'[]'))
        self.report = {'version': 'a' * 32, 'sport': 'nhl', 'competition': 'nhl',
            'policy': model_policy('nhl'), 'name': 'fixture', 'input_sha256': 'b' * 64,
            'artifact_sha256': hashlib.sha256((self.release / 'model.joblib').read_bytes()).hexdigest(),
            'history_sha256': hashlib.sha256((self.release / 'history.json.gz').read_bytes()).hexdigest()}
        self.write_report(self.report)

    def write_report(self, report):
        raw = json.dumps(report).encode()
        (self.release / 'report.json').write_bytes(raw)
        self.write_manifest({'release': 'a' * 32, 'report_sha256': hashlib.sha256(raw).hexdigest()})

    def write_manifest(self, manifest):
        (self.directory / 'active.json').write_text(json.dumps(manifest))

    def load(self):
        return self.service.load('nhl', 'nhl')

    def test_manifest_shape_identifiers_and_checksums_fail_closed(self):
        for manifest in (None, [], {}, {'release': None}, {'release': 1},
                         {'release': '../outside'}, {'release': 'a' * 32},
                         {'release': 'a' * 32, 'report_sha256': []},
                         {'release': 'a' * 32, 'report_sha256': 'bad'}):
            with self.subTest(manifest=manifest):
                self.write_manifest(manifest)
                with self.assertRaises(RuntimeError):
                    self.load()

    def test_report_shape_identity_policy_and_required_hashes_fail_closed(self):
        invalid = [None, [], {}, {**self.report, 'version': 'c' * 32},
                   {**self.report, 'sport': 'football'}, {**self.report, 'competition': 'other'},
                   {**self.report, 'policy': None}]
        for field in ('input_sha256', 'artifact_sha256', 'history_sha256'):
            invalid += [{key: value for key, value in self.report.items() if key != field},
                        {**self.report, field: []}, {**self.report, field: 'bad'}]
        for report in invalid:
            with self.subTest(report=report):
                self.write_report(report)
                with self.assertRaises(RuntimeError):
                    self.load()

    def test_valid_warm_cache_reuses_model_and_features(self):
        loaded = self.load()
        with patch('goal_prediction.joblib.load') as load, patch('goal_prediction.score_features') as features:
            self.assertIs(self.load(), loaded)
            load.assert_not_called()
            features.assert_not_called()

    def test_warm_cache_does_not_bypass_changed_manifest_or_report(self):
        self.load()
        self.write_manifest({'release': 'a' * 32, 'report_sha256': '0' * 64})
        with self.assertRaisesRegex(RuntimeError, 'integrity'):
            self.load()
        self.write_report(self.report)
        (self.release / 'report.json').write_bytes(b'{}')
        with self.assertRaisesRegex(RuntimeError, 'integrity'):
            self.load()

    def test_warm_cache_rejects_in_place_release_changes_with_a_new_checksum(self):
        self.load()
        self.write_report({**self.report, 'name': 'changed-in-place'})
        with self.assertRaisesRegex(RuntimeError, 'changed after loading'):
            self.load()

    def test_fit_recovers_from_bad_manifest_and_missing_input_hash(self):
        for malformed in ('manifest', 'report'):
            with self.subTest(malformed=malformed):
                self.service._cache.clear()
                self.write_report(self.report)
                if malformed == 'manifest':
                    self.write_manifest({})
                else:
                    self.write_report({key: value for key, value in self.report.items() if key != 'input_sha256'})
                previous = (self.release / 'model.joblib').read_bytes()
                fitted_report = {'policy': model_policy('nhl'), 'sport': 'nhl', 'competition': 'nhl', 'name': 'fixture'}
                with patch('goal_prediction.train', return_value=(None, fitted_report, [], [])) as train, \
                        self.assertLogs('goal_prediction', level='WARNING'):
                    report = self.service.fit('nhl', 'nhl', games=[])
                train.assert_called_once()
                self.assertIsNone(train.call_args.kwargs['incumbent'])
                self.assertNotEqual(report['version'], 'a' * 32)
                self.assertEqual(self.load()[1]['version'], report['version'])
                self.assertEqual((self.release / 'model.joblib').read_bytes(), previous)


if __name__ == '__main__':
    main()
