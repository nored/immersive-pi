#!/usr/bin/env python3
"""Save everything the Pis of a room hold beyond the SD card image, and put it back.

  save FOLDER            one archive per Pi, plus the calibration on its own
  restore FOLDER NAME    all files of one Pi; it restarts afterwards
  calibration FILE       only the calibration, onto the control Pi
  publish FILE TARGET    the calibration without network details

The addresses & the root password file come from site.json. The archives hold passwords and
keys, so keep the folder private. Films are not part of it.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT)]
from roommodel import CALIBRATION                      # noqa: E402
from shared.calibration import validate_field          # noqa: E402
from shared import site_config                         # noqa: E402

MODEL = 'opt/immersive/control-node/room-model.json'
APPROVED = 'var/lib/immersive/room-model-approved.json'
PATHS = ('opt/immersive', 'var/lib/immersive', 'var/lib/bluetooth', 'boot/immersive.conf', 'boot/config.txt',
         'boot/cmdline.txt', 'root/.ssh/authorized_keys', 'etc/bluetooth', 'etc/modprobe.d/immersive-bluetooth.conf',
         'etc/modules-load.d/immersive-bluetooth.conf', 'etc/default/dropbear', 'etc/systemd/system',
         'usr/lib/systemd/system/bluetooth.service', 'usr/lib/systemd/system/immersive-render.service',
         'usr/bin/immersive-config.sh', 'usr/bin/immersive-role.sh', 'usr/bin/bluetoothctl', 'usr/bin/btmgmt',
         'usr/bin/btmon', 'usr/lib/immersive-bluez', 'usr/libexec/bluetooth',
         'usr/share/dbus-1/system.d/bluetooth.conf', 'usr/lib/firmware/brcm/BCM4345C0.hcd')
# The Pis have only BusyBox tar, so Python packs. Films and the running event log stay out.
PACK = '''
import os, sys, tarfile
def keep(i):
    n = i.name
    if '__pycache__' in n or n.endswith('/events.jsonl'): return None
    if '/media/' in n and not n.endswith('.json'): return None
    return i
os.chdir('/')
with tarfile.open(fileobj=sys.stdout.buffer, mode='w|gz', compresslevel=3) as t:
    for p in %r:
        if os.path.lexists(p): t.add(p, filter=keep)
''' % (PATHS,)
UNPACK = '''
import os, sys, tarfile
os.chdir('/')
with tarfile.open(fileobj=sys.stdin.buffer, mode='r|gz') as t:
    for i in t:
        if i.isdir():
            os.makedirs(i.name, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(i.name), exist_ok=True)
        new = i.name + '.restoring'
        if os.path.lexists(new): os.remove(new)
        if i.issym(): os.symlink(i.linkname, new)
        else:
            with open(new, 'wb') as f:
                source = t.extractfile(i)
                while True:
                    b = source.read(1 << 20)
                    if not b: break
                    f.write(b)
                f.flush(); os.fsync(f.fileno())
            os.chmod(new, i.mode)
        os.replace(new, i.name)
os.sync()
'''


class Pi:
    def __init__(self, address, password):
        self.address, self.password = address, password

    def run(self, command, data=None):
        ssh = ['sshpass', '-e', 'ssh', '-o', 'ConnectTimeout=8', '-o', 'PubkeyAuthentication=no',
               '-o', 'PreferredAuthentications=password', '-o', 'NumberOfPasswordPrompts=1',
               '-o', 'LogLevel=ERROR', f'root@{self.address}', command]
        for attempt in range(8):                       # the Pis turn away some logins at random
            done = subprocess.run(ssh, input=data, capture_output=True, env={**os.environ, 'SSHPASS': self.password})
            slow = done.returncode == 255 and b'timed out' in done.stderr and attempt < 2     # nothing has run yet
            if done.returncode != 5 and not slow and not (done.returncode == 255 and b'denied' in done.stderr):
                break
            time.sleep(1)
        if done.returncode:
            raise RuntimeError(f'{self.address}: {done.stderr.decode(errors="replace").strip()[-400:] or done.returncode}')
        return done.stdout

    def python(self, program, data=None):
        return self.run("python3 -c '" + program.replace("'", "'\\''") + "'", data)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack_names(data):
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as t:
        return [i.name for i in t]


def save(addresses, folder, password):
    folder.mkdir(parents=True, exist_ok=False)
    folder.chmod(0o700)

    def one(item):
        name, address = item
        data = Pi(address, password).python(PACK)
        count = len(pack_names(data))                   # reads the whole archive, so a cut one is noticed
        path = folder / f'{name}.tar.gz'
        path.write_bytes(data)
        path.chmod(0o600)
        return name, digest(data), count, len(data)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(one, addresses.items()))
    for name, _, count, size in results:
        print(f'{name}: {count} files, {size / 1e6:.1f} MB')
        with tarfile.open(folder / f'{name}.tar.gz') as t:
            if APPROVED in t.getnames():               # only the control Pi's model is the room's
                model = t.extractfile(MODEL).read()
                json.loads(model)
                (folder / 'room-model.json').write_bytes(model)
    (folder / 'addresses.json').write_text(json.dumps(addresses, indent=1))
    (folder / 'SHA256SUMS').write_text(''.join(f'{h}  {n}.tar.gz\n' for n, h, _, _ in results))


def restore(folder, name, pi):
    data = (folder / f'{name}.tar.gz').read_bytes()
    known = dict(reversed(line.split()) for line in (folder / 'SHA256SUMS').read_text().splitlines())
    if known[f'{name}.tar.gz'] != digest(data):
        raise SystemExit(f'{name}.tar.gz is damaged')
    pack_names(data)
    pi.run('systemctl stop immersive-control immersive-render')
    pi.python(UNPACK, data)
    pi.run('systemctl daemon-reload; (sleep 1; reboot) >/dev/null 2>&1 &')
    print(f'{name}: restored, the Pi restarts now')


def with_calibration(current, saved):
    """The model in use with every projector's calibration taken from the saved one."""
    for entry in saved['nodes']:
        for field in CALIBRATION:
            validate_field(field, entry.get(field, {}))
    if not current:
        return saved
    known = {n['node']: n for n in current.setdefault('nodes', [])}
    for entry in saved['nodes']:
        if entry['node'] not in known:
            current['nodes'].append(entry)
            continue
        for field in CALIBRATION:
            known[entry['node']][field] = entry.get(field, {})
    return current


def calibration(file, pi):
    saved = json.loads(file.read_text())
    try:
        current = json.loads(pi.run(f'cat /{MODEL}'))
    except (RuntimeError, ValueError):
        current = None
    data = json.dumps(with_calibration(current, saved), indent=1, allow_nan=False).encode()
    put = ''
    stamp = time.strftime('%Y%m%d-%H%M%S')
    for path in (MODEL, APPROVED):
        put += (f'mkdir -p /{os.path.dirname(path)}; [ -f /{path} ] && cp -p /{path} /var/backups/{stamp}-{os.path.basename(path)}; '
                f'cp /tmp/room-restore /{path}.new && chmod {"444" if path == APPROVED else "644"} /{path}.new && mv -f /{path}.new /{path} || exit 1; ')
    pi.run('mkdir -p /var/backups; cat > /tmp/room-restore', data)
    pi.run(put + 'rm /tmp/room-restore; sync; systemctl restart immersive-control')
    if digest(pi.run(f'cat /{APPROVED}')) != digest(data):
        raise SystemExit('The calibration did not arrive')
    print(f'Calibration of {len(saved["nodes"])} projectors restored, earlier files are in /var/backups')


def publish(file, target):
    model = json.loads(file.read_text())
    keep = ('version', 'show', 'media', 'loop', 'canvas', 'power')
    out = {k: model[k] for k in keep if k in model}
    out['nodes'] = [{k: n[k] for k in ('node', 'projector', *CALIBRATION) if k in n} for n in model['nodes']]
    target.write_text(json.dumps(out, indent=1, allow_nan=False) + '\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--password-file', type=Path, help='root password of the Pis; default: the file named in site.json, else a prompt')
    ap.add_argument('--site', type=Path, help='another file than site.json')
    sub = ap.add_subparsers(dest='what', required=True)
    for name, fields in (('save', ('folder',)), ('restore', ('folder', 'name')), ('calibration', ('file',)),
                         ('publish', ('file', 'target'))):
        p = sub.add_parser(name)
        for field in fields:
            p.add_argument(field, type=str if field == 'name' else Path)
    a = ap.parse_args()
    if a.what == 'publish':
        return publish(a.file, a.target)
    try:
        site = site_config.load(a.site)
        file = a.password_file or site.password_file('root')
    except site_config.SiteError as exc:
        raise SystemExit(str(exc))
    if a.what == 'restore' and a.name not in site.pis:
        raise SystemExit(f'site.json has no Pi called {a.name}')
    password = file.read_text().strip() if file else getpass.getpass('Root password of the Pis: ')
    if a.what == 'save':
        save(site.pis, a.folder, password)
    elif a.what == 'restore':
        restore(a.folder, a.name, Pi(site.pis[a.name], password))
    else:
        calibration(a.file, Pi(site.control_address, password))


if __name__ == '__main__':
    main()
