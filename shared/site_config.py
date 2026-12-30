"""The addresses of one room, read from a single private file.

On a computer this is site.json in the project folder (copy site.example.json). The
control Pi keeps the part it needs in RUNTIME; tools/room_site.py apply puts it there.
"""
import json
import os
from pathlib import Path
import re
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path('/var/lib/immersive/site.json')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]*')
HOST = re.compile(r'[A-Za-z0-9][A-Za-z0-9.-]*')
FIELDS = {'control', 'control_host', 'pis', 'node_red', 'node_red_room', 'root_password_file', 'admin_password_file'}


class SiteError(ValueError):
    pass


class Site:
    def __init__(self, data, folder=ROOT):
        self.folder = Path(folder)
        unknown = set(data) - FIELDS
        if unknown:
            raise SiteError(f'unknown entries: {", ".join(sorted(unknown))}')
        self.pis = data.get('pis') or {}
        self.control = data.get('control', '')
        if self.control not in self.pis:
            raise SiteError('"control" must be one of the names in "pis"')
        for name, address in self.pis.items():
            if not NAME.fullmatch(name) or not isinstance(address, str) or not HOST.fullmatch(address):
                raise SiteError(f'"{name}" needs an address without http:// and without a port')
        if len(set(self.pis.values())) != len(self.pis):
            raise SiteError('two Pis have the same address')
        self.control_host = data.get('control_host') or f'{self.control}.local'
        if not HOST.fullmatch(self.control_host):
            raise SiteError('"control_host" must be a host name or an address')
        self.node_red = (data.get('node_red') or '').rstrip('/')
        if self.node_red and (urlparse(self.node_red).scheme not in ('http', 'https') or not urlparse(self.node_red).hostname):
            raise SiteError('"node_red" must look like http://host:1880')
        self.node_red_room = data.get('node_red_room') or ''
        if self.node_red_room and not NAME.fullmatch(self.node_red_room):
            raise SiteError('"node_red_room" may hold letters, digits and hyphens')
        self._files = {what: data.get(f'{what}_password_file') for what in ('root', 'admin')}

    @property
    def renderers(self):
        return {name: address for name, address in self.pis.items() if name != self.control}

    @property
    def control_address(self):
        return self.pis[self.control]

    def role(self, name):
        return 'control' if name == self.control else 'render'

    def password_file(self, what):
        """Path of the file with the 'root' or 'admin' password, relative to site.json; None if not set."""
        if not self._files[what]:
            return None
        path = self.folder / Path(self._files[what]).expanduser()
        if not path.is_file():
            raise SiteError(f'{path} does not exist')
        return path

    def runtime(self):
        """What the control Pi has to know: no passwords and no addresses of other Pis."""
        return {k: v for k, v in (('node_red', self.node_red), ('node_red_room', self.node_red_room)) if v}


def load(path=None):
    path = Path(path or os.environ.get('IMMERSIVE_SITE') or ROOT / 'site.json')
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        raise SiteError(f'{path} is missing. Copy site.example.json to site.json and fill it in.') from None
    except ValueError as exc:
        raise SiteError(f'{path} is not valid JSON: {exc}') from None
    try:
        return Site(data, path.resolve().parent)
    except SiteError as exc:
        raise SiteError(f'{path}: {exc}') from None


def room_devices(model_block, path=RUNTIME):
    """The Node-RED settings of the control Pi: the site file wins over the room model."""
    block = dict(model_block or {})
    try:
        site = json.loads(Path(path).read_text())
        for key, field in (('node_red', 'base_url'), ('node_red_room', 'room')):
            if site.get(key):
                block[field] = site[key]
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError) as exc:
        print(f'[control] {path} ignored: {exc}')
    return block
