"""Pair Xbox controllers with the control Pi over Bluetooth, without questions.

Pairing is only possible while a window is open. Paired controllers reconnect
by themselves when somebody switches them on. Talks to BlueZ over D-Bus.
"""
import threading
import time

BLUEZ, AGENT_PATH = 'org.bluez', '/immersive/agent'
AGENT = '''<node><interface name="org.bluez.Agent1">
<method name="Release"/><method name="Cancel"/>
<method name="RequestAuthorization"><arg type="o" direction="in"/></method>
<method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
<method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
</interface></node>'''
WINDOW_S, POLL_S, STALE_S, RETRY_S = 180, 1.0, 8, 4


def is_controller(device):
    return str(device.get('Name') or device.get('Alias') or '').lower().startswith('xbox')


class Bluez:
    """The few BlueZ calls needed here; used from one thread only."""
    def __init__(self):
        import gi
        gi.require_version('Gio', '2.0')
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.context = GLib.MainContext.new()
        self.context.push_thread_default()
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        node = Gio.DBusNodeInfo.new_for_xml(AGENT)
        self.bus.register_object(AGENT_PATH, node.interfaces[0], self._agent, None, None)
        self.adapter = next(p for p, i in self.objects().items() if 'org.bluez.Adapter1' in i)
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent', '(os)', (AGENT_PATH, 'NoInputNoOutput'))
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RequestDefaultAgent', '(o)', (AGENT_PATH,))

    def _agent(self, bus, sender, path, interface, method, parameters, invocation):
        if method in ('RequestAuthorization', 'RequestConfirmation', 'AuthorizeService'):
            device = self.objects().get(parameters.unpack()[0], {}).get('org.bluez.Device1', {})
            if not is_controller(device):
                invocation.return_dbus_error('org.bluez.Error.Rejected', 'only game controllers')
                return
        invocation.return_value(None)

    def pump(self):
        while self.context.iteration(False):
            pass

    def call(self, path, interface, method, signature=None, args=(), wait=5):
        """Synchronous for us, while requests to our agent are still answered."""
        done = []
        self.bus.call(BLUEZ, path, interface, method, self.GLib.Variant(signature, args) if signature else None, None,
                      self.Gio.DBusCallFlags.NONE, int(wait * 1000), None, lambda bus, result: done.append(result))
        end = time.monotonic() + wait + 2
        while not done and time.monotonic() < end:
            if not self.context.iteration(False):
                time.sleep(.01)
        if not done:
            raise TimeoutError(f'Bluetooth did not answer {method}')
        return self.bus.call_finish(done[0]).unpack()

    def objects(self):
        return self.call('/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')[0]

    def devices(self):
        return {p: i['org.bluez.Device1'] | {'Battery': i.get('org.bluez.Battery1', {}).get('Percentage')}
                for p, i in self.objects().items() if 'org.bluez.Device1' in i}

    def discover(self, on):
        # Without this the controller would not keep the key for next time.
        self.set(self.adapter, 'org.bluez.Adapter1', 'Pairable', 'b', on)
        if on:
            self.call(self.adapter, 'org.bluez.Adapter1', 'SetDiscoveryFilter', '(a{sv})',
                      ({'Transport': self.GLib.Variant('s', 'auto'), 'DuplicateData': self.GLib.Variant('b', True)},))
        self.call(self.adapter, 'org.bluez.Adapter1', 'StartDiscovery' if on else 'StopDiscovery')

    def pair(self, path):
        self.call(path, 'org.bluez.Device1', 'Pair', wait=30)

    def trust(self, path):
        self.set(path, 'org.bluez.Device1', 'Trusted', 'b', True)

    def set(self, path, interface, name, kind, value):
        self.call(path, 'org.freedesktop.DBus.Properties', 'Set', '(ssv)', (interface, name, self.GLib.Variant(kind, value)))

    def connect(self, path):
        self.call(path, 'org.bluez.Device1', 'Connect', wait=20)

    def remove(self, path):
        self.call(self.adapter, 'org.bluez.Adapter1', 'RemoveDevice', '(o)', (path,))


class BluetoothPads:
    def __init__(self, on_change=lambda status: None, bluez=Bluez):
        self.on_change, self.make = on_change, bluez
        self.until, self.error, self.pads = 0.0, None, []
        self.busy, self.failed_at = False, -60.0       # for the menu on the walls
        self._wake, self._last, self._thread = threading.Event(), None, None
        self._seen, self._retry = {}, {}

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='bluetooth', daemon=True)
            self._thread.start()

    def open(self, seconds=WINDOW_S):
        """Let new controllers in for a while."""
        self.until = time.monotonic() + seconds
        self._wake.set()
        return self.status()

    def close(self):
        self.until = 0.0
        self._wake.set()

    def status(self):
        left = max(0, round(self.until - time.monotonic()))
        return {'pairing': left > 0, 'seconds': left, 'error': self.error, 'controllers': self.pads}

    def _tell(self):
        status = self.status()
        if status != self._last:
            self._last = status
            self.on_change(status)

    def _run(self):
        while True:
            try:
                bluez, searching = self.make(), False
                self.error = None
                while True:
                    want = time.monotonic() < self.until
                    if want != searching:
                        bluez.discover(want)
                        searching = want
                        self._seen.clear()
                    self.step(bluez, searching)
                    bluez.pump()
                    self._tell()
                    self._wake.wait(POLL_S if searching else 5)
                    self._wake.clear()
            except Exception as exc:
                if str(exc) != self.error:
                    print(f'[bluetooth] {exc}')
                self.error, self.pads = str(exc) or type(exc).__name__, []
                self._tell()
                time.sleep(10)

    def step(self, bluez, searching):
        now, pads = time.monotonic(), []
        for path, device in bluez.devices().items():
            if not is_controller(device):
                continue
            if searching and not device.get('Connected') and now >= self._retry.get(path, 0):
                self._retry[path] = now + RETRY_S
                try:
                    self._admit(bluez, path, device, now)
                except Exception as exc:
                    print(f"[bluetooth] {device.get('Address')}: {exc}")
            if device.get('Paired'):
                pads.append({'name': str(device.get('Alias') or device.get('Name')), 'address': str(device.get('Address')),
                             'connected': bool(device.get('Connected')), 'battery': device.get('Battery')})
        self.pads = sorted(pads, key=lambda p: p['address'])

    def _admit(self, bluez, path, device, now):
        if not device.get('Paired'):
            if device.get('RSSI') is None:          # remembered, but not switched on
                return
            print(f"[bluetooth] pairing {device.get('Address')}")
            self.busy = True
            try:
                bluez.pair(path)
                bluez.trust(path)
                bluez.connect(path)
            except Exception:
                self.failed_at = time.monotonic()
                raise
            finally:
                self.busy = False
            print(f"[bluetooth] ready {device.get('Address')}")
        elif device.get('RSSI') is not None:
            # On and in reach, but not coming back: it was used elsewhere and lost our key.
            first = self._seen.setdefault(path, now)
            if now - first > STALE_S:
                self._seen.pop(path)
                bluez.remove(path)
        else:
            self._seen.pop(path, None)
