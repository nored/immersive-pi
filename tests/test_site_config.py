"""One private file holds every address; the tools and the Pis take them from there."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT)]
from room_devices import RoomDevices                   # noqa: E402
from shared import site_config                         # noqa: E402

spec = importlib.util.spec_from_file_location('site_tool', ROOT / 'tools/room_site.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
EXAMPLE = json.loads((ROOT / 'site.example.json').read_text())


def test_the_example_is_valid_and_the_real_file_stays_private():
    site = site_config.Site(EXAMPLE)
    assert site.control_address == '192.0.2.10' and site.control_host == 'room-control.local'
    assert list(site.renderers) == ['room-slave-1', 'room-slave-2']
    ignored = (ROOT / '.gitignore').read_text().splitlines()
    assert '/site.json' in ignored and '/tools/Site.local.xcconfig' in ignored


@pytest.mark.parametrize('change, words', [
    ({'control': 'other'}, 'must be one of the names'),
    ({'pis': {'room-control': 'http://192.0.2.10'}}, 'without http'),
    ({'pis': {'room-control': '192.0.2.10', 'b': '192.0.2.10'}}, 'same address'),
    ({'node_red': '192.0.2.20:1880'}, 'must look like'),
    ({'node_red_room': 'a/b'}, 'letters, digits'),
    ({'nodered': 'x'}, 'unknown entries')])
def test_mistakes_are_named(tmp_path, change, words):
    path = tmp_path / 'site.json'
    path.write_text(json.dumps({**EXAMPLE, **change}))
    with pytest.raises(site_config.SiteError, match=words):
        site_config.load(path)


def test_password_files_are_found_next_to_the_file(tmp_path):
    (tmp_path / 'secret').write_text('x')
    path = tmp_path / 'site.json'
    path.write_text(json.dumps({**EXAMPLE, 'root_password_file': 'secret', 'admin_password_file': 'gone'}))
    site = site_config.load(path)
    assert site.password_file('root') == tmp_path / 'secret'
    with pytest.raises(site_config.SiteError, match='does not exist'):
        site.password_file('admin')


def test_the_control_pi_prefers_the_site_file_and_works_without_it(tmp_path):
    model = {'base_url': 'http://old', 'ready_timeout_s': 180}
    path = tmp_path / 'site.json'
    assert site_config.room_devices(model, path) == model
    path.write_text(json.dumps(site_config.Site(EXAMPLE).runtime()))
    devices = RoomDevices(site_config.room_devices(model, path))
    assert (devices.base, devices.room, devices.config['ready_timeout_s']) == ('http://192.0.2.20:1880', 'room', 180)
    path.write_text('{broken')
    assert site_config.room_devices(model, path) == model
    assert model == {'base_url': 'http://old', 'ready_timeout_s': 180}


class Here:
    """Runs the program meant for a Pi in this process's place, with its paths moved to a test folder."""
    def __init__(self, address, folder):
        self.folder = folder / address
        (self.folder / 'boot').mkdir(parents=True, exist_ok=True)

    def python(self, program):
        program = program.replace('/opt/immersive/render-node', str(ROOT / 'render-node')).replace(
            'import nodeadmin\n', f'import nodeadmin\nnodeadmin.BOOT_CONF_PATHS = [{str(self.folder / "boot/immersive.conf")!r}] * 2\n')
        program = program.replace(str(site_config.RUNTIME), str(self.folder / 'state/site.json'))
        return subprocess.run([sys.executable, '-c', program], capture_output=True, check=True).stdout


def test_apply_shows_differences_first_and_keeps_all_other_settings(tmp_path):
    site = site_config.Site(EXAMPLE)
    connect = lambda address: Here(address, tmp_path)   # noqa: E731
    conf = tmp_path / '192.0.2.11/boot/immersive.conf'
    connect('192.0.2.11')
    conf.write_text('role=render\nnode=room-slave-1\ncontrol_host=old.local\ndisplay_mode=1280x800@60\n')
    before = conf.read_text()
    assert set(tool.apply(site, connect, False).values()) == {'differs'}
    assert conf.read_text() == before and not (tmp_path / '192.0.2.10/state').exists()
    tool.apply(site, connect, True)
    lines = conf.read_text().splitlines()
    assert sorted(lines) == ['control_host=room-control.local', 'display_mode=1280x800@60', 'node=room-slave-1', 'role=render']
    assert json.loads((tmp_path / '192.0.2.10/state/site.json').read_text()) == {'node_red': 'http://192.0.2.20:1880', 'node_red_room': 'room'}
    assert set(tool.apply(site, connect, False).values()) == {'already right'}

    def one_is_off(address):
        if address == '192.0.2.12':
            raise RuntimeError('timed out')
        return connect(address)
    result = tool.apply(site, one_is_off, False)
    assert result.pop('room-slave-2') == 'failed, timed out' and set(result.values()) == {'already right'}


def test_the_apps_get_the_address(tmp_path):
    tool.apps(site_config.Site(EXAMPLE), tmp_path / 'x')
    assert 'ROOM_CONTROL = 192.0.2.10:8080' in (tmp_path / 'x').read_text()


@pytest.mark.parametrize('script', ['tools/rollout_runtime.py', 'tools/room-backup/room_backup.py', 'tools/fleet.py', 'tools/room_site.py'])
def test_tools_explain_a_missing_file(tmp_path, script):
    extra = {'tools/room-backup/room_backup.py': ['save', str(tmp_path / 'b')], 'tools/fleet.py': ['--command', 'true'], 'tools/room_site.py': ['check']}
    done = subprocess.run([sys.executable, str(ROOT / script), '--site', str(tmp_path / 'none.json'), *extra.get(script, [])], capture_output=True, text=True)
    assert done.returncode and 'Copy site.example.json' in done.stderr
