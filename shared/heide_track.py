"""The eleven courses of Heide Kart, shared by the rules and the picture.

Metres on a flat map: x to the east, z to the north. A heading of 0 looks
north and grows clockwise. Every course is closed and driven along rising index.
Everything here comes out the same on every machine.
"""
import bisect
import math
import random

SIZE = 260.0                            # the painted ground reaches from -SIZE/2 to SIZE/2
STEP = 1.0
# Prize giving: metres along the course, metres beside the winner and height of each place on the podium.
PODIUM_AT, PODIUM_SIDE, PODIUM_BACK, PODIUM_UP = 14.0, (0.0, -2.8, 2.8, 0.0), (0.0, 0.0, 0.0, -3.6), (1.1, .7, .4, 0.0)
# Hazards that roll from one side to the other, and how close along and beside a kart they hit.
ACROSS = ('roller', 'rock', 'log', 'snowball')
TOUCH = {'roller': (1.7, 1.7), 'rock': (1.7, 1.7), 'log': (2.7, 1.3), 'snowball': (1.8, 1.8), 'tractor': (2.6, 1.8), 'swarm': (1.7, 1.7), 'whirl': (1.6, 1.6)}
RAMP, GAP = 3.0, 8.0                    # metres of ramp and of water behind it
# How far from its middle a plant or stone stops a kart.
STOPS = {'birch': .7, 'goldbirch': .7, 'juniper': .9, 'boulder': 1.1, 'skep': .9, 'hive': .9, 'pine': .7, 'snowpine': .7,
         'snowball': .9, 'bale': 1.1, 'post': .35, 'lantern': .35}
# Buildings: circles that stop a kart as metres along the building and radius, and the yard that stays free of plants.
BUILDINGS = {'farm': (((-5, 5.0), (0, 5.0), (5, 5.0)), 17), 'snowfarm': (((-5, 5.0), (0, 5.0), (5, 5.0)), 17), 'fold': (((-4, 4.0), (0, 4.0), (4, 4.0)), 13),
             'cabin': (((-2, 3.4), (2, 3.4)), 10), 'apiary': (((-4, 2.0), (0, 2.0), (4, 2.0)), 10), 'mill': (((0, 3.6),), 11),
             'tower': (((0, 2.6),), 8), 'dolmen': (((-2, 2.6), (2, 2.6)), 9), 'summit': (((0, 3.4),), 9)}


def wrap(angle):
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _resample(raw):
    """Points one step apart along a closed line, and its length."""
    raw = raw + raw[:1]
    far = [0.0]
    for p, q in zip(raw, raw[1:]):
        far.append(far[-1] + math.dist(p, q))
    count = round(far[-1] / STEP)
    out = []
    for i in range(count):
        s = far[-1] * i / count
        k = max(0, min(len(raw) - 2, bisect.bisect_right(far, s) - 1))
        t = (s - far[k]) / (far[k + 1] - far[k])
        out.append((raw[k][0] + (raw[k + 1][0] - raw[k][0]) * t, raw[k][1] + (raw[k + 1][1] - raw[k][1]) * t))
    return out, far[-1]


def _curve(corners):
    raw, n = [], len(corners)
    for i in range(n):
        a, b, c, d = (corners[(i + k) % n] for k in (-1, 0, 1, 2))
        for j in range(60):
            t = j / 60
            raw.append(tuple(.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t
                                   + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t ** 3) for k in (0, 1)))
    return _resample(raw)


def _headings(points):
    n = len(points)
    return [math.atan2(points[(i + 1) % n][0] - points[i - 1][0], points[(i + 1) % n][1] - points[i - 1][1]) for i in range(n)]


def _smooth(points, reach=6, rounds=3):
    """Round off sharp bends: every point moves to the average of its neighbours."""
    n = len(points)
    for _ in range(rounds):
        points = [tuple(sum(points[(i + j) % n][k] for j in range(-reach, reach + 1)) / (2 * reach + 1) for k in (0, 1)) for i in range(n)]
    return _resample(points)


def _straightest(points):
    """Where the grid fits best: the least bend from 25 metres before the line to 45 behind it."""
    h, n = _headings(points), len(points)
    return min(range(0, n, 3), key=lambda i: max(abs(wrap(h[(i + j) % n] - h[i])) for j in range(-25, 46, 5)))


class Course:
    def __init__(self, number, name, half_width, corners, laps, scenery, landmark, flocks=4, herd=(3, 4), pads=0, puddles=0, ramps=0,
                 hazards=(), wind=False, grip=1.0, trick=''):
        self.number, self.name, self.half_width, self.laps, self.grip = number, name, half_width, laps, grip
        self.trick, self.wind = trick, wind
        self.points, self.length = _curve(corners)
        if number:                                       # the first course keeps the line its lap records were driven on
            points, _ = _smooth(self.points)
            start = _straightest(points)
            self.points, self.length = _resample(points[start:] + points[:start])
        self.count = len(self.points)
        self.headings = _headings(self.points)
        self._cells = {}
        for x, z in self.points[::3]:
            self._cells.setdefault((int(x // 16), int(z // 16)), []).append((x, z))
        r = random.Random(1716 + number)
        self._things(r, pads, puddles, ramps, flocks, herd)
        self._hazards(random.Random(77 + number), hazards)
        self.landmark = landmark if type(landmark) is tuple else (landmark, *self._open_place(landmark))
        self.scenery = self._scenery(random.Random(1716 + number), scenery)
        kind, x, z, h = self.landmark
        # What karts bounce off: x, z, radius.
        self.solid = [(x, z, STOPS[k] * size) for k, x, z, size in self.scenery] + \
                     [(x + math.sin(h) * d, z + math.cos(h) * d, radius) for d, radius in BUILDINGS[kind][0]]
        self._stops = {}
        for x, z, radius in self.solid:
            reach = radius + .7
            for i in range(int((x - reach) // 8), int((x + reach) // 8) + 1):
                for j in range(int((z - reach) // 8), int((z + reach) // 8) + 1):
                    self._stops.setdefault((i, j), []).append((x, z, radius))

    # ---- the line ---------------------------------------------------------
    def place(self, s, side=0.0):
        """Point and heading s metres along the course, side metres to the right of its middle."""
        f = s / self.length * self.count % self.count
        i, t = int(f) % self.count, f % 1
        (ax, az), (bx, bz) = self.points[i], self.points[(i + 1) % self.count]
        h = self.headings[i] + wrap(self.headings[(i + 1) % self.count] - self.headings[i]) * t
        return ax + (bx - ax) * t + math.cos(h) * side, az + (bz - az) * t - math.sin(h) * side, h

    def locate(self, x, z, near=None, window=25):
        """Metres along the course and metres right of its middle; near keeps a kart from jumping to another part."""
        n, points = self.count, self.points
        if near is None:
            tries = range(n)
        else:
            middle = int(near / self.length * n)
            tries = range(middle - window, middle + window + 1)
        i = min(tries, key=lambda k: (points[k % n][0] - x) ** 2 + (points[k % n][1] - z) ** 2) % n
        px, pz = points[i]
        h = self.headings[i]
        along = (x - px) * math.sin(h) + (z - pz) * math.cos(h)
        return (i / n * self.length + along) % self.length, (x - px) * math.cos(h) - (z - pz) * math.sin(h)

    def ahead(self, s, of):
        """Metres from `of` to s along the course, negative when s is behind."""
        return (s - of + self.length / 2) % self.length - self.length / 2

    def stops(self, x, z):
        """Solid things close enough to touch a kart here."""
        return self._stops.get((int(x // 8), int(z // 8)), ())

    # ---- what stands around it ----------------------------------------------
    def _clear(self, x, z, room):
        reach = int(room // 16) + 1
        a, b = int(x // 16), int(z // 16)
        return all((px - x) ** 2 + (pz - z) ** 2 > room * room for i in range(a - reach, a + reach + 1) for j in range(b - reach, b + reach + 1)
                   for px, pz in self._cells.get((i, j), ()))

    def _open_place(self, kind):
        """The widest open spot beside the course that shows the building to passing karts."""
        yard, best = BUILDINGS[kind][1], None
        for i in range(-9, 10):
            for j in range(-9, 10):
                x, z = i * 10.0, j * 10.0
                room = next((k for k in range(44, 8, -3) if self._clear(x, z, k)), 0)
                worth = -abs(room - (self.half_width + yard + 2)) - (abs(x) + abs(z)) / 60
                if room >= self.half_width + yard - 3 and (best is None or worth > best[0]):
                    best = worth, x, z
        _, x, z = best
        s, _ = self.locate(x, z)
        return x, z, round(self.place(s)[2], 3)

    def _scenery(self, r, wanted):
        """Plants, stones and posts: kind, x, z, size."""
        out, (_, lx, lz, _) = [], self.landmark
        yard = BUILDINGS[self.landmark[0]][1]
        for kind, count, *how in wanted:
            if kind == 'skep':                           # a row of bee skeps beside the start
                for i in range(count):
                    x, z, _ = self.place(26 + i * 2.2, 9.0)
                    out.append(('skep', x, z, 1.0))
                continue
            gap, low, high = how
            if kind in ('post', 'lantern'):              # stand in even steps along both sides
                for i in range(count):
                    s = self.length * (i + .5) / count
                    x, z, _ = self.place(s, (self.half_width + gap - 5) * (1 if i % 2 else -1))
                    if self._clear(x, z, self.half_width + gap - 5.6) and math.hypot(x - lx, z - lz) > yard:
                        out.append((kind, x, z, high))
                continue
            done = tries = 0
            while done < count and tries < 20000:
                tries += 1
                s, side = r.uniform(0, self.length), r.choice((-1, 1)) * (gap + r.expovariate(1 / 9))
                x, z, _ = self.place(s, side)
                if max(abs(x), abs(z)) > SIZE / 2 - 6 or not self._clear(x, z, gap) or math.hypot(x - lx, z - lz) < yard \
                        or any(math.hypot(x - o[1], z - o[2]) < 3.2 for o in out):
                    continue
                out.append((kind, x, z, r.uniform(low, high)))
                done += 1
        return out

    def _things(self, r, pads, puddles, ramps, flocks, herd):
        """Boxes, coins, ramps, boost strips, puddles and flocks as metres along the course and metres beside its middle."""
        self.pads, self.puddles, self.ramps = [], [], []
        if not self.number:
            rows, wide = (.14, .37, .6, .83), 3.3
            coins = ((.05, 0, .5), (.21, -2.5, 0), (.29, 2.5, -.6), (.45, 0, .9), (.53, 3, 0), (.68, -3, .7), (.76, 1.5, 0), (.91, 0, -.8))
            # Where flocks cross: part of the course, sheep, seconds for one crossing and back, start.
            self.flocks_at = ((.10, 3, 19.0, 2.0), (.33, 4, 23.0, 11.0), (.56, 3, 21.0, 5.0), (.79, 4, 25.0, 17.0))
        else:
            n, wide = max(4, round(self.length / 185)), .6 * self.half_width
            rows = [(i + .55) / n for i in range(n)]
            edge, coins = self.half_width - 2.3, []
            for i in range(9):
                side = r.uniform(-edge, edge)
                coins.append(((i + .25 + r.uniform(0, .2)) / 9, side * .7, r.choice((-1, 0, 1)) * r.uniform(.2, .3) * edge))
            self.flocks_at = tuple(((i + .8) / flocks % 1, r.randint(*herd), r.uniform(18, 26), r.uniform(0, 20)) for i in range(flocks))
        self.boxes = [(f * self.length, side) for f in rows for side in (-wide, 0.0, wide)]
        self.coins = [(f * self.length + i * 3.0, side + bend * (i - 2)) for f, side, bend in coins for i in range(5)]
        taken = [s for s, _ in self.boxes[::3]] + [f * self.length for f, *_ in self.flocks_at]
        free = lambda s, room: 45 < s < self.length - 25 and all(abs(self.ahead(s, t)) > room for t in taken)
        bend = lambda s: max(abs(wrap(self.place(s + d)[2] - self.place(s)[2])) for d in (12, 24, 36))
        for s in sorted((s for s in range(60, int(self.length) - 60, 5)), key=bend):
            if len(self.ramps) < ramps and all(not -16 < self.ahead(t, s) < RAMP + GAP + 12 for t in taken) and all(abs(self.ahead(s, t)) > 90 for t in self.ramps):
                self.ramps.append(float(s))              # a ramp and the water behind it, on the straightest stretches
        taken += [s + d for s in self.ramps for d in (-8, 4, 16)]
        for s in sorted((s for s in range(0, int(self.length), 7) if free(s, 14)), key=bend):
            if len(self.pads) < pads and free(s, 14):    # boost strips lie where the course runs straight
                self.pads.append((float(s), r.uniform(-1, 1) * (self.half_width - 2.4)))
                taken += [s, s + 25]
        tries = 0
        while len(self.puddles) < puddles and tries < 4000:
            tries += 1
            s = r.uniform(0, self.length)
            if free(s, 9):
                self.puddles.append((s, r.uniform(-1, 1) * (self.half_width - 1.9), r.uniform(1.3, 1.8)))
                taken.append(s)

    # ---- what rolls, drives and flies --------------------------------------
    def _hazards(self, r, wanted):
        """Kind, place along the course, seconds for one way across or its own speed, and start of every moving hazard."""
        self.hazards = []
        busy = [s + 8 for s in self.ramps] + [f * self.length for f, *_ in self.flocks_at]
        for kind, count in wanted:
            for i in range(count):
                s = self.length * (i + r.uniform(.3, .7)) / count
                if kind in ACROSS:                       # not into the landing of a jump or a flock
                    tries = [s + d * k for d in range(0, 60, 4) for k in (1, -1)]
                    s = next((q for q in tries if 40 < q % self.length < self.length - 20 and all(abs(self.ahead(q, b)) > 22 for b in busy)), s)
                    busy.append(s)
                pace = {'tractor': 8.0, 'swarm': 6.0}.get(kind) or r.uniform(4.2, 6.0)
                self.hazards.append((kind, s % self.length, pace, r.uniform(0, 12)))

    def moving(self, t):
        """Kind, metres along, metres beside, direction to the right (1, -1) or forward (0) of every hazard at time t."""
        out = []
        for kind, s, pace, start in self.hazards:
            if kind in ACROSS:
                wide, u = self.half_width + 3.0, (t + start) / pace % 2
                out.append((kind, s, wide * (2 * u - 1 if u < 1 else 3 - 2 * u), 1 if u < 1 else -1))
            elif kind == 'whirl':
                out.append((kind, (s + 9 * math.sin(t * .5 + start)) % self.length, (self.half_width - 1.4) * math.sin(t * .83 + start), 0))
            else:
                out.append((kind, (s + pace * t) % self.length, (self.half_width - 2.0) * math.sin(t * (.35 if kind == 'tractor' else .8) + start), 0))
        return out

    def gust(self, t):
        """Strength of the sandstorm, -1 to 1 metres beside the course; it announces itself by growing."""
        if not self.wind:
            return 0.0
        u = t / 11 % 2
        return max(0.0, math.sin(math.pi * min(1, (u % 1) / .45))) * (1 if u < 1 else -1)

    # ---- sheep ------------------------------------------------------------
    def flocks(self, t):
        """Metres along the course, metres beside its middle and direction (1, -1 or 0) of every Heidschnucke."""
        out = []
        for f, count, period, start in self.flocks_at:
            for i in range(count):
                u = ((t + start - i * .9) / period) % 1
                # Graze on one side, cross, graze on the other side, cross back.
                across = -1 if u < .22 else -1 + (u - .22) / .28 * 2 if u < .5 else 1 if u < .72 else 1 - (u - .72) / .28 * 2
                out.append(((f * self.length + (i - 1) * 2.1) % self.length, across * (self.half_width + 3.5), 0 if u < .22 or .5 <= u < .72 else 1 if u < .5 else -1))
        return out

    def sheep(self, t):
        """x, z, heading and walking (0 or 1) of every Heidschnucke at time t."""
        out = []
        for s, side, way in self.flocks(t):
            x, z, h = self.place(s, side)
            out.append((x, z, wrap(h + (math.pi / 2 if way > 0 or not way and side < 0 else -math.pi / 2)), abs(way)))
        return out


COURSES = (
    Course(0, 'HEATHER FARM', 5.5, ((-85, -30), (-88, 22), (-70, 66), (-28, 78), (2, 50), (22, 18), (52, 22), (62, 58), (90, 62),
           (98, 20), (88, -28), (56, -48), (34, -22), (4, -26), (-6, -62), (-38, -84), (-72, -72)),
           laps=4, hazards=(('tractor', 1),), trick='WATCH OUT FOR THE TRACTOR', landmark=('farm', -46.0, 12.0, 2.2),
           scenery=(('birch', 60, 9.5, .85, 1.35), ('juniper', 95, 8, .7, 1.4), ('boulder', 26, 7.6, .6, 1.3), ('skep', 6))),
    Course(1, 'SHEEP MEADOW', 6.5, ((-84, -34), (-92, 14), (-64, 58), (-14, 58), (30, 82), (80, 72), (94, 28), (62, 2), (22, -2),
           (20, -34), (62, -50), (54, -88), (6, -90), (-46, -80)),
           laps=4, flocks=5, herd=(5, 6), pads=2, ramps=1, trick='BIG FLOCKS ARE CROSSING', landmark='fold',
           scenery=(('birch', 45, 11, .9, 1.4), ('juniper', 40, 10, .6, 1.1), ('boulder', 14, 9, .5, 1.0), ('bale', 16, 10, .8, 1.1))),
    Course(2, 'PIETZMOOR', 4.8, ((-92, -50), (-96, -8), (-66, 12), (-70, 50), (-94, 78), (-58, 98), (-28, 72), (-26, 32), (4, 14),
           (34, 34), (30, 74), (62, 94), (92, 70), (78, 34), (92, 0), (66, -26), (28, -22), (4, -48),
           (24, -84), (-12, -98), (-34, -66), (-60, -84)),
           laps=3, flocks=2, puddles=10, ramps=2, trick='JUMP THE WATER   STAY OUT OF THE PUDDLES', landmark='tower',
           scenery=(('birch', 70, 9, .6, 1.0), ('pine', 45, 9.5, .6, 1.0), ('post', 40, 6.6, .8, 1.1))),
    Course(3, 'GOLDEN BIRCHES', 5.5, ((-60, -70), (-94, -40), (-84, 6), (-46, 18), (-54, 56), (-90, 72), (-70, 100), (-20, 92), (4, 58),
           (38, 46), (56, 80), (92, 84), (100, 44), (72, 14), (30, 8), (24, -24), (62, -34), (96, -60),
           (66, -92), (16, -84), (-16, -54)),
           laps=3, flocks=3, pads=3, hazards=(('whirl', 4),), trick='WHIRLWINDS THROW YOU INTO THE AIR', landmark='dolmen',
           scenery=(('goldbirch', 125, 9, .9, 1.5), ('juniper', 30, 9, .6, 1.1), ('boulder', 26, 8, .6, 1.3))),
    Course(4, 'TOTENGRUND', 5.5, ((-96, -10), (-74, 38), (-88, 80), (-46, 94), (-22, 56), (-34, 16), (4, -2), (26, 34), (18, 78),
           (54, 96), (92, 70), (70, 30), (92, -8), (80, -54), (38, -44), (18, -82), (-26, -92), (-40, -50),
           (-78, -54)),
           laps=3, flocks=3, pads=2, ramps=3, hazards=(('rock', 3),), trick='THREE JUMPS   ROLLING BOULDERS', landmark='fold',
           scenery=(('juniper', 150, 8.2, .8, 1.8), ('birch', 20, 10, .8, 1.2), ('boulder', 24, 8, .6, 1.3))),
    Course(5, 'POTATO FIELDS', 6.0, ((-90, -70), (-90, -20), (-90, 40), (-76, 84), (-34, 84), (-26, 44), (-26, 6), (4, -6), (24, 18),
           (24, 62), (42, 88), (84, 84), (92, 46), (88, 0), (88, -48), (68, -82), (22, -82), (4, -52),
           (-24, -48), (-44, -78), (-68, -92)),
           laps=3, flocks=2, pads=4, hazards=(('tractor', 2), ('roller', 4)), trick='TRACTORS AND ROLLING HAY BALES', landmark='mill',
           scenery=(('bale', 60, 9, .9, 1.3), ('birch', 40, 11, .8, 1.3), ('post', 30, 8, .9, 1.2))),
    Course(6, 'BEE GARDEN', 5.0, ((-60, -20), (-78, 14), (-52, 40), (-62, 74), (-22, 86), (-6, 54), (24, 42), (48, 68), (82, 52),
           (72, 16), (40, 6), (46, -26), (78, -46), (54, -76), (18, -62), (-2, -30), (-30, -54), (-62, -62)),
           laps=4, flocks=2, pads=3, hazards=(('swarm', 4),), trick='BEES MAKE YOU WOBBLE', landmark='apiary',
           scenery=(('birch', 50, 9.5, .8, 1.2), ('juniper', 45, 8, .6, 1.1), ('hive', 46, 7.6, .9, 1.3))),
    Course(7, 'PINE FOREST', 5.0, ((-94, 20), (-86, 66), (-48, 92), (-10, 74), (-14, 34), (-46, 22), (-52, -10), (-18, -20), (14, 2),
           (24, 42), (26, 84), (64, 96), (94, 66), (66, 38), (60, 2), (94, -20), (88, -66), (48, -70),
           (30, -38), (2, -56), (-10, -92), (-54, -88), (-60, -50), (-94, -32)),
           laps=3, flocks=2, pads=2, puddles=4, ramps=1, hazards=(('log', 5),), trick='LOGS ROLL ACROSS THE COURSE', landmark='cabin',
           scenery=(('pine', 175, 8.6, .9, 1.6), ('boulder', 20, 8, .6, 1.2))),
    Course(8, 'SAND DUNES', 7.0, ((-88, -44), (-98, 0), (-80, 50), (-36, 58), (-14, 94), (36, 92), (50, 50), (90, 34), (98, -14),
           (60, -30), (16, -8), (-22, -6), (-20, -44), (24, -56), (20, -94), (-36, -92), (-64, -78)),
           laps=3, flocks=2, pads=3, ramps=2, wind=True, trick='SANDSTORMS PUSH YOU SIDEWAYS', landmark='dolmen',
           scenery=(('pine', 45, 11, .6, 1.1), ('juniper', 40, 10, .6, 1.2), ('boulder', 50, 9.5, .6, 1.6))),
    Course(9, 'WINTER HEATH', 6.5, ((-80, -66), (-98, -20), (-76, 24), (-92, 66), (-52, 92), (-20, 60), (16, 36), (36, 72), (80, 86),
           (98, 42), (78, 2), (94, -40), (66, -80), (28, -62), (14, -22), (-18, -26), (-24, -66), (-48, -90)),
           laps=3, flocks=2, pads=2, grip=.62, hazards=(('snowball', 6),), trick='SLIPPERY ICE   GIANT SNOWBALLS', landmark='snowfarm',
           scenery=(('snowpine', 120, 9.5, .8, 1.5), ('snowball', 40, 9, .8, 1.4))),
    Course(10, 'WILSEDER BERG', 5.5, ((-98, -60), (-98, -14), (-72, 16), (-94, 50), (-86, 92), (-40, 96), (-28, 60), (-38, 22), (-10, -4),
           (24, 12), (18, 50), (8, 92), (50, 102), (66, 64), (98, 50), (96, 4), (62, -10), (46, -42),
           (82, -62), (70, -98), (26, -94), (4, -58), (-30, -40), (-52, -66), (-70, -94)),
           laps=3, flocks=2, pads=3, puddles=3, ramps=3, hazards=(('rock', 3), ('whirl', 2)), trick='THE FINAL   EVERYTHING AT ONCE', landmark='summit',
           scenery=(('juniper', 70, 8.4, .8, 1.6), ('pine', 50, 9.5, .8, 1.3), ('lantern', 60, 6.8, 1.0, 1.0))),
)
# Three cups of four races and one over everything.
CUPS = (('HEATHER CUP', (0, 1, 2, 3)), ('SHEPHERD CUP', (4, 5, 6, 7)), ('SUMMIT CUP', (8, 9, 0, 10)), ('FULL CUP', tuple(range(11))))
