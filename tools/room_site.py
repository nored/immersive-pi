#!/usr/bin/env python3
"""Check site.json and hand its addresses to the apps and the Pis.

  check    read the file, print what it says, change nothing
  apps     write the control Pi's address into both iPad projects (before building them)
  apply    write the addresses onto the Pis; without --yes it only prints the differences

apply sets control_host on every render Pi and the Node-RED address on the control Pi.
It restarts nothing. The new values are used after the next restart of a Pi.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import getpass
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import site_config                          # noqa: E402

LOCAL = ROOT / 'tools/Site.local.xcconfig'
# Runs on the Pi. nodeadmin is the module behind the Pi's own settings page.
RENDER = '''
import sys
sys.path.insert(0, "/opt/immersive/render-node")
import nodeadmin
want, write = %r, %r
have = nodeadmin.read_bootconfig().get("control_host", "")
if have != want and write:
    nodeadmin.write_bootconfig({"control_host": want})
    assert nodeadmin.read_bootconfig()["control_host"] == want
print(have == want)
'''
CONTROL = '''
import json, os
path, want, write = %r, %r, %r
try:
    have = json.load(open(path))
except (OSError, ValueError):
    have = None
if have != want and write:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w") as f:
        json.dump(want, f, indent=1)
        f.flush(); os.fsync(f.fileno())
    os.replace(path + ".new", path)
print(have == want)
'''


def program(site, name, write):
    if site.role(name) == 'control':
        return CONTROL % (str(site_config.RUNTIME), site.runtime(), write)
    return RENDER % (site.control_host, write)


def apply(site, connect, write):
    """Returns {name: 'already right', 'differs', 'written' or the error of a Pi that cannot be reached}."""
    def one(name):
        try:
            same = connect(site.pis[name]).python(program(site, name, write)).split()[-1] == b'True'
        except Exception as exc:                       # the other Pis still get their values
            return name, f'failed, {exc}'
        return name, 'already right' if same else 'written' if write else 'differs'
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, site.pis))


def apps(site, target=LOCAL):
    target.write_text(f'// Written by tools/room_site.py apps. Private, ignored by git.\nROOM_CONTROL = {site.control_address}:8080\n')
    return target


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--site', type=Path, help='another file than site.json')
    ap.add_argument('--yes', action='store_true', help='apply: write the values')
    ap.add_argument('what', choices=('check', 'apps', 'apply'))
    a = ap.parse_args()
    try:
        site = site_config.load(a.site)
        if a.what == 'check':
            print(f'control Pi {site.control} at {site.control_address}, found by the others as {site.control_host}')
            print(f'{len(site.renderers)} render Pis, Node-RED {site.node_red or "not used"}')
            for what in ('root', 'admin'):
                print(f'{what} password file: {site.password_file(what) or "not set"}')
        elif a.what == 'apps':
            print(f'{apps(site)} written')
        else:
            spec = importlib.util.spec_from_file_location('room_backup', ROOT / 'tools/room-backup/room_backup.py')
            backup = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(backup)
            file = site.password_file('root')
            password = file.read_text().strip() if file else getpass.getpass('Root password of the Pis: ')
            result = apply(site, lambda address: backup.Pi(address, password), a.yes)
            for name, state in result.items():
                print(f'{name}: {state}')
            if 'written' in result.values():
                print('Restart the Pis marked "written" to use the new values.')
            if 'differs' in result.values():
                print('Nothing was changed. Add --yes to write.')
            if any(state.startswith('failed') for state in result.values()):
                raise SystemExit(1)
    except (site_config.SiteError, RuntimeError) as exc:
        raise SystemExit(str(exc))


if __name__ == '__main__':
    main()
