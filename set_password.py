"""Owner tool: set a new password for an existing account from this Mac (no email needed).

Usage: .venv/bin/python set_password.py you@example.com
The password is typed privately (not shown, not saved anywhere except as the usual one-way hash).
"""
from getpass import getpass
import secrets
import sys

import auth


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: .venv/bin/python set_password.py you@example.com')
    email = sys.argv[1].strip().lower()
    password = getpass('New password (10-128 characters): ')
    if getpass('Type it again: ') != password:
        raise SystemExit('The two passwords do not match. Nothing changed.')
    if not auth.min_password_length() <= len(password) <= 128:
        raise SystemExit(f'Password must contain {auth.min_password_length()} to 128 characters. Nothing changed.')
    salt = secrets.token_hex(16)
    with auth._db() as db:
        row = db.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
        if row is None:
            raise SystemExit('No account with that email. Nothing changed.')
        db.execute('UPDATE users SET salt = ?, password_hash = ? WHERE id = ?',
                   (salt, auth._hash_password(password, salt), row['id']))
        db.execute('DELETE FROM sessions WHERE user_id = ?', (row['id'],))  # sign out old logins
        db.execute('DELETE FROM password_resets WHERE user_id = ?', (row['id'],))
    print('Password changed for', email, '- sign in again with the new password.')


if __name__ == '__main__':
    main()
