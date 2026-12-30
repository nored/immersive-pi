"""Read USB or paired game controllers straight from the Linux input devices."""
import fcntl
import os
from pathlib import Path
import struct

EVENT = struct.Struct('llHHi')
EV_KEY, EV_ABS = 1, 3
BTN_A, BTN_B, BTN_X, BTN_Y, BTN_LB, BTN_RB, BTN_VIEW, BTN_START = 304, 305, 307, 308, 310, 311, 314, 315
# Early Bluetooth firmware numbers its buttons straight through.
OLD_BLUETOOTH = (0x045e, 0x02e0)
OLD_KEYS = {304: 304, 305: 305, 306: 307, 307: 308, 308: 310, 309: 311, 310: 314, 311: 315}
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_GAS, ABS_BRAKE, ABS_HAT_X, ABS_HAT_Y = 0, 1, 2, 3, 4, 5, 9, 10, 16, 17


def _ioctl(number, size):
    return 2 << 30 | size << 16 | ord('E') << 8 | number


class Pad:
    def __init__(self, path):
        self.path = str(path)
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            keys = bytearray(96)
            fcntl.ioctl(self.fd, _ioctl(0x20 + EV_KEY, len(keys)), keys)
            if not keys[BTN_A // 8] >> BTN_A % 8 & 1:
                raise ValueError('not a game controller')
            name = bytearray(128)
            fcntl.ioctl(self.fd, _ioctl(0x06, len(name)), name)
            self.name = name.split(b'\0')[0].decode(errors='replace')
            ident = bytearray(8)
            fcntl.ioctl(self.fd, _ioctl(0x02, len(ident)), ident)
            _, vendor, product, _ = struct.unpack('HHHH', ident)
            self.keymap = OLD_KEYS if (vendor, product) == OLD_BLUETOOTH else None
            self.ranges = {}
            for axis in (ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_GAS, ABS_BRAKE):
                info = bytearray(24)
                try:
                    fcntl.ioctl(self.fd, _ioctl(0x40 + axis, 24), info)
                    _, low, high = struct.unpack_from('iii', info)
                    if high > low:
                        self.ranges[axis] = (low, high)
                except OSError:
                    pass
            # Over Bluetooth the right trigger is GAS and the right stick is Z and RZ.
            wireless = ABS_GAS in self.ranges
            self.trigger = ABS_GAS if wireless else ABS_RZ
            self.left_trigger = ABS_BRAKE if wireless else ABS_Z
            self.right = (ABS_Z, ABS_RZ) if wireless else (ABS_RX, ABS_RY)
        except Exception:
            os.close(self.fd)
            raise
        self.axes, self.keys = {}, set()

    def event(self, kind, code, value):
        if kind == EV_KEY:
            if self.keymap is not None:
                code = self.keymap.get(code)
            (self.keys.add if value else self.keys.discard)(code)
        elif kind == EV_ABS:
            self.axes[code] = value

    def poll(self):
        """Take in all waiting events; OSError means the controller is gone."""
        while True:
            try:
                data = os.read(self.fd, EVENT.size * 64)
            except BlockingIOError:
                return
            if not data:
                raise OSError('controller disconnected')
            for _, _, kind, code, value in EVENT.iter_unpack(data):
                self.event(kind, code, value)

    def _axis(self, axis, centred):
        if axis not in self.axes or axis not in self.ranges:
            return 0.0
        low, high = self.ranges[axis]
        part = (self.axes[axis] - low) / (high - low)
        return part * 2 - 1 if centred else part

    def state(self):
        x, y = self._axis(ABS_X, True), -self._axis(ABS_Y, True)
        x = self.axes.get(ABS_HAT_X, 0) or x
        y = -self.axes.get(ABS_HAT_Y, 0) or y
        fire = bool(self.keys & {BTN_A, BTN_RB}) or self._axis(self.trigger, False) > .4
        return {'x': x, 'y': y, 'x2': self._axis(self.right[0], True), 'y2': -self._axis(self.right[1], True), 'fire': fire,
                'gas': BTN_A in self.keys, 'brake': BTN_B in self.keys, 'throw': self._axis(self.trigger, False) > .4,
                'drift': bool(self.keys & {BTN_LB, BTN_RB}) or self._axis(self.left_trigger, False) > .4,
                'join': BTN_START in self.keys, 'swap': BTN_Y in self.keys,
                'menu': BTN_VIEW in self.keys, 'language': BTN_X in self.keys}

    def close(self):
        os.close(self.fd)


class Gamepads:
    def __init__(self, directory='/dev/input'):
        self.directory = Path(directory)
        self.pads, self.rejected = {}, {}

    def scan(self):
        for path in sorted(self.directory.glob('event*')):
            key = str(path)
            try:
                stamp = path.stat().st_ctime_ns
                if key in self.pads or self.rejected.get(key) == stamp:
                    continue
                self.pads[key] = Pad(path)
                print(f'[game] controller connected: {self.pads[key].name}')
            except ValueError:
                self.rejected[key] = stamp
            except OSError:
                pass

    def read(self):
        """Current sticks by device, and the devices that have just gone away."""
        states, gone = {}, []
        for key, pad in list(self.pads.items()):
            try:
                pad.poll()
                states[key] = pad.state()
            except OSError:
                print(f'[game] controller disconnected: {pad.name}')
                pad.close()
                del self.pads[key]
                gone.append(key)
        return states, gone

    def close(self):
        for pad in self.pads.values():
            pad.close()
        self.pads.clear()
