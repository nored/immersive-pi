"""Adjusting the overlaps by hand, against the simulated room of test_black_map."""
import json
import threading
import urllib.request

import numpy as np
import pytest

pytest.importorskip('scipy')
pytest.importorskip('cv2')
from test_black_map import Simulation, square_room
import black_map as B
import hand as H


@pytest.fixture(scope='module')
def room():
    return square_room()


def do(hand, *acts, n=[0]):
    n[0] += 1
    return hand.handle({'who': 'test', 'n': n[0], 'do': list(acts)})


def pick(hand, key):
    i = next(i for i, x in enumerate(hand.lines) if x.key == key)
    do(hand, {'do': 'line', 'line': i, 'point': 0})
    return hand.lines[i]


def test_every_wall_has_lines_and_any_of_them_can_be_adjusted(room):
    walls = Simulation(room)
    hand = H.Hand(room, walls)
    assert {x.m for x in hand.lines} == set(range(12)) and {x.w for x in hand.lines} == {0, 1, 2, 3}
    assert len({x.key for x in hand.lines}) == len(hand.lines)
    for i, line in enumerate(hand.lines):
        state = do(hand, {'do': 'line', 'line': i}, {'do': 'set', 'what': 'light', 'value': .5}, {'do': 'result', 'on': True})
        assert state['wall'] == line.w and state['projector'] == line.m + 1 and state['values'][0] == .5
        hand.render()
        middle = line.points.mean(0)
        inwards = np.sign(line.centre[0] - middle[0])
        y = np.array([-.6, -.6])
        at = np.interp(-.6, *line.points[np.argsort(line.points[:, 1])].T[::-1])
        light = line.light(np.array([at + .03 * inwards, at - .03 * inwards]), y)
        assert light[0].max() == 0 and light[1].min() > .1   # only outside of the line
        owner = [n for n in hand.owners(line) if hand.weights[line.w, line.m, n].max() > .5]
        assert owner and any(walls.maps[f'n{n}'][0].max() > .15 for n in owner)


def test_a_line_on_the_border_makes_it_disappear(room):
    """The right line and the right light leave no step; that is what the person is looking for."""
    walls = Simulation(room)
    walls.grey[:] = .012
    walls.bend[:] = 0
    walls.gain[:], walls.power[:], walls.toe[:] = 1, 2.2, 40 / 255
    hand = H.Hand(room, walls)
    line = pick(hand, 'front-1-right')
    real = walls.room.on_wall(0, 0, np.array([[B.W, 100.], [B.W, 700.]]))
    slope = (real[0][1] - real[0][0]) / (real[1][1] - real[1][0])
    line.points = np.array([[real[0][0] + slope * (y - real[1][0]), y] for y in (-1.57, .39)])

    def step():
        hand.touch(range(12))
        hand.render()
        x = real[0][0] + slope * (-.6 - real[1][0])
        u = np.repeat(x + np.array([-.03, -.02, .02, .03]), 200)
        walls.known.clear()
        v = walls.light(0, u, np.full(len(u), -.6), None).reshape(4, 200, 3).mean((1, 2))
        return (v[:2].mean() - v[2:].mean()) / v.mean() * 100
    do(hand, {'do': 'result', 'on': True}, {'do': 'set', 'what': 'light', 'value': 0})
    before = step()
    best = min(abs(step()) for s in np.arange(.2, 1, .04) if do(hand, {'do': 'set', 'what': 'light', 'value': float(s)}))
    print('step', round(before, 1), '->', round(best, 1), 'percent')
    assert before > 25 and best < 3


def test_dragging_moves_by_what_the_finger_says_and_undo_leads_back(room):
    hand = H.Hand(room, Simulation(room))
    line = pick(hand, 'front-2-left')
    old = line.points.copy()
    do(hand, {'do': 'begin'}, {'do': 'move', 'u': .013, 'y': 0})
    assert np.allclose(line.points - old, [.013, 0])
    do(hand, {'do': 'scope', 'scope': 'point'}, {'do': 'begin'}, {'do': 'move', 'u': 0, 'y': -.02})
    assert np.allclose(line.points - old, [[.013, -.02]] + [[.013, 0]] * (len(old) - 1))
    do(hand, {'do': 'move', 'u': 9, 'y': 9})                 # nonsense does not tear the line apart
    assert np.allclose(line.points - old, [[.013, -.02]] + [[.013, 0]] * (len(old) - 1))
    do(hand, {'do': 'undo'})
    do(hand, {'do': 'undo'}, {'do': 'undo'})
    assert np.allclose(line.points, old)


def test_the_quick_picture_shows_the_same_as_the_full_one(room):
    walls = Simulation(room)
    hand = H.Hand(room, walls)
    pick(hand, 'front-2-left')
    hand.render(fine=False)
    small = walls.maps['n0'][0]
    assert small.shape == (B.H // 2, B.W // 2) and hand.rough
    hand.touch(range(12))
    hand.render()
    full = walls.maps['n0'][0]
    assert full.shape == (B.H, B.W) and not hand.rough
    assert np.percentile(np.abs(H.cv2.resize(full, small.shape[::-1], interpolation=H.cv2.INTER_AREA) - small), 98) < .01


def test_the_wall_gets_the_full_picture_when_the_finger_rests(room):
    walls = Simulation(room)
    hand = H.Hand(room, walls)
    hand.render()
    walls.sent.clear()
    threading.Thread(target=hand.run, daemon=True).start()
    for _ in range(10):
        do(hand, {'do': 'move', 'u': .002, 'y': 0})
        H.time.sleep(.03)
    H.time.sleep(2.5)
    sizes = [m['cols'] for m in walls.sent]
    assert sizes[0] == B.W // 2 and sizes[-3:] == [B.W] * 3 and sizes.count(B.W) == 3 and not hand.rough


def test_connects_again_after_the_control_pi_hung_up():
    websockets = pytest.importorskip('websockets')
    import asyncio
    got, port, calls = [], [], []

    async def control(ws, *_):
        calls.append(1)
        await ws.recv()
        async for text in ws:
            m = json.loads(text)
            if len(calls) == 1:
                return                                       # hangs up in the middle
            got.append(m)
            if 'request_id' in m:
                await ws.send(json.dumps({'type': 'error', 'request_id': m['request_id']}))

    async def main():
        async with websockets.serve(control, '127.0.0.1', 0) as s:
            port.append(s.sockets[0].getsockname()[1])
            await asyncio.sleep(20)
    threading.Thread(target=lambda: asyncio.run(main()), daemon=True).start()
    while not port:
        pass
    walls = H.M.Walls(f'127.0.0.1:{port[0]}')
    walls.patience = 4
    m = {'cmd': 'testpattern', 'node': 'a'}
    with pytest.raises(ValueError):
        walls.send(m)
    walls.send(m)
    assert m in got


def test_a_repeated_request_counts_once(room):
    hand = H.Hand(room, Simulation(room))
    line = pick(hand, 'front-2-left')
    old, ask = line.points.copy(), {'who': 'phone', 'n': 5, 'do': [{'do': 'move', 'u': .01, 'y': 0}]}
    assert hand.handle(ask) == hand.handle(ask)
    assert np.allclose(line.points - old, [.01, 0])


def test_never_adds_green(room):
    walls = Simulation(room)
    hand = H.Hand(room, walls)
    rng = np.random.default_rng(2)
    for scope in H.SCOPES:
        do(hand, {'do': 'scope', 'scope': scope}, *[{'do': 'set', 'what': k, 'value': float(rng.uniform())} for k in ('light', 'red', 'blue')])
    do(hand, {'do': 'result', 'on': True})
    hand.render()
    for m, _ in walls.maps.values():
        assert (m[..., 1] <= m[..., 0]).all() and (m[..., 1] <= m[..., 2]).all()
    assert walls.saved


def test_survives_a_restart(room, tmp_path):
    hand = H.Hand(room, Simulation(room), tmp_path / 'lines.json')
    line = pick(hand, 'right-5-left')
    do(hand, {'do': 'move', 'u': .02, 'y': 0}, {'do': 'set', 'what': 'light', 'value': .4}, {'do': 'scope', 'scope': 'picture'}, {'do': 'set', 'what': 'red', 'value': .2})
    hand.render()
    again = H.Hand(room, Simulation(room), tmp_path / 'lines.json')
    same = next(x for x in again.lines if x.key == line.key)
    assert np.allclose(same.points, line.points, atol=1e-4) and np.allclose(same.slider, line.slider, atol=1e-4) and same.used
    assert again.tint[4, 1] == .2


def test_speaks_with_the_app(room):
    hand = H.Hand(room, Simulation(room))
    server = H.server(hand, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(body):
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{server.server_port}/hand', body, method='POST'), timeout=5) as r:
            return json.loads(r.read())
    try:
        state = post(b'{"who": "a", "n": 1, "do": []}')
        assert len(state['lines']) == len(hand.lines) and state['scope'] == 'line'
        with pytest.raises(urllib.error.HTTPError):
            post(b'{"who": "a", "n": 2, "do": [{"do": "line", "line": 999}]}')
        with pytest.raises(urllib.error.HTTPError):
            post(b'nonsense')
    finally:
        server.shutdown()
