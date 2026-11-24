"""NHL-only backup storage and unchanged-file recovery regression."""
import hashlib
import errno
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import operations
from deploy.local_service import documents


class StorageChecks(TestCase):
    def test_full_snapshots_share_only_verified_unchanged_files(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            processed = root/'data/processed'; processed.mkdir(parents=True)
            for name in ('game.csv','game_teams_stats.csv','game_goalie_stats.csv','team_info.csv'):
                (processed/name).write_text('id\n1\n')
            model = root/'nhl_model_final.joblib'; model.write_bytes(b'fixed NHL model'*1000)
            checksum = model.with_suffix('.joblib.sha256')
            checksum.write_text(hashlib.sha256(model.read_bytes()).hexdigest())
            with sqlite3.connect(root/'data/iceedge.sqlite3') as db:
                db.execute('CREATE TABLE sample (value TEXT)')
                db.execute("INSERT INTO sample VALUES ('original')")
            (root/'data/goals').mkdir()
            with sqlite3.connect(root/'data/goals/telemetry.sqlite3') as db:
                db.execute('CREATE TABLE sample (value TEXT)')
                db.execute('INSERT INTO sample VALUES (?)',('NHL telemetry '*1000,))
            first = operations.backup(root)
            with sqlite3.connect(root/'data/iceedge.sqlite3') as db:
                db.execute("UPDATE sample SET value='new'")
            second = operations.backup(root)
            self.assertEqual((first/model.name).stat().st_ino,(second/model.name).stat().st_ino)
            self.assertNotEqual((first/'data/iceedge.sqlite3').stat().st_ino,(second/'data/iceedge.sqlite3').stat().st_ino)
            self.assertTrue(operations.recovery_check(second)['recovery_verified'])
            self.assertIn('data/goals/telemetry.sqlite3.gz',operations.verify_backup(second)['files'])
            recovered = root/'recovered'
            operations.recover_to_empty(second,recovered)
            with sqlite3.connect(recovered/'data/goals/telemetry.sqlite3') as db:
                self.assertEqual(db.execute('SELECT value FROM sample').fetchone()[0],'NHL telemetry '*1000)
            with sqlite3.connect(first/'data/iceedge.sqlite3') as db:
                self.assertEqual(db.execute('SELECT value FROM sample').fetchone()[0],'original')
            logical = sum(p.stat().st_size for p in (root/'data/backups').rglob('*') if p.is_file())
            self.assertLess(operations.backup_bytes(root/'data/backups'),logical)
            model.write_bytes(b'new NHL weights')
            checksum.write_text(hashlib.sha256(model.read_bytes()).hexdigest())
            third = operations.backup(root)
            self.assertNotEqual((first/model.name).stat().st_ino,(third/model.name).stat().st_ino)
            self.assertTrue(operations.recovery_check(third)['recovery_verified'])
            with patch.object(operations.os,'link',side_effect=OSError(errno.EXDEV,'Different filesystem')):
                copied = operations.backup(root)
            self.assertNotEqual((third/model.name).stat().st_ino,(copied/model.name).stat().st_ino)
            self.assertTrue(operations.recovery_check(copied)['recovery_verified'])
            with self.assertRaises(RuntimeError): operations.backup(root,storage_budget=1)
            self.assertTrue(operations.recovery_check(first)['recovery_verified'])

    def test_backup_runs_on_calendar_not_every_server_install(self):
        configs = documents(Path('/tmp/nhl'),Path('/tmp/nhl/.venv/bin/python'))
        self.assertFalse(configs['com.iceedge.nhl.backup']['RunAtLoad'])
        self.assertEqual(configs['com.iceedge.nhl.backup']['StartCalendarInterval'],{'Hour':4,'Minute':30})
        self.assertTrue(configs['com.iceedge.nhl']['RunAtLoad'])
        self.assertTrue(configs['com.iceedge.nhl']['KeepAlive'])
