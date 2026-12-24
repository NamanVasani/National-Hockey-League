"""Hosting checks: Postgres account backend, migration, first-boot admin, password policy, slim bundle.

The Postgres part runs only when ICEEDGE_TEST_DATABASE_URL points at a throwaway database (CI starts one);
it is dropped and recreated table by table, so never point it at a real database.
"""
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import auth
import db_backend
import production

TEST_URL = os.getenv('ICEEDGE_TEST_DATABASE_URL', '')


class Translation(unittest.TestCase):
    def test_sqlite_dialect_is_rewritten(self):
        self.assertEqual(db_backend.translate('SELECT * FROM users WHERE email = ? AND id = ?'),
                         'SELECT * FROM users WHERE email = %s AND id = %s')
        self.assertEqual(db_backend.translate("SELECT '?' , ? WHERE a LIKE '50%'"),
                         "SELECT '?' , %s WHERE a LIKE '50%%'")
        self.assertTrue(db_backend.translate('BEGIN IMMEDIATE').startswith('SELECT pg_advisory_xact_lock('))
        self.assertEqual(db_backend.translate('INSERT OR IGNORE INTO t VALUES (?,?)'),
                         'INSERT INTO t VALUES (%s,%s) ON CONFLICT DO NOTHING')
        self.assertIn("string_agg(provider, ',')", db_backend.translate('SELECT group_concat(provider) FROM x'))

    def test_row_behaves_like_sqlite_row(self):
        row = db_backend.Row(['id', 'email'], ('u1', 'a@b.c'))
        self.assertEqual((row[0], row['email'], dict(row)), ('u1', 'a@b.c', {'id': 'u1', 'email': 'a@b.c'}))

    def test_only_postgres_urls_switch_backend(self):
        for value, expected in (('', False), ('sqlite:///x', False), ('postgresql://u@h/db', True),
                                ('postgres://u@h/db', True)):
            with patch.dict(os.environ, {'DATABASE_URL': value}):
                self.assertIs(db_backend.using_postgres(), expected)


class AdminAndPasswords(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.db = patch.object(auth, 'DB_PATH', Path(self.temporary.name) / 'accounts.sqlite3')
        self.db.start()
        self.env = patch.dict(os.environ, {'DATABASE_URL': ''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.db.stop()
        self.temporary.cleanup()

    def test_new_passwords_need_capital_number_and_symbol(self):
        # Owner rule 24 Dec 2026: 8+ characters with a capital letter, a number and a symbol (production and local).
        with patch.dict(os.environ, {'ICEEDGE_ENV': 'production'}):
            for weak in ('Short1!', 'hockey@24', 'Hockey@ice', 'Hockey2024', 'HOCKEY 24'):
                with self.assertRaisesRegex(auth.AuthError, 'capital letter'):
                    auth.create_user('weak@example.test', weak)
            auth.create_user('ok@example.test', 'Hockey@24')
        auth.create_user('local@example.test', 'Puck#2026')

    def test_admin_is_created_once_from_environment(self):
        env = {'ICEEDGE_ADMIN_EMAIL': 'Owner@Example.test', 'ICEEDGE_ADMIN_PASSWORD': 'a-long-owner-passphrase-9'}
        with patch.dict(os.environ, env):
            self.assertEqual(auth.bootstrap_admin(), 'created')
            self.assertEqual(auth.bootstrap_admin(), 'exists')
            user = auth.verify_user('owner@example.test', env['ICEEDGE_ADMIN_PASSWORD'])
            self.assertTrue(auth.email_verification_status(user['id'])['email_verified'])
            import admin
            self.assertTrue(admin.is_admin(user))
        self.assertIsNone(auth.bootstrap_admin())

    def test_weak_admin_password_stops_production_start(self):
        for password in ('short-pass', 'aaaaaaaaaaaaaaaa', 'passwordpassword', 'Owner-is-my-password9'):
            env = {'ICEEDGE_ENV': 'production', 'ICEEDGE_ADMIN_EMAIL': 'owner@example.test',
                   'ICEEDGE_ADMIN_PASSWORD': password}
            with patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, 'refusing to start'):
                auth.bootstrap_admin()
        with patch.dict(os.environ, {'ICEEDGE_ADMIN_EMAIL': 'owner@example.test'}), \
                self.assertRaisesRegex(ValueError, 'both'):
            auth.bootstrap_admin()

    def test_production_needs_https_origin(self):
        import app
        with patch.dict(os.environ, {'ICEEDGE_ENV': 'production', 'ICEEDGE_PUBLIC_ORIGIN': ''}), \
                patch.object(app, 'load_environment'), self.assertRaisesRegex(ValueError, 'ICEEDGE_PUBLIC_ORIGIN'):
            app.configure_environment()


class HostedServerOptions(unittest.TestCase):
    def test_localhost_options_are_unchanged(self):
        self.assertEqual(production.hosted_options({}), production.SERVER_OPTIONS)

    def test_container_listens_on_platform_port_behind_one_proxy(self):
        options = production.hosted_options({'ICEEDGE_HOST': '0.0.0.0', 'PORT': '10000'})
        self.assertEqual((options['host'], options['port'], options['trusted_proxy_count']), ('0.0.0.0', 10000, 1))
        self.assertEqual(production.hosted_options({'ICEEDGE_HOST': '0.0.0.0'})['port'], 7860)


class SlimBundle(unittest.TestCase):
    def test_build_fetch_round_trip_verifies_checksums(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('slim', Path(__file__).parent / 'deploy' / 'slim.py')
        slim = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(slim)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / 'project' / 'data'
            (data / 'goals' / 'nhl').mkdir(parents=True)
            model = os.urandom(5000)
            (data / 'goals' / 'nhl' / 'model.joblib').write_bytes(model)
            (data / 'backups').mkdir()
            (data / 'backups' / 'huge.bin').write_bytes(b'x' * 10)
            (data / 'iceedge.sqlite3').write_bytes(b'accounts')
            with sqlite3.connect(data / 'goals' / 'telemetry.sqlite3') as db:
                db.execute('CREATE TABLE observations (game_id TEXT, source TEXT, observed_at TEXT, '
                           'start_time TEXT, usable_pregame INTEGER, sha256 TEXT, payload TEXT)')
                db.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?,?)',
                               [('1', 's', '2020-01-01T00:00:00+00:00', '', 0, '', 'old'),
                                ('2', 's', '2999-01-01T00:00:00+00:00', '', 0, '', 'new')])
            out = root / 'bundle'
            manifest = slim.build(data, out, rules={'include': ['goals/**', 'iceedge.sqlite3'],
                                                    'exclude': ['backups/**']}, telemetry_days=7, part_bytes=2000)
            names = {entry['path'] for entry in manifest['files']}
            self.assertIn('goals/nhl/model.joblib', names)
            self.assertNotIn('backups/huge.bin', names)
            self.assertNotIn('iceedge.sqlite3', names)  # account data never goes into the bundle
            self.assertGreater(len(manifest['parts']), 1)
            digest = slim.sha256_file(out / 'manifest.json')
            target = root / 'restored'
            slim.fetch(out.as_uri(), target, digest)
            self.assertEqual((target / 'goals/nhl/model.joblib').read_bytes(), model)
            with sqlite3.connect(target / 'goals/telemetry.sqlite3') as db:
                self.assertEqual(db.execute('SELECT payload FROM observations').fetchall(), [('new',)])
            slim.fetch(out.as_uri(), target, digest)  # second start: already verified, no download
            with self.assertRaisesRegex(ValueError, 'checksum'):
                slim.fetch(out.as_uri(), root / 'other', '0' * 64)
            part = out / manifest['parts'][0]['name']
            part.write_bytes(b'tampered' + part.read_bytes()[8:])
            with self.assertRaisesRegex(ValueError, 'checksum'):
                slim.fetch(out.as_uri(), root / 'third', digest)

    def test_unsafe_archive_members_are_refused(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('slim', Path(__file__).parent / 'deploy' / 'slim.py')
        slim = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(slim)
        for name in ('../escape.txt', '/abs.txt'):
            info = tarfile.TarInfo(name)
            self.assertFalse(slim.safe_member(info))
        link = tarfile.TarInfo('ok'); link.type = tarfile.SYMTYPE
        self.assertFalse(slim.safe_member(link))


class LedgerSnapshots(unittest.TestCase):
    def test_snapshot_and_restore_round_trip_with_checksums(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('state_sync', Path(__file__).parent / 'deploy' / 'state_sync.py')
        state_sync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(state_sync)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            remote, data = root / 'remote', root / 'data'
            (data / 'goals').mkdir(parents=True)
            with sqlite3.connect(data / 'goals' / 'predictions.sqlite3') as db:
                db.execute('CREATE TABLE picks (id INTEGER)')
                db.execute('INSERT INTO picks VALUES (7)')

            class FakeApi:
                def create_commit(self, repo_id, repo_type, operations, commit_message):
                    for operation in operations:
                        target = remote / operation.path_in_repo
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(Path(operation.path_or_fileobj).read_bytes())

                def super_squash_history(self, **_):
                    pass

            def download(repo, filename, repo_type, token, local_dir):
                from huggingface_hub.errors import EntryNotFoundError
                if not (remote / filename).is_file():
                    raise EntryNotFoundError(filename)
                target = Path(local_dir) / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((remote / filename).read_bytes())
                return str(target)

            with patch('huggingface_hub.hf_hub_download', download):
                self.assertIn('no snapshot', state_sync.restore(data, repo='me/state')['state'])
                meta = state_sync.snapshot(data, api=FakeApi(), repo='me/state')
                self.assertEqual(list(meta['files']), ['goals/predictions.sqlite3'])
                (data / 'goals' / 'predictions.sqlite3').unlink()
                self.assertEqual(state_sync.restore(data, repo='me/state'), {'goals/predictions.sqlite3': 'restored'})
                with sqlite3.connect(data / 'goals' / 'predictions.sqlite3') as db:
                    self.assertEqual(db.execute('SELECT id FROM picks').fetchall(), [(7,)])
                packed = remote / 'state/goals/predictions.sqlite3.gz'
                packed.write_bytes(packed.read_bytes() + b'x')
                self.assertIn('checksum', state_sync.restore(data, repo='me/state')['goals/predictions.sqlite3'])


@unittest.skipUnless(TEST_URL, 'Set ICEEDGE_TEST_DATABASE_URL to a throwaway Postgres to run these.')
class PostgresAccounts(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'DATABASE_URL': TEST_URL})
        self.env.start()
        import psycopg
        with psycopg.connect(TEST_URL) as raw:
            for table in reversed(db_backend.TABLES + ('iceedge_meta',)):
                raw.execute(f'DROP TABLE IF EXISTS {table} CASCADE')
        db_backend._pools.clear()

    def tearDown(self):
        for pool in db_backend._pools.values():
            while not pool.idle.empty():
                pool.idle.get().close()
        db_backend._pools.clear()
        self.env.stop()

    def test_account_flows_match_sqlite(self):
        password = 'Isolated-strong-password9'
        user = auth.create_user('pg@example.test', password)
        with self.assertRaisesRegex(auth.AuthError, 'already exists'):
            auth.create_user('pg@example.test', password)
        self.assertEqual(auth.verify_user('pg@example.test', password), user)
        token = auth.issue_session(user['id'])
        self.assertEqual(auth.user_from_session(token), user)
        verification = auth.issue_email_verification(user['id'])
        self.assertEqual(auth.confirm_email_verification(user['id'], verification), {'email_verified': True})
        auth.end_session(token)
        self.assertIsNone(auth.user_from_session(token))
        import admin
        listed = admin.list_users()
        self.assertEqual([row['email'] for row in listed], ['pg@example.test'])
        game = {'game_date': '2026-12-10', 'away': 'BOS', 'home': 'TOR', 'away_name': 'Boston',
                'home_name': 'Toronto', 'winner': 'TOR', 'winner_name': 'Toronto', 'home_probability': .61,
                'start_time_utc': '2999-01-01T00:00:00Z', 'model_sha256': 'a' * 64}
        first = auth.record_prediction(2026020001, game, 'FUT')
        again = auth.record_prediction(2026020001, {**game, 'winner': 'BOS'}, 'FUT')
        self.assertEqual(first['predicted_winner'], again['predicted_winner'])  # history cannot be rewritten
        self.assertTrue(auth.record_reference(2026020001, game, .55, 'home-rate'))
        self.assertFalse(auth.record_reference(2026020001, game, .55, 'home-rate'))
        payload = {'id': 2026020001, 'startTimeUTC': '2999-01-01T00:00:00Z', 'gameState': 'FUT'}
        self.assertTrue(auth.record_pregame_inputs(2026020001, 'landing', payload))
        self.assertFalse(auth.record_pregame_inputs(2026020001, 'landing', payload))
        auth.finalize_prediction(2026020001, 'TOR')
        board = auth.prediction_scoreboard()
        self.assertEqual(board['total']['success_points'], 1)
        history = auth.prediction_history()
        self.assertEqual((history[0]['actual_winner'], history[0]['correct']), ('TOR', 1))
        self.assertEqual(admin.delete_user({'id': 'someone-else'}, user['id']), {'deleted': user['id']})

    def test_migration_copies_sqlite_and_is_repeatable(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('migrate', Path(__file__).parent / 'deploy' / 'migrate_accounts.py')
        migrate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migrate)
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'accounts.sqlite3'
            with patch.object(auth, 'DB_PATH', source), patch.dict(os.environ, {'DATABASE_URL': ''}):
                user = auth.create_user('move@example.test', 'Isolated-strong-password9')
                auth.issue_session(user['id'])
            first = migrate.migrate(source)
            self.assertEqual(first['users']['inserted'], 1)
            self.assertEqual(first['sessions']['postgres_after'], 1)
            second = migrate.migrate(source)
            self.assertEqual(sum(table['inserted'] for table in second.values()), 0)
        self.assertEqual(auth.verify_user('move@example.test', 'Isolated-strong-password9')['id'], user['id'])

    def test_export_for_private_report(self):
        auth.create_user('report@example.test', 'Isolated-strong-password9')
        with tempfile.TemporaryDirectory() as temporary:
            path = db_backend.export_to_sqlite(Path(temporary) / 'copy.sqlite3')
            with sqlite3.connect(path) as copy:
                self.assertEqual(copy.execute('SELECT email FROM users').fetchall(), [('report@example.test',)])


if __name__ == '__main__':
    unittest.main()
