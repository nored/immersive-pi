"""The room check against simulated projectors speaking the real protocol over TCP."""
import asyncio
import json
import socketserver
import threading
import time

import pytest

import projector_link
from controller import Controller
from room_gate import RoomGate
from roommodel import RoomModel

@pytest.fixture
def projector():
    """One ESC/VP.net server; tests change its answer."""
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            assert self.request.recv(64) == projector_link.HELLO
            self.request.sendall(b'ESC/VP.net\x10\x03\x00\x00' + bytes([server.status]) + b'\x00')
            if server.status == 0x20:
                assert self.request.recv(64) == b'ASPECT?\r'
                self.request.sendall(b'IMEVENT=0001 03 00000004 00000000 T1 F1\r:')
                time.sleep(.02)
                self.request.sendall(server.answer)
    server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    server.status, server.answer = 0x20, b'ASPECT=00 30\r:'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize('answer,expected', [
    (b'ASPECT=00 30\r:', 'ok'), (b'ASPECT=10 30\r:', 'ok'), (b'ASPECT=30 30\r:', 'missing'),
    (b'ASPECT=20\r:', 'unverifiable'), (b'ERR\r:', 'unverifiable'), (b'', 'unknown')])
def test_power_is_not_mistaken_for_a_picture(projector, monkeypatch, answer, expected):
    projector.answer = answer
    real = projector_link.aspect
    monkeypatch.setattr(projector_link, 'aspect', lambda host: real(host, 2, projector.server_address[1]))
    assert projector_link.picture('127.0.0.1')['signal'] == expected
    projector.status = 0x53
    assert projector_link.picture('127.0.0.1')['signal'] == 'unknown'


class Room:
    """Node-RED, twelve Pis and twelve projectors with an HDMI fault model."""
    def __init__(self, tmp_path):
        media = tmp_path / 'media'
        media.mkdir()
        (media / 'test.mp4').touch()
        model = RoomModel(tmp_path / 'room.json')
        for n in range(1, 13):
            model.ensure_node(f'room-slave-{n}')
        model.model['room_devices'] = {'base_url': 'http://fake', 'ready_timeout_s': 5}
        self.ctl = Controller(model, 0, 0, 0, media)
        self.power = {n: 'aus' for n in range(1, 14)}
        self.signal = {n: 'ok' for n in range(1, 13)}
        self.dead = set()
        self.calls, self.sent, self.web = [], [], []
        self.cured_by = {}
        self.ctl.devices._request = self.request
        self.ctl._broadcast_web = self.to_web
        self.ctl.gate = gate = RoomGate(self.ctl, self.picture)
        gate.tick_s = .01
        gate.cooldown_s, gate.patience_s = 0, .04
        gate.power_timeout_s = gate.node_timeout_s = 1
        for n in range(1, 13):
            node = f'room-slave-{n}'
            self.ctl.nodes[node] = Pi(self, n, node)
            self.ctl.node_info[node] = {'protocol': 2, 'capabilities': ['room_gate_v1']}
            self.ctl.heartbeats[node] = {}

    async def request(self, path, method='GET'):
        if method == 'POST':
            command = path.replace('/projector/dortmund/', '').replace('/dortmund', '').strip('/')
            self.calls.append(command)
            target, action = command.rsplit('/', 1)
            if target == 'panorama':
                self.power.update({n: 'an' if action == 'on' else 'aus' for n in range(1, 13) if n not in self.dead})
            elif target.startswith('beamer/'):
                n = int(target[7:])
                self.power[n] = 'an' if action == 'on' else 'aus'
                if action == 'on' and self.cured_by.get(n) == 'restart':
                    self.signal[n] = 'ok'
            return None
        return {'beamer': [{'nr': n, 'name': f'B{n}', 'ip': str(n), 'ist': state,
                            'antwortet': True, 'fehler': ''} for n, state in self.power.items()]}

    def picture(self, host):
        return {'signal': self.signal[int(host)], 'detail': self.signal[int(host)]}

    async def to_web(self, message):
        self.web.append(json.loads(json.dumps(message)))

    async def until(self, predicate, seconds=5):
        end = time.monotonic() + seconds
        while not predicate():
            assert time.monotonic() < end, self.ctl.gate.snapshot()
            await asyncio.sleep(.005)

    def status(self, n):
        return self.ctl.gate.projectors.get(n, {}).get('status')


class Pi:
    def __init__(self, room, number, node):
        self.room, self.number, self.node = room, number, node

    async def send(self, data):
        message = json.loads(data)
        self.room.sent.append((self.number, message))
        if message['cmd'] == 'hdmi_reset':
            self.room.calls.append(f'hdmi/{self.number}')
        if message['cmd'] == 'check_picture':
            self.room.ctl.heartbeats[self.node]['check_picture'] = message['number']
        if message['cmd'] == 'hdmi_reset':
            if self.room.cured_by.get(self.number) == 'hdmi':
                self.room.signal[self.number] = 'ok'
            await self.room.ctl._on_node_msg(self.node, json.dumps({'type': 'hdmi_reset_done', 'error': None}))


def run(test, tmp_path):
    async def body():
        await asyncio.wait_for(test(Room(tmp_path)), 20)
    asyncio.run(body())


def test_healthy_room_needs_confirmation_and_closes_curtains_twice(tmp_path):
    async def test(room):
        gate = room.ctl.gate
        start = asyncio.create_task(gate.run(staff=True))
        await room.until(lambda: gate.snapshot()['can_confirm'])
        assert room.calls[:2] == ['curtain/1/zu', 'curtain/2/zu']
        assert {room.status(n) for n in range(1, 13)} == {'ok'}
        assert {n for n, m in room.sent if m == {'cmd': 'check_picture', 'number': n}} == set(range(1, 13))
        assert not start.done() and not gate.passed
        await gate.action({'action': 'confirm'})
        await start
        assert gate.passed and room.calls[-2:] == ['curtain/1/zu', 'curtain/2/zu']
        assert all(hb['check_picture'] is None for hb in room.ctl.heartbeats.values())
        # A second show in the same confirmed room only closes the curtains.
        room.calls.clear()
        await gate.run()
        assert room.calls == ['curtain/1/zu', 'curtain/2/zu']
    run(test, tmp_path)


@pytest.mark.parametrize('cure,restarts', [('hdmi', 0), ('restart', 1)])
@pytest.mark.parametrize('n', range(1, 13))
def test_missing_picture_is_repaired_the_same_way_for_every_projector(tmp_path, cure, restarts, n):
    async def test(room):
        room.power.update({k: 'an' for k in range(1, 13)})  # already on: no preventive reset
        room.signal[n], room.cured_by[n] = 'missing', cure
        start = asyncio.create_task(room.ctl.gate.run(staff=True))
        await room.until(lambda: room.status(n) == 'repairing')
        with pytest.raises(ValueError, match=f'projector {n} '):
            await room.ctl.gate.action({'action': 'confirm'})
        await room.until(lambda: room.status(n) == 'ok')
        assert room.calls.count(f'beamer/{n}/off') == room.calls.count(f'beamer/{n}/on') == restarts
        assert not any(c.startswith('beamer/') and not c.startswith(f'beamer/{n}/') for c in room.calls)
        assert [k for k, m in room.sent if m['cmd'] == 'hdmi_reset'] == [n]
        await room.until(lambda: room.ctl.gate.snapshot()['can_confirm'])
        await room.ctl.gate.action({'action': 'confirm'})
        await start
    run(test, tmp_path)


def test_unrepairable_projector_stops_after_two_attempts_and_blocks(tmp_path):
    async def test(room):
        room.signal[2] = 'missing'
        start = asyncio.create_task(room.ctl.gate.run(staff=True))
        await room.until(lambda: room.status(2) == 'failed')
        await asyncio.sleep(.1)
        assert room.calls.count('beamer/2/off') == 2
        assert 'front wall, middle' in room.ctl.gate.message and 'cable' in room.ctl.gate.message
        with pytest.raises(ValueError):
            await room.ctl.gate.action({'action': 'confirm'})
        start.cancel()
        with pytest.raises(asyncio.CancelledError):
            await start
        assert room.ctl.gate.state == 'failed'
    run(test, tmp_path)


def test_operator_can_repair_any_projector(tmp_path):
    async def test(room):
        gate = room.ctl.gate
        start = asyncio.create_task(gate.run(staff=True))
        await room.until(lambda: gate.snapshot()['can_confirm'])
        await gate.action({'action': 'repair', 'projector': 4})
        await room.until(lambda: room.status(4) == 'repairing')
        assert not gate.snapshot()['can_confirm']
        await room.until(lambda: gate.snapshot()['can_confirm'])
        assert room.calls.count('beamer/4/off') == 1 and room.calls.count('beamer/4/on') == 1
        assert room.ctl.heartbeats['room-slave-4']['check_picture'] == 4
        await gate.action({'action': 'confirm'})
        await start
    run(test, tmp_path)


def test_abandoned_staff_check_times_out(tmp_path):
    async def test(room):
        room.ctl.gate.confirm_timeout_s = .1
        with pytest.raises(RuntimeError, match='not confirmed'):
            await room.ctl.gate.run(staff=True)
        with pytest.raises(RuntimeError, match='room check'):
            await room.ctl.cmd_play()
    run(test, tmp_path)


def test_offline_or_outdated_pi_is_named(tmp_path):
    async def test(room):
        room.ctl.node_info['room-slave-6']['capabilities'] = []
        with pytest.raises(RuntimeError, match='room-slave-6'):
            await room.ctl.gate.run(staff=True)
        room.ctl.gate.node_timeout_s = .05
        del room.ctl.nodes['room-slave-10']
        with pytest.raises(RuntimeError, match='left wall, left'):
            await room.ctl.gate.run(staff=True)
    run(test, tmp_path)


def test_curtains_do_not_open_during_check_and_opening_revokes_it(tmp_path):
    async def test(room):
        ctl, gate = room.ctl, room.ctl.gate
        play = asyncio.create_task(ctl._check_request())
        await room.until(lambda: gate.snapshot()['can_confirm'])
        opening = json.dumps({'cmd': 'room_device', 'target': 'curtain/1', 'action': 'auf'})
        # The check holds the room lock; the operator's connection must not hang.
        await asyncio.wait_for(ctl._on_web_msg(opening), 1)
        assert 'curtain/1/auf' not in room.calls
        assert any(m['type'] == 'error' and 'Curtains stay closed' in m['message'] for m in room.web)
        await asyncio.wait_for(ctl._on_web_msg('{"cmd":"room_gate","action":"confirm"}'), 1)
        await room.until(lambda: gate.passed)
        await play
        await ctl._on_web_msg(opening)
        assert 'curtain/1/auf' in room.calls and not gate.passed
    run(test, tmp_path)


def test_stop_cancels_check_and_running_repair(tmp_path):
    async def test(room):
        gate = room.ctl.gate
        gate.cooldown_s = 60
        room.signal[3] = 'missing'
        play = asyncio.create_task(room.ctl.cmd_play_media('test.mp4'))
        await room.until(lambda: room.power[3] == 'aus' and room.status(3) == 'repairing')
        await room.ctl.cmd_stop()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(play, 2)
        await asyncio.sleep(.05)
        assert room.calls.count('beamer/3/on') == 0 and not gate._repairs
    run(test, tmp_path)


def test_lost_picture_during_a_show_is_reported_but_does_not_stop_it(tmp_path):
    async def test(room):
        gate = room.ctl.gate
        await room.ctl.devices.command('panorama', 'on')
        await room.ctl.devices.refresh()
        gate.state = 'passed'
        room.ctl.show['playing'] = True
        room.signal[9] = 'missing'
        await gate.supervise()
        assert gate.passed           # one bad answer is not a fault
        await gate.supervise()
        assert not gate.passed and room.ctl.show['playing']
        assert 'back wall, right' in gate.message
    run(test, tmp_path)


def test_guest_start_needs_nobody_and_shows_no_numbers(tmp_path):
    async def test(room):
        await room.ctl.gate.run()
        assert room.ctl.gate.passed and room.ctl.gate.faults == []
        assert room.calls[:2] == room.calls[-2:] == ['curtain/1/zu', 'curtain/2/zu']
        assert not [m for _, m in room.sent if m['cmd'] == 'check_picture']
    run(test, tmp_path)


def test_guest_start_repairs_silently(tmp_path):
    async def test(room):
        room.signal[8], room.cured_by[8] = 'missing', 'restart'
        await room.ctl.gate.run()
        assert room.ctl.gate.faults == [] and room.calls.count('beamer/8/on') == 1
    run(test, tmp_path)


@pytest.mark.parametrize('n', range(1, 13))
def test_plain_projectors_on_also_repairs_a_missing_picture(tmp_path, n):
    async def test(room):
        room.signal[n], room.cured_by[n] = 'missing', 'restart'
        await room.ctl._on_web_msg('{"cmd":"room_device","target":"panorama","action":"on"}')
        await room.until(lambda: room.ctl.gate.state == 'passed')
        assert room.signal[n] == 'ok' and not room.ctl.gate.faults
        assert 'curtain/1/zu' in room.calls and 'curtain/2/zu' in room.calls
    run(test, tmp_path)


def test_silent_projector_is_repaired_like_one_without_a_picture(tmp_path):
    async def test(room):
        room.signal[4], room.cured_by[4] = 'unknown', 'restart'
        await room.ctl.gate.run()
        assert room.ctl.gate.faults == [] and room.calls.count('beamer/4/on') == 1
    run(test, tmp_path)


def test_broken_projector_never_blocks_a_guest_and_staff_are_told(tmp_path):
    async def test(room):
        room.signal[2] = 'missing'
        room.signal[9] = 'unknown'
        await room.ctl.gate.run()
        gate = room.ctl.gate
        assert gate.passed and gate.faults == [2, 9]
        assert room.calls.count('beamer/2/off') == room.calls.count('beamer/9/off') == 2
        status = room.ctl.room_status()
        assert 'projector 2 (front wall, middle)' in status['faults']
        assert any(e['kind'] == 'projector_fault' for e in room.ctl.events.events)
        await gate.supervise(); await gate.supervise()
        assert gate.passed           # the known fault is not reported again
    run(test, tmp_path)


def test_every_pi_renews_hdmi_before_the_projectors_switch_on(tmp_path):
    async def test(room):
        await room.ctl.gate.run()
        on = room.calls.index('panorama/on')
        assert sorted(room.calls[2:on - 1]) == sorted(f'hdmi/{n}' for n in range(1, 13))
        assert not [c for c in room.calls[on:] if c.startswith('hdmi/')]
    run(test, tmp_path)


def test_dead_projector_does_not_cost_guests_the_show(tmp_path):
    async def test(room):
        room.dead.add(11)
        room.ctl.devices.config['ready_timeout_s'] = .05
        await room.ctl.gate.run()
        assert room.ctl.gate.passed and room.ctl.gate.faults == [11]
        assert 'does not switch on' in room.ctl.gate.message
    run(test, tmp_path)


def test_no_projector_on_is_an_error(tmp_path):
    async def test(room):
        room.dead.update(range(1, 13))
        room.ctl.devices.config['ready_timeout_s'] = .05
        with pytest.raises(RuntimeError, match='not ready'):
            await room.ctl.gate.run()
    run(test, tmp_path)


def test_remote_status_words(tmp_path):
    async def test(room):
        ctl = room.ctl
        await ctl.devices.refresh()
        assert ctl.room_status()['state'] == 'off'
        ctl.gate.state = 'checking'
        assert ctl.room_status()['state'] == 'starting'
        ctl.gate.state = 'passed'
        await ctl.devices.command('panorama', 'on'); await ctl.devices.refresh()
        assert ctl.room_status()['state'] == 'ready'
        ctl.show.update(playing=True)
        assert ctl.room_status()['state'] == 'playing'
        ctl.show.update(playing=False, state='error', error='x')
        assert ctl.room_status()['error'] == 'x'
        ctl.power_state = 'hibernating'
        assert ctl.room_status()['state'] == 'off'
    run(test, tmp_path)


def test_check_picture_is_large_distinct_and_never_blue():
    import numpy as np
    from checkpicture import make_check_picture
    seen = set()
    for n in range(1, 13):
        data = make_check_picture(n, 1280, 800)
        image = np.frombuffer(data, np.uint8).reshape(800, 1280, 4)
        background = image[20, 20]
        assert background[1] > background[2] and (image[:, :, 3] == 255).all()
        assert (image[:, :, 0] == 255).mean() > .05
        seen.add(data)
    assert len(seen) == 12


def test_scan_light_is_bright_reproducible_and_unique():
    import numpy as np
    from checkpicture import make_scan_light
    whole = [np.frombuffer(make_scan_light(n, 1280, 800), np.uint8).reshape(800, 1280, 4) for n in range(1, 13)]
    for n, image in enumerate(whole, 1):
        lit = [bool(image[:, :, c].any()) for c in range(3)]
        assert lit == ([True, False, True] if n % 2 else [False, True, False])
    pictures = [image[:, :, 0 if n % 2 else 1].astype(float) for n, image in enumerate(whole, 1)]
    assert all(170 < p.mean() < 220 and p.min() == 55 for p in pictures)
    assert (pictures[3] == np.frombuffer(make_scan_light(4, 1280, 800), np.uint8).reshape(800, 1280, 4)[:, :, 1]).all()
    for i in range(12):
        for j in range(i):
            assert abs(np.corrcoef(pictures[i].ravel(), pictures[j].ravel())[0, 1]) < .25


def test_scan_light_reaches_every_pi(tmp_path):
    async def test(room):
        await room.ctl._on_web_msg('{"cmd":"scan_light"}')
        assert [m for _, m in room.sent] == [
            {'cmd': 'check_picture', 'style': 'scan-light', 'number': n} for n in range(1, 13)]
        room.ctl.show['playing'] = True
        with pytest.raises(ValueError, match='Stop the show'):
            await room.ctl._on_web_msg('{"cmd":"scan_light"}')
        assert len(room.sent) == 12
    run(test, tmp_path)


def test_agent_drops_hdmi_then_presents_again_and_acknowledges():
    from test_commit_dispatch import RenderNode
    import queue
    node = RenderNode.__new__(RenderNode)
    calls = []
    class Display:
        def blank(self): calls.append('blank')
        def make_current(self): pass
        def swap_and_flip(self):
            calls.append('flip')
            if node._hdmi_off_until is None and calls.count('flip') >= 2:
                node._running = False
    class Stage:
        width, height, _pattern = 1280, 800, 0
        def upload_raw(self, data, w, h): calls.append('upload')
        def render_raw(self): calls.append('number')
        def render_screen(self): calls.append('screen')
    class Trace:
        path = None
        def record(self, *a, **k): pass
    node.node, node.trace = 'pi', Trace()
    node.display, node.stage = Display(), Stage()
    node._session = node._presenter = node._capture_display = node._scan = None
    node._last_presented_frame = node._check_number = node._hdmi_off_until = None
    node._scan_key, node._standby, node._blackout, node._running = None, False, False, True
    node.hb_hz, node._out_q, node._cmd_q = 1, queue.Queue(), queue.Queue()
    node._emit_heartbeat = lambda: calls.append('heartbeat')
    node._cmd_q.put({'cmd': 'check_picture', 'number': 4})
    node._cmd_q.put({'cmd': 'hdmi_reset', 'off_s': .15})
    started = time.monotonic()
    node.render_loop()
    assert time.monotonic() - started >= .15
    work = [c for c in calls if c != 'heartbeat']
    assert work == ['upload', 'blank', 'number', 'flip', 'number', 'flip']
    assert node._out_q.get_nowait() == {'type': 'hdmi_reset_done', 'node': 'pi', 'error': None}
    node._session = 'show'
    node._apply({'cmd': 'hdmi_reset', 'off_s': 1})
    assert 'playback' in node._out_q.get_nowait()['error'] and calls.count('blank') == 1


def test_scan_measures_black_and_grey_without_mixing_neighbours(tmp_path):
    async def scenario(room):
        for show, bright in (('black', ()), ('odd', range(1, 13, 2)), ('even', range(2, 13, 2))):
            before = len(room.sent)
            await room.ctl._on_web_msg('{"cmd":"scan_light","show":"%s"}' % show)
            assert [m for _, m in room.sent[before:]] == [
                {'cmd': 'check_picture', 'style': 'scan-grey' if n in bright else 'scan-black', 'number': n}
                for n in range(1, 13)]
    import numpy as np
    from checkpicture import make_scan_black, make_scan_grey
    black = np.frombuffer(make_scan_black(1, 64, 40), np.uint8).reshape(40, 64, 4)
    grey = np.frombuffer(make_scan_grey(1, 64, 40), np.uint8).reshape(40, 64, 4)
    assert (black[..., :3] == 0).all() and (grey[..., :3] == 80).all() and (black[..., 3] == 255).all()
    run(scenario, tmp_path)
