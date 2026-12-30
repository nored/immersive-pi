"""Point, tap, correct, repeat, against a simulated room: the projectors hang a little differently
than the room model says, their light has round corners, and a chair stands in front of the wall."""
import sys
import threading
import zlib
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip('scipy')
cv2 = pytest.importorskip('cv2')
sys.path.insert(0, str(Path(__file__).parents[1] / 'tools/black-level'))
import black_map as B
import measure as M


def square_room():
    """Three projectors per wall whose pictures overlap, with shared soft edges."""
    projectors, entries, turn = [], [], [0, np.pi / 2, np.pi, -np.pi / 2]
    angle = lambda w, u: .5 + (np.arctan2(u - 4, 4) + w * np.pi / 2) / (2 * np.pi)
    none = dict(width=0, gamma=2.2)
    for n in range(12):
        w, i = divmod(n, 3)
        at = B.NORMAL[(w + 1) % 4] * (i - 1) * 2.7 + B.NORMAL[w] * 1.0 + np.array([0, -.5, 0])
        projectors.append([0, -turn[w], 0, *at, .87, .64, .4, 0])
        a, b = (0, 2.7, 5.1)[i], (2.9, 5.3, 8.0)[i]
        x0, x1 = angle(w, a), angle(w, b)
        fade = lambda p, q: dict(width=float((angle(w, q) - angle(w, p)) / (x1 - x0)), gamma=2.2)
        entries.append(dict(node=f'n{n}', source_region=dict(x=float(x0), y=0, w=float(x1 - x0), h=1), mesh=dict(points=[]),
                            blend=dict(left=none if i == 0 else fade(a, a + .2), right=none if i == 2 else fade(b - .2, b))))
    return B.Room(dict(projectors=projectors, walls=[4.0] * 4, geometry=entries))


class Simulation:
    """Stands in for the control Pi, the projectors and the iPad."""
    def __init__(self, room, seed=3):
        self.rng = r = np.random.default_rng(seed)
        self.room = B.Room(dict(projectors=room.q, walls=room.d, geometry=room.geometry))
        self.room.q[:, 3:6] += r.normal(0, .008, (12, 3))
        self.grey = .012 * r.uniform(.6, 1.6, (12, 1)) * r.uniform(.6, 1.5, (12, 3))
        self.gain, self.power = r.uniform(.8, 1.25, 12), r.uniform(2.0, 2.4, 12)
        self.mix = np.array([[.9, .2, .02], [.15, 1, .15], [.02, .2, .8]])
        self.maps, self.colour, self.saved, self.known, self.sent = {}, {}, False, {}, []
        self.bend = r.uniform(-.18, .18, (12, 5))                # uneven lenses
        self.toe = (np.where(np.arange(12) // 3 % 2, 26, 40) + r.uniform(-4, 4, 12)) / 255    # darker values give no light

    def send(self, *messages):
        for m in messages:
            if m['cmd'] == 'set_black':
                self.maps[m['node']] = B.unpack(m['black']), m['black']['toe']
                self.sent.append(m['black'])
            elif m['cmd'] == 'testpattern':
                self.colour[m['node']] = np.array(m['color'])
            elif m['cmd'] == 'save':
                self.saved = True

    def reach(self, w, u, y):
        for n in range(12):
            p = self.room.pixel(n, self.room.wall_point(w, u, y))
            i = np.flatnonzero((p[:, 0] >= 0) & (p[:, 0] < B.W) & (p[:, 1] < B.H)
                               & (p[:, 1] > 120 * np.abs(p[:, 0] / 640 - 1) - 60))   # the upper edge falls off to both sides
            if len(i):
                share = self.room.share(n, w, u[i], y[i])[:, None] if n // 3 == w else None
                x, z = (p[i] / [B.W / 2, B.H / 2] - 1).T
                shape = np.exp(np.c_[x, z, x * x, z * z, x * z] @ self.bend[n])
                yield n, i, p[i] / [B.W, B.H], share, (self.room.density(n, w, u[i], y[i]) * shape)[:, None]

    def light(self, w, u, y, view):
        if view not in self.known:
            self.known[view] = list(self.reach(w, u, y))
        total = np.full((len(u), 3), .0015)
        for n, i, p, share, density in self.known[view]:
            name = f'n{n}'
            made = np.tile(self.grey[n], (len(i), 1))
            if name in self.maps:
                m, toe = self.maps[name]
                add = m[(p[:, 1] * m.shape[0]).astype(int), (p[:, 0] * m.shape[1]).astype(int)]
                add = add[:, None] if add.ndim == 1 else add
                content = self.colour[name]                          # shown on the whole panel
                both = toe + (np.maximum(add - toe, 0) ** 2.2 + np.maximum(content - toe, 0) ** 2.2) ** (1 / 2.2)    # as in blend.frag
                code = np.where(add.sum(1, keepdims=True) > 0, both, content)
                code = np.round(code * 255 + self.rng.uniform(-.5, .5, (len(i), 1))) / 255
                code = (np.clip(code - self.toe[n], 0, 1) / (80 / 255 - self.toe[n])) ** self.power[n] * self.gain[n] * .055
                made = made + code @ self.mix.T
            total[i] += made * density
        return total

    def photo(self, w, centre, width=1008, height=756, shake=0., half=2.0):
        """Seen a little from the side: one end nearer than the other, straight lines bent."""
        u, z = centre + shake, half / 3.5
        corners = np.float32([[u - half, -.6 + 2.5 * z], [u + half, -.6 + 3.5 * z], [u + half, -.6 - 3.4 * z], [u - half, -.6 - 2.4 * z]])
        back = cv2.getPerspectiveTransform(np.float32([[0, 0], [width, 0], [width, height], [0, height]]), corners)
        px, py = np.meshgrid(np.arange(width), np.arange(height))
        bent = (np.stack([px, py], -1).reshape(-1, 2) - [width / 2, height / 2]) / (width / 2)
        flat = bent.copy()
        for _ in range(20):
            flat = bent / (1 - .10 * (flat ** 2).sum(1, keepdims=True))
        at = cv2.perspectiveTransform((flat * width / 2 + [width / 2, height / 2]).astype(np.float32)[None], back)[0]
        inside = (at[:, 0] > 0) & (at[:, 0] < self.room.length[w])
        image = np.full((width * height, 3), .002)
        image[inside] = self.light(w, at[inside, 0], at[inside, 1], (w, centre, shake, half))
        folds = 1 + .12 * np.sin(at[:, 0] * 25) * (w % 2)                       # curtain
        falloff = 1 - .35 * (((px - width / 2) ** 2 + (py - height / 2) ** 2) / (width / 2) ** 2).ravel() / 1.6
        image *= (folds * falloff)[:, None]
        chair = (np.abs(at[:, 0] - centre - .5) < .35) & (at[:, 1] < -1.0)
        image[chair] = .0004
        image += self.rng.normal(0, .0015, image.shape)
        return np.pad(image.reshape(height, width, 3).astype(np.float32), ((0, 36), (0, 48), (0, 0)), constant_values=-.03)


def walk(session, room, wall, centre, half=2.0):
    """What the app does for one tap on Start."""
    preview = cv2.imencode('.jpg', M.as_grey8(M.inner(room.photo(wall, centre, half=half))))[1].tobytes()
    reply = session.preview(preview)
    if reply['action'] != 'ready':
        return reply
    assert session.start()['action'] == 'measure'
    k, count, blurred = 0, 1, False
    while k < count:
        reply = session.step(k)
        assert session.step(k) == reply                      # a repeated request changes nothing
        if reply.get('action') == 'end':
            break
        count = reply['count']
        photo = room.photo(wall, centre, shake=.008 * (k % 3 - 1), half=half)
        if k == 7 and not blurred:                           # one is blurred: only that one is asked for again
            blurred = True
            session.frame(k, np.random.default_rng(0).normal(.02, .002, photo.shape).astype(np.float32))
            assert session.step(k + 1)['photo'] == k
        if k == 8:                                           # one is late: the Mac says so and goes on when it is there
            session.patience = 0
            assert session.step(k + 1)['action'] == 'wait'
        session.frame(k, photo)
        session.frame(k, None)
        k += 1
    reply = session.finish()
    assert session.finish() == reply
    return reply


def jumps(room, session, w):
    """True jumps in percent, without camera and noise, beside every edge of a wall."""
    found = {}
    for n in range(12):
        x = np.linspace(.05, session.room.room.length[w] - .05, 3180)
        for y in (-1.3, -.8, -.3, .1, .3):
            p = room.room.pixel(n, room.room.wall_point(w, x, np.full(len(x), y)))
            lit = (p[:, 0] >= 0) & (p[:, 0] < B.W) & (p[:, 1] > 90 * np.abs(p[:, 0] / 640 - 1) ** 4) & (p[:, 1] < B.H)
            for i in np.flatnonzero(np.diff(lit.astype(int))):
                if .1 < x[i] < session.room.room.length[w] - .1:
                    at = np.array([-.03, -.025, -.02, .02, .025, .03]) + x[i]
                    rng, room.rng = room.rng, np.random.default_rng(1)
                    v = room.light(w, np.repeat(at, 40), np.full(240, y), None).reshape(6, 40, 3).mean(1).sum(1)
                    room.known.pop(None)
                    room.rng = rng
                    found[n, y, round(float(x[i]), 2)] = (v[:3].mean() - v[3:].mean()) / v.mean() * 100
    return found


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(M.time, 'sleep', lambda s: None)


@pytest.mark.parametrize('w', [0, 1])
def test_edges_disappear(quick, w, tmp_path):
    room = square_room()
    walls = Simulation(room)
    session = M.Session(room, walls, tmp_path / 'edges.json')
    before = jumps(walls, session, w)
    for centre in (1.6, 3.4, 5.0, 6.4):
        print(walk(session, walls, w, centre))
    session.look()
    assert walls.saved and all('filter' in m for m in walls.sent[-12:])
    after = jumps(walls, session, w)
    for k in before:
        print(k, round(before[k]), '->', round(after[k], 1))
    size = lambda d: np.abs(list(d.values()))
    assert np.median(size(before)) > 20
    own = {k: v for k, v in after.items() if k[0] // 3 == w}      # overlaps on the wall itself
    corner = {k: v for k, v in after.items() if k[0] // 3 != w}   # light from round the corner, slanted and uneven here
    assert np.percentile(size(own), 90) < 5 and np.median(size(own)) < 2.5
    assert np.percentile(size(corner), 90) < 25 and np.median(size(corner)) < 13
    again = M.Session(room, walls, tmp_path / 'edges.json')
    for n in range(3 * w, 3 * w + 3):                         # the same picture values after a restart
        one, two = (x.code(n, x.light(n)) * 255 for x in (session.room, again.room))
        print('restart: projector', n + 1, 'differs by', np.abs(one - two).max(), 'in', (np.abs(one - two) > 1).sum(), 'values by more than 1')
        assert (np.abs(one - two) > 1).mean() < 1e-4 and np.abs(session.room.light(n) - again.room.light(n)).max() < 5e-3


def test_correction_has_no_steps_along_a_slanted_edge():
    room = M.Room(square_room())
    for e in room.edges:
        e.level[:], e.known[:] = .005, e.wanted
    light = room.light(1)[..., 0]
    step = np.abs(np.diff(light[200:600, 640:], axis=1))      # the half with one of its two edges
    peak = step.argmax(1)
    near = np.abs(np.arange(step.shape[1]) - peak[:, None]) <= 4
    cut = (step * near * np.arange(step.shape[1])).sum(1) / (step * near).sum(1)
    assert np.ptp(cut) > 1 and np.abs(np.diff(cut)).max() < 1 and np.abs(np.diff(cut, 2)).max() < 1      # no step as large as a pixel


def test_photo_arrives_as_the_app_packs_it():
    light = np.random.default_rng(1).normal(.02, .004, (6, 9, 3)).clip(-.02, .9)
    code = np.rint(np.sqrt(light + .03) * M.CODE).astype(np.uint16)
    step = np.diff(code, axis=1, prepend=np.zeros_like(code[:, :1]))
    pack = zlib.compressobj(9, zlib.DEFLATED, -15)
    body = pack.compress((step & 255).astype(np.uint8).tobytes() + (step >> 8).astype(np.uint8).tobytes()) + pack.flush()
    assert np.abs(M.unpack_photo(body, 9, 6) - light).max() < 2e-3
    tap = M.Session.__new__(M.Session)
    tap.arrived, tap.tap, tap.number, tap.frames, tap.pieces, got = threading.Condition(), 1, 4, {}, {}, []
    tap.frame = lambda k, raw, number: got.append(raw)
    for i in (2, 0, 0, 1):                                   # out of order, and one of them twice
        tap.piece(5, i, 3, body[i * 60:(i + 1) * 60] if i < 2 else body[120:], 9, 6, 4)
    assert len(got) == 1 and np.abs(got[0] - light).max() < 2e-3


def test_a_broken_series_leaves_everything_as_it_was(quick):
    room = square_room()
    walls = Simulation(room)
    session = M.Session(room, walls)
    preview = cv2.imencode('.jpg', M.as_grey8(M.inner(walls.photo(0, 5.0, half=2.0))))[1].tobytes()
    assert session.preview(preview)['action'] == 'ready' and session.start()['action'] == 'measure'
    for k in range(3):
        session.step(k)
        session.frame(k, walls.photo(0, 5.0, half=2.0))
    assert session.preview(preview)['action'] == 'ready' and session.tap is None
    assert not any(e.known.any() for e in session.room.edges)


def test_tells_what_is_missing(quick):
    room = square_room()
    walls = Simulation(room)
    session = M.Session(room, walls)
    assert session.preview(cv2.imencode('.jpg', np.zeros((300, 400), np.uint8))[1].tobytes())['title'] == 'Point at an edge'
    assert session.start()['action'] == 'preview'
    assert session.finish()['title'] == 'Once more, please'
