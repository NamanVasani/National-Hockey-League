"""Install this Mac's NHL server and minute health probe as user launch agents.

--install-system (run with sudo) installs the same jobs as system launch daemons that start at boot,
before login, still running as the invoking user. It verifies the site and rolls back to the login
agents automatically if the website does not come up. --uninstall-system restores the login agents."""
import argparse
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import time
import urllib.request


def documents(project, executable):
    log = project / 'data' / 'operations'
    common = {'WorkingDirectory': str(project), 'RunAtLoad': True,
              'StandardErrorPath': str(log / 'local-service.log'),
              'StandardOutPath': str(log / 'local-service.log'), 'Umask': 0o077}
    jobs = {
        'com.iceedge.nhl': {**common, 'Label': 'com.iceedge.nhl', 'KeepAlive': True, 'ThrottleInterval': 5,
            'ProgramArguments': [str(executable), str(project / 'app.py')]},
        'com.iceedge.nhl.probe': {**common, 'Label': 'com.iceedge.nhl.probe', 'StartInterval': 60,
            'ProgramArguments': [str(executable), str(project / 'operations.py'), 'probe']},
        'com.iceedge.nhl.audit': {**common, 'Label': 'com.iceedge.nhl.audit', 'StartInterval': 60,
            'ProgramArguments': [str(executable), str(project / 'verify_nhl_selected.py')]},
        'com.iceedge.nhl.backup': {**common, 'Label': 'com.iceedge.nhl.backup',
            'RunAtLoad': False,
            'StartCalendarInterval': {'Hour': 4, 'Minute': 30},
            'ProgramArguments': [str(executable), str(project / 'operations.py'), 'scheduled-backup']},
        'com.iceedge.nhl.offsite': {**common, 'Label': 'com.iceedge.nhl.offsite',
            'RunAtLoad': False,
            'StartCalendarInterval': {'Hour': 5, 'Minute': 15},
            'ProgramArguments': [str(executable), str(project / 'deploy' / 'offsite_backup.py'), '--auto', '--keep', '3']},
    }
    if os.getenv('ICEEDGE_KEEP_AWAKE', '0').strip().lower() in ('1', 'true', 'yes', 'on'):
        # Opt-in only: by default the Mac may sleep and catchup.py redoes missed work on wake.
        jobs['com.iceedge.nhl.awake'] = {**common, 'Label': 'com.iceedge.nhl.awake', 'KeepAlive': True,
            'ProgramArguments': ['/usr/bin/caffeinate', '-is']}
    return jobs


def install(project, executable):
    if sys.platform != 'darwin':
        raise RuntimeError('Use the existing systemd units on Linux.')
    agents = Path.home() / 'Library' / 'LaunchAgents'
    agents.mkdir(parents=True, exist_ok=True)
    (project / 'data' / 'operations').mkdir(exist_ok=True, mode=0o700)
    domain = f'gui/{os.getuid()}'
    configs = documents(project, executable)
    for label, document in configs.items():
        path = agents / f'{label}.plist'
        if path.exists() and plistlib.loads(path.read_bytes()).get('WorkingDirectory') != str(project):
            raise RuntimeError(f'{label} belongs to another project; refusing to replace it.')
    # A supervised restart may replace only this project's own port-8000 process.
    listeners = subprocess.run(['lsof', '-t', '-iTCP:8000', '-sTCP:LISTEN'], capture_output=True, text=True)
    owned = []
    for value in set(listeners.stdout.split()):
        pid = int(value)
        command = subprocess.check_output(['ps', '-p', value, '-o', 'command='], text=True).strip()
        cwd = subprocess.check_output(['lsof', '-a', '-p', value, '-d', 'cwd', '-Fn'], text=True)
        if not (command.endswith(' app.py') or command.endswith(str(project / 'app.py'))) or '\nn' + str(project) + '\n' not in cwd:
            raise RuntimeError('Port 8000 belongs to another process; it has been left running.')
        owned.append(pid)
    for label in configs:
        subprocess.run(['launchctl', 'bootout', f'{domain}/{label}'], capture_output=True)
    if 'com.iceedge.nhl.awake' not in configs:
        # Sleep is allowed by default: retire an older always-awake agent if one is installed.
        subprocess.run(['launchctl', 'bootout', f'{domain}/com.iceedge.nhl.awake'], capture_output=True)
        (agents / 'com.iceedge.nhl.awake.plist').unlink(missing_ok=True)
    for pid in owned:
        try:
            os.kill(pid, signal.SIGINT)
        except ProcessLookupError:
            pass
    for _ in range(50):
        if subprocess.run(['lsof', '-t', '-iTCP:8000', '-sTCP:LISTEN'], capture_output=True).returncode != 0:
            break
        time.sleep(.1)
    else:
        raise RuntimeError('NHL server did not release port 8000.')
    for label, document in configs.items():
        path = agents / f'{label}.plist'
        path.write_bytes(plistlib.dumps(document))
        path.chmod(0o600)
        subprocess.run(['launchctl', 'bootstrap', domain, str(path)], check=True)
    return list(configs)


def _healthy(timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(3)
    return False


def _system_paths(configs):
    return {label: Path('/Library/LaunchDaemons') / f'{label}.plist' for label in configs}


def uninstall_system(project, executable, user_id):
    configs = documents(project, executable)
    for label, path in _system_paths(configs).items():
        subprocess.run(['launchctl', 'bootout', f'system/{label}'], capture_output=True)
        if path.exists() and plistlib.loads(path.read_bytes()).get('WorkingDirectory') == str(project):
            path.unlink()
    # Restore the login agents in the user's own session.
    for label in configs:
        agent = Path(f'~{_user_name(user_id)}').expanduser() / 'Library' / 'LaunchAgents' / f'{label}.plist'
        if agent.exists():
            subprocess.run(['launchctl', 'bootstrap', f'gui/{user_id}', str(agent)], capture_output=True)
    return list(configs)


def _user_name(user_id):
    import pwd
    return pwd.getpwuid(user_id).pw_name


def install_system(project, executable):
    if sys.platform != 'darwin':
        raise RuntimeError('Use the existing systemd units on Linux.')
    if os.geteuid() != 0 or not os.environ.get('SUDO_UID'):
        raise RuntimeError('Run with sudo from your own account: sudo .venv/bin/python deploy/local_service.py --install-system')
    user_id, group_id = int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID'])
    name = _user_name(user_id)
    configs = documents(project, executable)
    paths = _system_paths(configs)
    for label, path in paths.items():
        if path.exists() and plistlib.loads(path.read_bytes()).get('WorkingDirectory') != str(project):
            raise RuntimeError(f'{label} belongs to another project; refusing to replace it.')
    # Stop the login agents so the daemon can own port 8000; their plist files stay for rollback.
    for label in configs:
        subprocess.run(['launchctl', 'bootout', f'gui/{user_id}/{label}'], capture_output=True)
    for _ in range(100):
        if subprocess.run(['lsof', '-t', '-iTCP:8000', '-sTCP:LISTEN'], capture_output=True).returncode != 0:
            break
        time.sleep(.1)
    try:
        for label, document in configs.items():
            document = {**document, 'UserName': name, 'GroupName': _group_name(group_id)}
            paths[label].write_bytes(plistlib.dumps(document))
            os.chown(paths[label], 0, 0)
            paths[label].chmod(0o644)
            subprocess.run(['launchctl', 'bootstrap', 'system', str(paths[label])], check=True)
        healthy = _healthy()
    except (OSError, subprocess.CalledProcessError):
        healthy = False
    if not healthy:
        uninstall_system(project, executable, user_id)
        raise RuntimeError('The website did not start as a system service (often macOS privacy blocking '
                           'Desktop access before login). Rolled back to the login agents.')
    return list(configs)


def _group_name(group_id):
    import grp
    return grp.getgrgid(group_id).gr_name


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--install-system', action='store_true')
    parser.add_argument('--uninstall-system', action='store_true')
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    if args.install_system:
        print('Installed system services:', ', '.join(install_system(project, Path(sys.executable))))
    elif args.uninstall_system:
        if os.geteuid() != 0 or not os.environ.get('SUDO_UID'):
            raise SystemExit('Run with sudo.')
        print('Restored login agents:', ', '.join(uninstall_system(project, Path(sys.executable), int(os.environ['SUDO_UID']))))
    elif args.install:
        print('Installed:', ', '.join(install(project, Path(sys.executable))))
    else:
        for label, document in documents(project, Path(sys.executable)).items():
            print(label, plistlib.dumps(document).decode())
