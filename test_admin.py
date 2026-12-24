"""Owner-only admin rules, checked on a throwaway database."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import admin
import auth


class AdminRules(unittest.TestCase):
    def setUp(self):
        directory = tempfile.mkdtemp()
        self.patch = mock.patch.object(auth, 'DB_PATH', Path(directory) / 'auth.sqlite3')
        self.patch.start()
        self.env = mock.patch.dict(os.environ, {'ICEEDGE_ADMIN_EMAILS': 'owner@example.test, second@example.test'})
        self.env.start()
        self.owner = auth.create_user('owner@example.test', 'Correct horse battery 1!')
        self.second = auth.create_user('second@example.test', 'Correct horse battery 2!')
        self.guest = auth.create_user('guest@example.test', 'Correct horse battery 3!')

    def tearDown(self):
        self.env.stop()
        self.patch.stop()

    def test_only_listed_emails_are_admins(self):
        self.assertTrue(admin.is_admin({'id': 'x', 'email': 'OWNER@example.test'}))
        self.assertFalse(admin.is_admin({'id': 'x', 'email': 'guest@example.test'}))
        self.assertFalse(admin.is_admin(None))
        with mock.patch.dict(os.environ, {'ICEEDGE_ADMIN_EMAILS': ''}):
            self.assertFalse(admin.is_admin({'id': 'x', 'email': 'owner@example.test'}))

    def test_listing_marks_admins(self):
        users = {user['email']: user for user in admin.list_users()}
        self.assertTrue(users['owner@example.test']['admin'])
        self.assertFalse(users['guest@example.test']['admin'])
        self.assertNotIn('password_hash', users['guest@example.test'])

    def test_admin_can_sign_out_and_delete_a_normal_account(self):
        auth.issue_session(self.guest['id'])
        self.assertEqual(admin.sign_out_user(self.owner, self.guest['id'])['signed_out_sessions'], 1)
        auth.issue_session(self.guest['id'])
        admin.delete_user(self.owner, self.guest['id'])
        self.assertNotIn('guest@example.test', {user['email'] for user in admin.list_users()})

    def test_admin_accounts_are_protected(self):
        with self.assertRaises(ValueError):
            admin.delete_user(self.owner, self.owner['id'])
        with self.assertRaises(ValueError):
            admin.delete_user(self.owner, self.second['id'])
        with self.assertRaises(ValueError):
            admin.delete_user(self.owner, 'missing')


if __name__ == '__main__':
    unittest.main()
