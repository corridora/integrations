#!/usr/bin/env python3
"""Unprivileged-container service-control stand-in; actual apps/Collector run.

This deliberately does not claim to test a live systemd PID 1. Native systemd
unit parsing and native Apache/FPM configuration validation are checked separately.
"""
import json
import os
from pathlib import Path
import pwd
import shlex
import signal
import subprocess
import sys
import time

STATE = Path('/fixtures/services.json')
units = json.loads(Path('/fixtures/units.json').read_text())
state = json.loads(STATE.read_text()) if STATE.exists() else {}
command = sys.argv[1]
unit = next((v for v in sys.argv[2:] if v.endswith('.service')), '')


def active(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().split()[2] != 'Z'
    except OSError:
        return False


def definition():
    if unit in units:
        return units[unit]
    path = Path('/etc/systemd/system') / unit
    if path.is_file():
        fields = dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)
        return {'cmd': shlex.split(fields['ExecStart']), 'user': fields.get('User', 'root'), 'cwd': '/'}
    return None


def stop():
    pid = state.get(unit, 0)
    if active(pid):
        os.killpg(pid, signal.SIGTERM)
        until = time.monotonic() + 15
        while active(pid) and time.monotonic() < until:
            time.sleep(.1)
        if active(pid):
            os.killpg(pid, signal.SIGKILL)
    state[unit] = 0


def start():
    item = definition()
    if item is None:
        raise SystemExit(1)
    env = {**os.environ, **item.get('env', {})}
    remove = []
    for path in sorted((Path('/etc/systemd/system') / (unit + '.d')).glob('*.conf')):
        for line in path.read_text().splitlines():
            if line.startswith('EnvironmentFile='):
                for setting in Path(line.split('=', 1)[1]).read_text().splitlines():
                    key, value = setting.split('=', 1)
                    env[key] = json.loads(value)
            if line.startswith('UnsetEnvironment='):
                remove.extend(line.split('=', 1)[1].split())
    for key in remove:
        env.pop(key, None)
    account = pwd.getpwnam(item.get('user', 'root'))
    with (Path('/fixtures') / (unit + '.log')).open('a') as output:
        process = subprocess.Popen(item['cmd'], cwd=item.get('cwd', '/'), env=env,
                                   user=account.pw_uid, group=account.pw_gid, extra_groups=[],
                                   stdout=output, stderr=output, start_new_session=True)
    state[unit] = process.pid


if command == 'show':
    item = definition()
    print('LoadState=' + ('loaded' if item else 'not-found'))
    print('MainPID=' + str(state.get(unit, 0)))
    print('ExecStart=' + (' '.join(item['cmd']) if item else ''))
    print('User=' + (item.get('user', 'root') if item else ''))
    print('Group=' + (item.get('user', 'root') if item else ''))
elif command == 'is-active':
    raise SystemExit(0 if active(state.get(unit, 0)) else 3)
elif command == 'restart':
    stop()
    start()
elif command == 'enable' and '--now' in sys.argv:
    if not active(state.get(unit, 0)):
        start()
elif command in ('stop', 'disable'):
    stop()
elif command != 'daemon-reload':
    raise SystemExit('Unsupported fixture systemctl command')
STATE.write_text(json.dumps(state))
