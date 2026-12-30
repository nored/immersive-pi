"""Saving and restoring a Pi, played through on this container's own file system."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT)]
spec = importlib.util.spec_from_file_location('room_backup', ROOT / 'tools/room-backup/room_backup.py')
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
from roommodel import CALIBRATION, RoomModel           # noqa: E402

SAVED = ROOT / 'room/room-model.json'
in_container = pytest.mark.skipif(not Path('/.dockerenv').exists() or os.getuid() != 0, reason='writes to /')


class Here(backup.Pi):
    """Runs the commands in this container; systemctl and reboot are only written down."""
    def __init__(self, tmp):
        self.address = 'here'
        self.log = tmp / 'log'
        self.bin = tmp / 'bin'
        self.bin.mkdir()
        for name in ('systemctl', 'reboot'):
            (self.bin / name).write_text(f'#!/bin/sh\necho {name} "$@" >> {self.log}\n')
            (self.bin / name).chmod(0o755)

    def run(self, command, data=None):
        done = subprocess.run(['bash', '-c', command], input=data, capture_output=True,
                              env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'})
        if done.returncode:
            raise RuntimeError(done.stderr.decode())
        return done.stdout


@pytest.fixture
def pi(tmp_path):
    here = Here(tmp_path)
    yield here
    subprocess.run('rm -rf /opt/immersive /var/lib/immersive /boot/immersive.conf /var/backups/*room-model*', shell=True, check=True)


def test_saved_room_is_complete_and_valid():
    model = json.loads(SAVED.read_text())
    assert len(model['nodes']) == 12
    for node in model['nodes']:
        assert set(CALIBRATION) <= set(node)
        for field in CALIBRATION:
            backup.validate_field(field, node[field])


def test_saved_room_holds_no_network_details():
    text = SAVED.read_text()
    model = json.loads(text)
    assert 'room_devices' not in model
    assert all('net' not in n for n in model['nodes'])
    assert '192.168.' not in text and '10.0.' not in ''.join(k for k in model)


def test_calibration_keeps_everything_else_of_the_room():
    saved = json.loads(SAVED.read_text())
    current = copy.deepcopy(saved)
    current['show'] = 'tonight'
    current['nodes'][3]['net'] = {'mac': 'aa'}
    current['nodes'][3]['mesh'] = {}
    current['nodes'].pop(7)
    result = backup.with_calibration(current, copy.deepcopy(saved))
    assert result['show'] == 'tonight'
    by_name = {n['node']: n for n in result['nodes']}
    assert by_name[saved['nodes'][3]['node']]['net'] == {'mac': 'aa'}
    for node in saved['nodes']:
        assert all(by_name[node['node']][f] == node[f] for f in CALIBRATION)


@in_container
@pytest.mark.parametrize('damage', [None, '{"nodes": [', 'missing'])
def test_calibration_comes_back_whatever_happened(pi, damage, monkeypatch):
    monkeypatch.setenv('IMMERSIVE_STATE_DIR', '/var/lib/immersive')
    path = Path('/') / backup.MODEL
    path.parent.mkdir(parents=True)
    if damage != 'missing':
        path.write_text(damage or '{"version": 3, "show": "x", "media": "", "loop": true, "nodes": []}')
    backup.calibration(SAVED, pi)
    room = RoomModel(path)
    saved = {n['node']: n for n in json.loads(SAVED.read_text())['nodes']}
    assert sorted(room.nodes()) == sorted(saved)
    assert all(room.entry_for(n)[f] == saved[n][f] for n in saved for f in CALIBRATION)
    assert room.approved_path.read_bytes() == path.read_bytes()
    assert 'restart immersive-control' in pi.log.read_text()
    if damage != 'missing':
        assert list(Path('/var/backups').glob('*-room-model.json'))


@in_container
def test_a_whole_pi_comes_back(pi, tmp_path):
    files = {'opt/immersive/control-node/room-model.json': '{"nodes": []}', 'opt/immersive/shared/a.py': 'x = 1',
             'opt/immersive/control-node/media/film.immersive.json': '{}', 'var/lib/immersive/leaderboard-kart.json': '[1]',
             'boot/immersive.conf': 'role=control'}
    left_out = {'opt/immersive/control-node/media/film.mp4': 'big', 'var/lib/immersive/events.jsonl': '{}',
                'opt/immersive/shared/__pycache__/a.pyc': 'y'}
    for name, text in {**files, **left_out}.items():
        p = Path('/') / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    os.symlink('a.py', '/opt/immersive/shared/link.py')
    os.chmod('/var/lib/immersive/leaderboard-kart.json', 0o600)
    data = pi.python(backup.PACK)
    names = backup.pack_names(data)
    assert set(files) <= set(names) and not set(left_out) & set(names)
    folder = tmp_path / 'folder'
    folder.mkdir()
    (folder / 'control.tar.gz').write_bytes(data)
    (folder / 'SHA256SUMS').write_text(f'{backup.digest(data)}  control.tar.gz\n')
    subprocess.run('rm -rf /opt/immersive /var/lib/immersive; echo broken > /boot/immersive.conf', shell=True, check=True)
    backup.restore(folder, 'control', pi)
    assert all((Path('/') / n).read_text() == t for n, t in files.items())
    assert os.readlink('/opt/immersive/shared/link.py') == 'a.py'
    assert os.stat('/var/lib/immersive/leaderboard-kart.json').st_mode & 0o777 == 0o600
    (folder / 'control.tar.gz').write_bytes(data[:-20])
    with pytest.raises(SystemExit):
        backup.restore(folder, 'control', pi)


def test_a_login_is_tried_again_after_a_timeout_but_a_dead_pi_ends_it(monkeypatch):
    calls = []

    def ssh(answers):
        def run(*_, **__):
            calls.append(1)
            code, error = answers.pop(0)
            return subprocess.CompletedProcess([], code, b'done', error)
        return run
    timeout = (255, b'port 22: Operation timed out')
    monkeypatch.setattr(backup.time, 'sleep', lambda s: None)
    monkeypatch.setattr(backup.subprocess, 'run', ssh([timeout, (5, b''), (0, b'')]))
    assert backup.Pi('pi', 'x').run('true') == b'done' and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(backup.subprocess, 'run', ssh([timeout] * 9))
    with pytest.raises(RuntimeError, match='timed out'):
        backup.Pi('pi', 'x').run('true')
    assert len(calls) == 3
