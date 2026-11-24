"""Copy the newest recovery-tested backup off this Mac as one encrypted file.

Usage (passphrase is asked for interactively and never stored):
    .venv/bin/python deploy/offsite_backup.py --dest "~/Library/CloudStorage/GoogleDrive-<account>/My Drive/IceEdge"
Unattended (nightly launch agent): passphrase from the macOS Keychain item "iceedge-offsite-backup",
destination auto-detected as the Google Drive for desktop folder "My Drive/IceEdge", newest --keep snapshots kept:
    .venv/bin/python deploy/offsite_backup.py --auto --keep 3
Restore:
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in <file>.tar.gz.enc | tar -xz
The archive is verified by decrypting it again and comparing its SHA-256 before the command reports success.
"""
import argparse
from datetime import datetime, timezone
import getpass
import glob
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
BACKUPS = PROJECT / 'data' / 'backups'
CIPHER = ['-aes-256-cbc', '-pbkdf2', '-iter', '600000', '-salt']


def newest_backup():
    """Newest full backup directory (has backup.json) plus the newest compact NHL model archive."""
    full = sorted(path for path in BACKUPS.iterdir() if path.is_dir() and (path / 'backup.json').is_file())
    compact = sorted(BACKUPS.glob('fixed-pair-*.tar.gz'))
    if not full:
        raise SystemExit('No full backup with backup.json found.')
    return full[-1], (compact[-1] if compact else None)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


KEYCHAIN_SERVICE = 'iceedge-offsite-backup'


def keychain_passphrase():
    result = subprocess.run(['security', 'find-generic-password', '-s', KEYCHAIN_SERVICE, '-w'],
                            capture_output=True, text=True)
    if result.returncode != 0 or len(result.stdout.strip()) < 12:
        raise SystemExit(f'Keychain item "{KEYCHAIN_SERVICE}" is missing.')
    return result.stdout.strip()


def drive_folder():
    matches = sorted(glob.glob(os.path.expanduser('~/Library/CloudStorage/GoogleDrive-*/My Drive/IceEdge')))
    return Path(matches[0]) if matches else None


def prune(dest, keep):
    """Keep only the newest `keep` snapshots (each .enc with its .json manifest)."""
    snapshots = sorted(dest.glob('iceedge-backup-*.tar.gz.enc'))
    for old in snapshots[:-keep] if keep > 0 else []:
        old.unlink()
        manifest = dest / (old.name[:-4] + '.json')
        if manifest.exists():
            manifest.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dest', help='Folder synced off this Mac (e.g. Google Drive)')
    parser.add_argument('--auto', action='store_true', help='Unattended: Keychain passphrase, auto-detected Drive folder')
    parser.add_argument('--keep', type=int, default=3, help='Snapshots to keep in the destination')
    args = parser.parse_args()
    dest = Path(os.path.expanduser(args.dest)) if args.dest else drive_folder() if args.auto else None
    if dest is None:
        # Not an error for the nightly job: Google Drive for desktop is simply not installed yet.
        print(json.dumps({'status': 'skipped', 'reason': 'Google Drive folder My Drive/IceEdge not found on this Mac'}))
        return
    if not dest.is_dir():
        raise SystemExit(f'Destination folder does not exist: {dest}')
    full, compact = newest_backup()
    if args.auto:
        passphrase = keychain_passphrase()
    else:
        passphrase = getpass.getpass('Choose a backup passphrase (keep it safe; it cannot be recovered): ')
        if len(passphrase) < 12 or passphrase != getpass.getpass('Repeat passphrase: '):
            raise SystemExit('Passphrases must match and be at least 12 characters.')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    name = f'iceedge-backup-{stamp}.tar.gz'
    env = {**os.environ, 'ICEEDGE_BACKUP_PASS': passphrase}
    with tempfile.TemporaryDirectory() as temporary:
        plain = Path(temporary) / name
        with tarfile.open(plain, 'w:gz') as archive:
            archive.add(full, arcname=full.name)
            if compact:
                archive.add(compact, arcname=compact.name)
        plain_hash = sha256(plain)
        target = dest / (name + '.enc')
        partial = dest / (name + '.enc.partial')
        subprocess.run(['openssl', 'enc', *CIPHER, '-pass', 'env:ICEEDGE_BACKUP_PASS', '-in', str(plain), '-out', str(partial)],
                       check=True, env=env)
        check = Path(temporary) / 'check.tar.gz'
        subprocess.run(['openssl', 'enc', '-d', *CIPHER[:-1], '-pass', 'env:ICEEDGE_BACKUP_PASS', '-in', str(partial), '-out', str(check)],
                       check=True, env=env)
        if sha256(check) != plain_hash:
            partial.unlink()
            raise SystemExit('Verification failed: decrypted copy differs. Nothing was kept.')
        partial.rename(target)
    manifest = {'file': target.name, 'created_at': stamp, 'full_backup': full.name,
                'compact_archive': compact.name if compact else None, 'plain_sha256': plain_hash,
                'encrypted_sha256': sha256(target), 'bytes': target.stat().st_size,
                'cipher': 'openssl aes-256-cbc pbkdf2 600000 iterations'}
    (dest / (name + '.json')).write_text(json.dumps(manifest, indent=1))
    prune(dest, args.keep)
    print(json.dumps({'status': 'ok', **manifest}, indent=1))


if __name__ == '__main__':
    main()
