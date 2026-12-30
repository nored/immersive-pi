"""What the rescue missions put on the heath: field hospital, pond, sheepfold, smoke, flames, sheep and people.

Everything is triangles in metres east, north and up with a colour. Corners: place (3), colour (4), and where on a soft
round puff they are (2); 9 there means a plain face. A puff has its middle as place and its size in the last number;
the graphics chip turns it towards the viewer."""
import math

import numpy as np

PLAIN = 9.0
SUN = np.array([-.5, -.45, .74])
THATCH, TIMBER, CANVAS, SAND, WATER = (.36, .30, .21), (.25, .17, .11), (.80, .79, .70), (.62, .56, .43), (.17, .27, .33)
WOOL, FACE, ORANGE = (.66, .63, .57), (.09, .08, .08), (1.0, .42, .05)


def faces(triangles, colour, alpha=1.0, lit=True):
    """Triangles (n, 3, 3) as corners with the light of the afternoon sun on them."""
    t = np.asarray(triangles, float).reshape(-1, 3, 3)
    out = np.zeros((len(t), 3, 10), np.float32)
    out[..., :3] = t
    shade = np.ones(len(t))
    if lit:
        normal = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-9)
        shade = .55 + .55 * np.abs(normal @ SUN)
    out[..., 3:6] = np.asarray(colour) * shade[:, None, None]
    out[..., 6], out[..., 7:9] = alpha, PLAIN
    return out.reshape(-1, 10)


def box(size, at=(0, 0, 0)):
    """A box standing on its place: width, depth and height."""
    x, y, z = np.array(size) / 2
    c = np.array([[a, b, h] for h in (0, 2 * z) for a, b in ((-x, -y), (x, -y), (x, y), (-x, y))]) + at
    sides = [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)] + [(4, 5, 6, 7)]
    return np.array([[c[a], c[b], c[d]] for q in sides for a, b, d in (q[:3], (q[0], q[2], q[3]))])


def roof(width, depth, low, high, over=0.0):
    """A ridge roof along the depth with closed gables."""
    x, y = width / 2 + over, depth / 2 + over
    a, b, c, d, e, f = (-x, -y, low), (x, -y, low), (x, y, low), (-x, y, low), (0, -y, high), (0, y, high)
    return np.array([[a, e, f], [a, f, d], [b, c, f], [b, f, e], [a, b, e], [d, f, c]], float)


def turned(shape, way):
    s, c = math.sin(way), math.cos(way)
    return shape @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def ring(inner, outer, parts=40):
    a = np.linspace(0, 2 * math.pi, parts + 1)
    p, q = np.stack([np.sin(a), np.cos(a), 0 * a], 1) * inner, np.stack([np.sin(a), np.cos(a), 0 * a], 1) * outer
    return np.concatenate([np.stack([p[:-1], q[:-1], q[1:]], 1), np.stack([p[:-1], q[1:], p[1:]], 1)])


def _sheep():
    legs = [box((.16, .16, .5), (x, y, 0)) for x in (-.25, .25) for y in (-.45, .45)]
    return np.concatenate([faces(np.concatenate([box((.85, 1.5, .85), (0, 0, .45)), box((.6, 1.1, .2), (0, 0, 1.3))]), WOOL),
                           faces(np.concatenate([box((.36, .6, .45), (0, .95, .85)), *legs]), FACE)])


SHEEP = _sheep()
SHEEP[:, :3] *= 1.5                                      # a little larger than life, or nobody finds them from above
PERSON = np.concatenate([faces(box((.55, .35, .85), (0, 0, .85)), ORANGE), faces(box((.45, .3, .85)), (.12, .15, .25)),
                         faces(box((.3, .3, .32), (0, 0, 1.72)), (.75, .52, .4))])


QUAD = np.array([[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]], np.float32)


class Things:
    def __init__(self, floor):
        self.floor, self.still = floor, {}

    def _draped(self, triangles, e, n, lift):
        """Lays a flat shape on the ground."""
        t = triangles.reshape(-1, 3) + (e, n, 0)
        t[:, 2] += [self.floor(a, b) + lift for a, b in t[:, :2]]
        return t.reshape(-1, 3, 3)

    def _pad(self, e, n, up):
        letter = np.concatenate([box((1.6, 11, 0), (-3.6, 0, 0))[-2:], box((1.6, 11, 0), (3.6, 0, 0))[-2:], box((6, 1.6, 0))[-2:]])
        out = [faces(self._draped(ring(0, 13), e, n, .25), (.30, .31, .31), lit=False), faces(self._draped(ring(11.3, 12.3), e, n, .4), (.9, .9, .86), lit=False),
               faces(self._draped(letter, e, n, .4), (.95, .95, .9), lit=False)]
        for x, y in ((-27, 14), (-27, 0), (-27, -14), (4, 30)):
            tent = np.concatenate([box((8, 11, 2.2)), roof(8, 11, 2.2, 4.6, .3)])
            out.append(faces(tent + (e + x, n + y, self.floor(e + x, n + y) - .2), CANVAS))
            out.append(faces(box((2.2, .1, 2.0), (0, -5.6, 0)) + (e + x, n + y, self.floor(e + x, n + y) - .2), (.2, .3, .22)))
        pole = (e + 17, n + 17, self.floor(e + 17, n + 17))
        out += [faces(box((.15, .15, 8)) + pole, (.8, .8, .8)), faces(box((2.8, .08, .9), (1.5, 0, 6.6)) + pole, ORANGE)]
        return np.concatenate(out)

    def _pond(self, e, n, up, wide):
        a = np.linspace(0, 2 * math.pi, 49)[:-1]
        shore = wide * (1 + .10 * np.sin(2 * a + 1) + .07 * np.sin(3 * a) + .03 * np.sin(7 * a))
        level = min(self.floor(e + math.sin(b) * r, n + math.cos(b) * r) for b, r in zip(a, shore)) + .5
        level = max(level, self.floor(e, n) + .3)

        def lake(scale, z):
            p = np.stack([np.sin(a) * shore * scale + e, np.cos(a) * shore * scale + n, 0 * a + z], 1)
            return np.stack([np.broadcast_to((e, n, z), p.shape), p, np.roll(p, -1, 0)], 1)
        bank = lake(1.12, 0)
        bank[..., 2] = np.maximum(level - .15, [[self.floor(x, y) + .15 for x, y, _ in t] for t in bank])
        rng, reeds = np.random.default_rng(3), []
        for i in rng.integers(0, 48, 260):
            if i % 12 < 7:                                      # in thick clumps with open shore between them
                b, r = a[i] + rng.uniform(-.07, .07), shore[i] * rng.uniform(.93, 1.06)
                foot, lean = np.array([e + math.sin(b) * r, n + math.cos(b) * r, level - .2]), rng.uniform(-.25, .25, 2)
                tip, turn = foot + (*lean, rng.uniform(1.2, 2.6)), rng.uniform(0, math.pi)
                side = np.array([math.sin(turn), math.cos(turn), 0]) * .11
                reeds.append([foot - side, foot + side, tip])
        water = faces(lake(1, level), WATER, lit=False)
        water[::3, 3:6] = .24, .37, .45                         # lighter in the middle, where the sky shows
        return np.concatenate([faces(bank, SAND, lit=False), water, faces(reeds, (.40, .44, .17))])

    def _fold(self, e, n, up, wide):
        house = (e, n + wide + 9, self.floor(e, n + wide + 9) - .3)
        out = [faces(self._draped(ring(0, wide, 32), e, n, .22), (.40, .37, .22), lit=False), faces(box((22, 9, 2.0)) + house, TIMBER)]
        out.append(faces(turned(roof(9, 22, 1.6, 7.2, 1.2), math.pi / 2) + house, THATCH))
        for i in range(36):
            a = i * math.pi / 18
            x, y = e + math.sin(a) * wide, n + math.cos(a) * wide
            if 15 <= i <= 21:                                   # the open gate
                continue
            z = self.floor(x, y)
            out.append(faces(box((.25, .25, 1.6)) + (x, y, z), TIMBER))
            out.append(faces(np.concatenate([turned(box((2 * math.pi * wide / 36, .12, .18), (0, 0, h)), a) for h in (.6, 1.15)]) + (x, y, z), TIMBER))
        return np.concatenate(out)

    # ---- soft things: puffs that always face the viewer. Each is many rows of place, size and colour ------------------
    @staticmethod
    def _puffs(places, sizes, colours):
        """colours: premultiplied, with less alpha where something glows."""
        out = np.empty((len(places), 8), np.float32)
        out[:, :3], out[:, 3], out[:, 4:] = places, sizes, colours
        return out

    def _smoke(self, spots, colour, now, many=40, tall=80.0):
        """spots: rows of east, north, up and strength."""
        e, n, up, strength = (v[:, None] for v in np.asarray(spots, float).T)
        i = np.arange(many)
        k = (i / many + now * .05) % 1
        turn, wide = i * 2.4, 1 + 4 * k
        x, y = e + k ** 1.4 * tall * .45 + np.sin(turn + now * .3) * wide, n + k ** 1.4 * tall * .2 + np.cos(turn) * wide
        alpha = np.clip(k * 12, 0, 1) * (1 - k) ** .8 * .9 * strength
        rgb = np.array({0: (1.0, .45, .08), 3: (.85, .10, .08), 9: (.20, .19, .18)}[colour])
        light = alpha * (.8 + .4 * np.sin(turn) ** 2)
        return self._puffs(np.stack([x, y, up + 1 + k * tall], 2).reshape(-1, 3), np.broadcast_to(2.6 + 11 * k, x.shape).ravel(),
                           np.concatenate([light[..., None] * rgb, alpha[..., None]], 2).reshape(-1, 4))

    def _fires(self, spots, now):
        e, n, up, size = (v[:, None] for v in np.asarray(spots, float).T)
        i = np.arange(12)
        k = (i / 12 + now * (1.1 + i % 3 * .15)) % 1
        a, r = i * 2.4 + e, 5.5 * np.sqrt((i + .5) / 12) * size
        hot = (1 - k) * np.minimum(1, size + .25)
        flames = self._puffs(np.stack([e + np.sin(a) * r, n + np.cos(a) * r, up + .8 + k * 7.5 * size], 2).reshape(-1, 3), ((3.1 - 2 * k) * (.5 + .5 * size)).ravel(),
                             np.stack([hot, hot * (.62 - .42 * k), hot * .10, hot * .35], 2).reshape(-1, 4))
        return self._smoke(np.concatenate([e, n, up + 4, size * .8], 1), 9, now, 12, 70), flames

    def _beam(self, e, n, up, eye):
        """A column of light over the target, always about as wide to the eye."""
        far = math.dist((e, n), eye[:2])
        way = np.array([n - eye[1], eye[0] - e, 0]) / max(far, 1) * (.9 + far * .0035)
        rows = []
        for low, high, a, b in ((14, 34, 0, .4), (34, 90, .4, .28), (90, 170, .28, 0)):
            p = [np.array([e, n, up + z]) + s * way for z in (low, high) for s in (-1, 1)]
            for j in (0, 1, 3, 0, 3, 2):
                glow = a if j < 2 else b
                rows.append([*p[j], glow, glow * .82, glow * .25, glow * .25, -.75 if j % 2 == 0 else .75, 0, 0])
        return np.array(rows, np.float32)

    # ---- one picture ---------------------------------------------------------------
    def standing(self, thing):
        """Corners of what never moves, made once for each place."""
        key = tuple(thing)
        if key not in self.still:
            self.still[key] = getattr(self, '_' + thing[0])(*thing[1:])
        return self.still[key]

    def build(self, things, now, ahead, eye):
        """(solid faces, flat soft faces, puffs from far to near) of everything that moves."""
        solid, flat, puffs = [], [], []
        fires = [t[1:5] for t in things if t[0] == 'fire']
        if fires:
            puffs += self._fires(fires, now)
        for thing in things:
            kind, e, n, up = thing[:4]
            if kind == 'sheep':
                way, pace = thing[4:]
                e, n = e + math.sin(way) * pace * ahead, n + math.cos(way) * pace * ahead
                body = SHEEP.copy()
                body[:, :3] = turned(SHEEP[:, :3], way) + (e, n, up + abs(math.sin(now * 9 + thing[1])) * .06 * min(pace, 5))
                solid.append(body)
            elif kind == 'person':
                body, wave = PERSON.copy(), .25 * math.sin(now * 5)
                body[:, :3] = turned(PERSON[:, :3], wave) * 1.35 + (e, n, up)
                solid += [body, faces(turned(box((.16, .16, .8), (.42, 0, 1.55)), wave * 2) * 1.35 + (e, n, up), ORANGE)]
            elif kind == 'smoke':
                puffs.append(self._smoke([(e, n, up, thing[5])], thing[4], now))
            elif kind == 'wreck':
                way, age, i = thing[4], thing[5] + ahead, np.arange(26)
                body = np.concatenate([box((2.6, 7, 2.2)), box((1.0, 6, .9), (.6, -6.5, .9)), box((.5, 8, .15), (3, 1.5, .5)), box((9, .5, .15), (-2, 1, 2.3))])
                solid.append(faces(turned(body, way + .4) + (e, n, up), (.07, .07, .075)))
                puffs += [self._smoke([(e, n, up + 3, min(1.0, age / 1.5))], 9, now, 36, 110), *self._fires([(e, n, up, 1.0)], now)]
                if age < 2:
                    k = np.clip(age / 1.6 - i * .012, 0, 1)
                    burst, hot = 15 * np.sqrt(k * (i + 1) / 26), (1 - k) ** .7 * (k > 0)
                    puffs.append(self._puffs(np.stack([e + np.sin(i * 2.4) * burst, n + np.cos(i * 2.4) * burst, up + 2 + burst * (.3 + i % 4 * .3)], 1), 2.5 + 7 * k,
                                             np.stack([hot, hot * (.75 - .5 * k), hot * .2 * (1 - k), hot * .95], 1)))
            elif kind == 'beam':
                flat.append(self._beam(e, n, up, eye))
            elif kind == 'aim':
                wide, pouring = thing[4:]
                flat.append(faces(self._draped(ring(wide - 1.6, wide, 28), e, n, .6), (.12, .36, .55), .4, lit=False))
                if pouring:
                    k, turn = (np.arange(50) / 50 + now * 1.3) % 1, np.arange(50) * 2.4
                    start, spread = np.array([eye[0], eye[1], eye[2] - 3.5]), k * wide * .8
                    p = start + (np.array([e, n, up + 1]) - start) * np.stack([k, k, k ** 1.7], 1)
                    p[:, 0] += np.sin(turn) * spread
                    p[:, 1] += np.cos(turn) * spread
                    alpha = np.clip(k * 5 - .5, 0, 1) * .5
                    puffs.append(self._puffs(p, .5 + 3 * k, np.concatenate([alpha[:, None] * (.8, .9, 1.0), alpha[:, None]], 1)))
        none = np.zeros((0, 10), np.float32)
        return np.concatenate([none, *solid]).astype(np.float32), np.concatenate([none, *flat]).astype(np.float32), self._corners(puffs, eye)

    @staticmethod
    def _corners(puffs, eye):
        """Every puff as two triangles, far ones first, and how many pictures full they paint."""
        if not puffs:
            return np.zeros((0, 10), np.float32)
        p = np.concatenate(puffs)
        far = np.linalg.norm(p[:, :3] - np.asarray(eye), axis=1)
        keep = np.flatnonzero((far > 8) & (p[:, 7] > .012))            # nobody sits inside a cloud
        order = keep[np.argsort(-far[keep])]
        p, far = p[order], far[order]
        out = np.empty((len(p), 6, 10), np.float32)
        out[..., :3], out[..., 9] = p[:, None, :3], p[:, None, 3]
        out[..., 3:7] = (p[:, 4:] * np.clip(far / 28 - .25, 0, 1)[:, None])[:, None]
        out[..., 7:9] = QUAD
        return out.reshape(-1, 10)


def dial(right, ahead, steady):
    """Boxes for the winch dial in degrees beside its middle: (left, top, right, bottom, r, g, b, a)."""
    reach, per_metre = 4.6, 4.6 / 30
    out = [(-reach - .5, reach + .5, reach + .5, -reach - .5, 0, 0, 0, .55)]
    for radius, colour, parts in ((reach, (.45, .5, .5), 72), (7 * per_metre, (.35, 1, .45), 24)):
        out += [(math.sin(a) * radius - .09, math.cos(a) * radius + .09, math.sin(a) * radius + .09, math.cos(a) * radius - .09, *colour, 1)
                for a in np.linspace(0, 2 * math.pi, parts, False)]
    out += [(-.55, .06, .55, -.06, .8, .8, .8, 1), (-.06, .55, .06, -.55, .8, .8, .8, 1)]
    far = max(1.0, math.hypot(right, ahead) * per_metre / reach)
    x, y = right * per_metre / far, ahead * per_metre / far
    return out + [(x - .38, y + .38, x + .38, y - .38, *((.35, 1, .45) if steady else (1, .35, .1)), 1)]
