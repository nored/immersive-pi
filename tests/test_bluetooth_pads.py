"""Unattended pairing: only Xbox controllers, only while the window is open."""
import time

import pytest

import bluetooth_pads as module
from bluetooth_pads import BluetoothPads


class Fake:
    def __init__(self, **devices):
        self.found, self.log = devices, []

    def devices(self):
        return {k: dict(v) for k, v in self.found.items()}

    def pair(self, path):
        self.log.append(('pair', path)); self.found[path]['Paired'] = True

    def trust(self, path):
        self.log.append(('trust', path))

    def connect(self, path):
        self.log.append(('connect', path)); self.found[path]['Connected'] = True

    def remove(self, path):
        self.log.append(('remove', path)); del self.found[path]


def pad(**more):
    return {'Name': 'Xbox Wireless Controller', 'Alias': 'Xbox Wireless Controller', 'Address': 'AA:BB', 'RSSI': -50, **more}


def test_new_controller_is_paired_trusted_and_connected():
    bluez = Fake(a=pad(), phone={'Name': 'iPhone', 'RSSI': -40, 'Address': 'CC'})
    pads = BluetoothPads()
    pads.step(bluez, True)
    assert bluez.log == [('pair', 'a'), ('trust', 'a'), ('connect', 'a')]
    pads.step(bluez, True)
    assert pads.status()['controllers'] == [{'name': 'Xbox Wireless Controller', 'address': 'AA:BB', 'connected': True, 'battery': None}]


def test_nothing_is_paired_while_the_window_is_closed():
    bluez = Fake(a=pad())
    BluetoothPads().step(bluez, False)
    assert bluez.log == []


def test_controller_that_lost_our_key_is_paired_again(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    bluez, pads = Fake(a=pad(Paired=True)), BluetoothPads()
    for _ in range(4):
        pads.step(bluez, True); clock[0] += 5
    assert bluez.log == [('remove', 'a')]
    bluez.found['a'] = pad()
    pads.step(bluez, True)
    assert bluez.log[1:] == [('pair', 'a'), ('trust', 'a'), ('connect', 'a')]


def test_switched_off_controller_keeps_its_pairing(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    bluez, pads = Fake(a={**pad(Paired=True), 'RSSI': None}), BluetoothPads()
    for _ in range(20):
        pads.step(bluez, True); clock[0] += 5
    assert bluez.log == []


def test_one_failing_controller_does_not_stop_the_next(capsys):
    bluez = Fake(a=pad(), b=pad(Address='BB'))
    good = bluez.pair
    bluez.pair = lambda p: (_ for _ in ()).throw(RuntimeError('refused')) if p == 'a' else good(p)
    BluetoothPads().step(bluez, True)
    assert ('connect', 'b') in bluez.log and 'refused' in capsys.readouterr().out


def test_missing_bluetooth_is_reported_and_does_not_crash():
    changes = []

    def broken():
        raise RuntimeError('no adapter')
    pads = BluetoothPads(changes.append, broken)
    pads.start()
    for _ in range(50):
        if changes:
            break
        time.sleep(.02)
    assert changes[0]['error'] == 'no adapter' and pads.open(5)['pairing']
