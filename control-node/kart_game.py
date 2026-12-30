"""Heide Kart: four karts, four walls, cups over eleven courses through the heath.

Every wall belongs to one kart and follows it. Karts without a person are
driven by the computer with the same rules. Pure rules: no network, no drawing.
"""
import math
import random

from leaderboard import NAME_LENGTH, Leaderboard
from space_game import WHEEL, stick
from shared.heide_track import COURSES, CUPS, GAP, PODIUM_AT, PODIUM_BACK, PODIUM_SIDE, RAMP, TOUCH, wrap

WALLS = (180, 0, 90, 270)               # joining order: front, back, then the curtains
TOP, PULL, BRAKE, REVERSE, TURN = 21.0, 9.0, 24.0, -5.0, 1.95
COAST = 5.0                              # rolling out without gas
DRIFT_FROM, SPARKS = 11.0, ((.8, .7), (1.7, 1.3))      # slowest drift; seconds of drifting and the boost they earn
SAND, BOOST, BOOST_S = 9.5, 31.0, 1.7   # top speed beside the course, with the boost, and how long
KART_R, SPIN_S, SAFE_S = 1.05, 1.25, 2.4
CROWD = (18, 24)                        # computer karts swing this far around a point this far behind the leading person
WAITS = .8                              # slowest computer kart, as part of the top speed
MAX_COINS, COIN_SPEED, COIN_BACK_S, BOX_BACK_S = 10, .012, 9.0, 5.0
SHOT_SPEED, SHOT_S, MAX_DUNG = 42.0, 3.5, 16
LOBBY_S, INTRO_S, GRID_S, RESULT_S, STANDINGS_S, PODIUM_S, NAME_S = 15.0, 4.5, 3.6, 9.0, 8.0, 12.0, 45.0
BOARD_S, PAGE_S = 14.0, 3.5              # shortest time for the lists, and for one page of them
DEMO_AFTER_S, IDLE_S, LAST_S, RACE_MAX_S, POP_S = 20.0, 60.0, 40.0, 420.0, 1.3
PUDDLE, PAD_S = 11.0, .9                 # top speed in a puddle, boost from a strip
AIR_S, STUNT_S, DIZZY_S = .95, .9, 2.2   # longest jump, boost for a stunt in the air, and how long bees disturb
CUP_POINTS = (10, 6, 3, 1)
PLACE_POINTS, HIT_POINTS, COIN_POINTS = (500, 300, 200, 100), 50, 10
ITEMS = ('', 'potato', 'honey', 'dung')
DRIVER = ('SHEPHERD', 'BEEKEEPER', 'SHEEP', 'WOLF')
PLACE = ('1ST', '2ND', '3RD', '4TH')


def clock(seconds):
    return f'{int(seconds // 60)}:{seconds % 60:05.2f}'


class KartGame:
    def __init__(self, seed=None, board=None):
        self.board = board or Leaderboard()
        self.random = random.Random(seed)
        self.time = 0.0
        self.crew = {}                                  # controller -> its sticks and its wall
        self.course, self.choice, self.shown = COURSES[0], 0, 0
        self._new_cup()
        self._reset()

    # ---- the cup ---------------------------------------------------------
    def _new_cup(self):
        """Points and best laps belong to the wall: whoever takes over its kart carries on with them."""
        name, courses = CUPS[self.choice]
        self.cup = {'name': name, 'courses': courses, 'race': 0, 'points': dict.fromkeys(WALLS, 0), 'score': dict.fromkeys(WALLS, 0),
                    'laps': {wall: {} for wall in WALLS}, 'order': list(WALLS)}

    def _to_race(self, number):
        self.course = COURSES[number]
        self._line_up()
        self._to('intro')

    def _next(self):
        """The course after this one, so that every projector can get it ready."""
        if self.demo:
            return (self.course.number + 1) % len(COURSES)
        later = self.cup['courses'][self.cup['race'] + (self.phase not in ('wait', 'lobby')):]
        return later[0] if later else CUPS[self.choice][1][0]

    def _count_race(self):
        """Cup points for this race; a tie goes to the better place just now."""
        cup = self.cup
        for kart in self.karts:
            cup['points'][kart['wall']] += CUP_POINTS[kart['place']]
            cup['score'][kart['wall']] += kart['points']
        order = sorted(self.karts, key=lambda k: (-cup['points'][k['wall']], k['place']))
        cup['order'] = [k['wall'] for k in order]

    def _podium(self):
        """The whole cup counts now: the karts stand on the podium in its order."""
        for kart in self.karts:
            kart['place'] = self.cup['order'].index(kart['wall'])
            far, side = PODIUM_AT + PODIUM_BACK[kart['place']], PODIUM_SIDE[kart['place']]
            x, z, h = self.course.place(far, side)
            kart.update(x=x, z=z, h=h, cam=h, far=far, side=side, v=0.0, rate=0.0, steer=0.0, drift=0, charge=0.0, spin=-9.0, boost=-9.0, wide=0.0)
        self.shots, self.dung = [], []
        self._to('podium')

    def _reset(self):
        self.demo = False
        self.crew.clear()
        self._new_cup()
        self._line_up()
        self._to('wait')

    def _to(self, phase):
        self.phase, self.phase_at = phase, self.time
        for p in self.crew.values():
            p['tap'] = p['done'] = False                 # presses from before do not count

    def _line_up(self):
        self.karts, self.shots, self.dung = [], [], []
        self.coins, self.boxes = [-99.0] * len(self.course.coins), [-99.0] * len(self.course.boxes)
        self.first_home, self.flock, self.crossing, self.moving, self.gust = None, [], [], [], 0.0
        for i, wall in enumerate(self.cup['order']):     # the leader of the cup starts in front
            back, side = 5.0 + 3.6 * i, (-2.2, 2.2)[i % 2]
            x, z, h = self.course.place(-back, side)
            self.karts.append({
                'wall': wall, 'x': x, 'z': z, 'h': h, 'cam': h, 'v': 0.0, 'rate': 0.0, 'steer': 0.0, 'far': -back, 'side': side,
                'coins': 0, 'item': 0, 'item_at': 0.0, 'boost': -9.0, 'drift': 0, 'charge': 0.0, 'hop': -9.0, 'wide': 0.0, 'spin': -9.0, 'safe': -9.0, 'hits': 0, 'home': None, 'place': i,
                'points': 0, 'laps': 0, 'lap_at': 0.0, 'best': None, 'pops': [], 'wrong': 0.0, 'air': (-9.0, 0.0), 'stunt': False, 'dizzy': -9.0, 'splash': -9.0, 'mine': None, 'entry': None,
                'lane': self.random.uniform(-2, 2), 'skill': self.random.uniform(.9, .985), 'use': 0.0, 'cruise': TOP, 'turn': 2.1 * i + self.random.uniform(-.5, .5), 'stuck': 0.0, 'mark': -back, 'tries': 0, 'free': -back, 'gas': False, 'brake': False, 'back': 0.0, 'held': False})

    # ---- people ----------------------------------------------------------
    def _driver(self, kart):
        return next((p for p in self.crew.values() if p['wall'] == kart['wall']), None)

    def _kart(self, wall):
        return next(k for k in self.karts if k['wall'] == wall)

    def control(self, key, x=0.0, y=0.0, x2=0.0, y2=0.0, fire=False, join=False, swap=False, throw=None, drift=False, gas=None, brake=False):
        """A is gas in a race and confirms everywhere else, so the throwing button is separate.

        gas None is a phone without pedals: it drives by itself, pulling the stick back brakes.
        """
        throw = fire if throw is None else throw
        press = throw if gas is None else gas
        p = self.crew.get(key)
        if p is None:
            taken = {q['wall'] for q in self.crew.values()}
            free = [w for w in WALLS if w not in taken]
            if not (fire or join) or not free:
                return
            if self.demo or self.phase == 'wait':
                self.demo = False
                self._new_cup()
                self._line_up()
                self._to('lobby')
            p = self.crew[key] = {'wall': free[0], 'stick': (0.0, 0.0), 'fire': True, 'join': True, 'swap': True, 'throw': True, 'press': True, 'drift': False,
                                  'tap': False, 'done': False, 'thrown': 0, 'gas': None, 'brake': False, 'seen': self.time, 'since': self.time, 'way': 0}
        p['stick'], p['gas'], p['brake'] = stick(x, y), gas, brake
        way = 0 if abs(p['stick'][0]) < .55 else 1 if p['stick'][0] > 0 else -1
        if self.phase == 'lobby' and way and not p['way'] and self.time - p['since'] > .3:
            self.choice = (self.choice + way) % len(CUPS)          # one step per push; everybody gets time to look
            self._new_cup()
            self.phase_at = self.time
        p['way'] = way
        p['tap'] |= bool(throw) and not p['throw'] if self.phase in ('grid', 'race') else bool(press) and not p['press']
        p['done'] |= bool(join) and not p['join']
        if swap and not p['swap'] and self.phase == 'lobby':
            taken = {q['wall'] for q in self.crew.values()}
            order = WALLS[WALLS.index(p['wall']) + 1:] + WALLS[:WALLS.index(p['wall'])]
            p['wall'] = next((w for w in order if w not in taken), p['wall'])
        p['press'] = bool(press)
        p['fire'], p['throw'], p['drift'], p['join'], p['swap'] = bool(fire), bool(throw), bool(drift), bool(join), bool(swap)
        if any(p['stick']) or fire or gas or throw or brake or drift or join or swap:
            p['seen'] = self.time

    def leave(self, key):
        self.crew.pop(key, None)                         # the computer drives on

    # ---- the race --------------------------------------------------------
    def step(self, dt):
        self.time += dt
        for key in [k for k, p in self.crew.items() if self.time - p['seen'] > IDLE_S]:
            del self.crew[key]
        waited = self.time - self.phase_at
        if self.phase == 'wait' and waited > DEMO_AFTER_S:
            self.demo = True
            self._to_race(self.shown)
        elif self.phase != 'wait' and not self.demo and not self.crew:
            self._reset()
        elif self.phase == 'lobby':
            if waited > LOBBY_S or len(self.crew) == len(WALLS) and waited > 2 or \
                    waited > 1 and any(p['done'] or p['tap'] for p in self.crew.values()):
                self._to_race(self.cup['courses'][0])
        elif self.phase == 'intro' and waited > INTRO_S:
            self._to('grid')
        elif self.phase == 'grid' and waited > GRID_S:
            self._to('race')
            for kart in self.karts:
                kart['lap_at'] = self.time
        elif self.phase == 'race':
            self._race_over()
        elif self.phase == 'result' and (waited > RESULT_S or waited > 3 and self._pressed()):
            self._after_result()
        elif self.phase == 'standings' and (waited > STANDINGS_S or waited > 2 and self._pressed()):
            self.cup['race'] += 1
            self._to_race(self.cup['courses'][self.cup['race']])
        elif self.phase == 'podium' and (waited > PODIUM_S or waited > 5 and self._pressed()):
            self._to_names()
        elif self.phase == 'name':
            self._write_names()
        elif self.phase == 'board':
            if waited > 1.5 and self._pressed():
                self._new_cup()
                self._line_up()
                self._to('lobby')
            elif waited > max(BOARD_S, PAGE_S * len(self.cup['courses'])):
                self._reset()
        if self.phase in ('race', 'result'):
            self._things()
        self.flock = self.course.sheep(self.time)
        self.crossing = [(s, side) for s, side, _ in self.course.flocks(self.time + .8)] if self.phase in ('race', 'result') else []
        self.moving = self.course.moving(self.time)
        self.gust = self.course.gust(self.time) if self.phase in ('race', 'result') else 0.0
        if self.phase in ('race', 'result'):             # where they will be when a kart arrives
            self.crossing += [(s, side) for _, s, side, _ in self.course.moving(self.time + .7)]
        for kart in self.karts:
            self._drive(kart, dt)
        if self.phase in ('race', 'result'):
            self._bumps()
            self._places()
        for p in self.crew.values():
            if self.phase == 'race':
                p['tap'] = p['done'] = False

    def _pressed(self):
        return any(p['tap'] or p['done'] for p in self.crew.values())

    def _race_over(self):
        people = [k for k in self.karts if self._driver(k)]
        for kart in self.karts:
            if kart['home'] is None and kart['far'] >= (kart['laps'] + 1) * self.course.length:
                lap, kart['lap_at'] = self.time - kart['lap_at'], self.time
                kart['laps'] += 1
                person = self._driver(kart)
                own = person and person['since'] <= kart['lap_at'] - lap       # driven from line to line by the same person
                record = own and self.board.rank(lap, ('lap', self.course.name)) == 1 and lap < self.cup['laps'][kart['wall']].get(self.course.name, 999)
                kart['best'] = min(lap, kart['best'] or lap)
                if own:
                    laps = self.cup['laps'][kart['wall']]
                    laps[self.course.name] = min(lap, laps.get(self.course.name, lap))
                self._pop(kart, f"{'LAP RECORD ' if record else 'LAP '}{clock(lap)}", 2 if record else 5)
            if kart['home'] is None and kart['far'] >= self.course.laps * self.course.length:
                kart['home'] = self.time - self.phase_at
                kart['place'] = sum(k['home'] is not None for k in self.karts) - 1
                if self.first_home is None and (kart in people or self.demo):
                    self.first_home = self.time
        late = self.first_home is not None and self.time - self.first_home > LAST_S
        waiting = people if people else self.karts
        if all(k['home'] is not None for k in waiting) or late or self.time - self.phase_at > RACE_MAX_S:
            self._places()
            for kart in self.karts:
                par = self.course.laps * self.course.length / TOP        # seconds at top speed all the way
                pace = max(0, min(600, round(200 * (3 - 2 * kart['home'] / par) + 200))) if kart['home'] is not None else 0
                kart['points'] = PLACE_POINTS[kart['place']] + pace + HIT_POINTS * kart['hits'] + COIN_POINTS * kart['coins']
            self._count_race()
            self._to('result')

    def _places(self):
        order = sorted(self.karts, key=lambda k: (k['home'] is None, k['home'] or 0, -k['far']))
        for i, kart in enumerate(order):
            kart['place'] = i

    def _after_result(self):
        if self.demo:                                    # the demo shows one course after the other, for as long as nobody plays
            self.shown = self._next()
            self._new_cup()
            self._to_race(self.shown)
        elif self.cup['race'] + 1 < len(self.cup['courses']):
            self._to('standings')
        else:
            self._podium()

    def _to_names(self):
        writes = bool(self.crew)
        for kart in self.karts:
            if self._driver(kart):
                kart['entry'] = {'name': '', 'at': 0, 'next': 0.0, 'held': 0}
        self._to('name' if writes else 'board')

    def _pop(self, kart, text, colour=6):
        kart['pops'] = [p for p in kart['pops'] if self.time - p['at'] < POP_S][-2:] + [{'at': self.time, 'text': text, 'colour': colour}]

    def _list(self, by):
        """Heading and lines of a list of all time."""
        mine = [k['mine'] for k in self.karts if k['mine'] is not None]
        lap = by[0] == 'lap'
        lines = [(by[1], 5.8, 1.5, 0), ('FASTEST LAPS EVER' if lap else 'MOST POINTS EVER', 3.8, 1.0, 5)]
        for n, (place, e) in enumerate(self.board.rows(by, mine)):
            value = clock(e['laps'][by[1]]) if lap else str(e['score'])
            lines.append((f"{place} {e['name']:<{NAME_LENGTH}} {value:>7}", 1.7 - 1.7 * n, 1.15, 6 if any(e is m for m in mine) else 5))
        return lines if len(lines) > 2 else lines + [('NOBODY YET   BE THE FIRST', .5, 1.2, 6)]

    # ---- driving ---------------------------------------------------------
    def _drive(self, kart, dt):
        person = self._driver(kart)
        moving = self.phase in ('race', 'result')
        if moving and person and kart['home'] is None and self.phase == 'race':
            x, y = person['stick']
            use, slide = person['tap'], person['drift']
        elif moving:
            x, y, use, slide = self._bot(kart, dt)
        else:
            x = y = 0.0
            use = slide = False
        gas, brake = moving, y < -.35
        if person and kart['home'] is None and self.phase in ('grid', 'race') and person['gas'] is not None:
            gas, brake = person['gas'], brake or person['brake']
        kart['gas'], kart['brake'] = gas and not brake, brake
        top = SAND if abs(kart['side']) > self.course.half_width + .6 else TOP * (1 + COIN_SPEED * kart['coins'])
        flying = self._flying(kart)
        wet = not flying and any(abs(self.course.ahead(s, kart['far'])) < r and abs(side - kart['side']) < r + .3 for s, side, r in self.course.puddles)
        if self.phase == 'race' and kart['home'] is None and top > SAND:
            top *= self._pace(kart)
        if any(2 < o['far'] - kart['far'] < 9 and abs(o['side'] - kart['side']) < 1.3 for o in self.karts):
            top *= 1.07                                  # slipstream
        pushed = self.time < kart['boost']
        if pushed:
            top = BOOST if abs(kart['side']) <= self.course.half_width + .6 else TOP
        for s in () if flying else self.course.ramps:
            on = self.course.ahead(kart['far'], s)
            if abs(kart['side']) < self.course.half_width + .8:
                if 0 <= on < RAMP and kart['v'] > 3:
                    kart['air'], kart['stunt'], flying = (self.time, AIR_S * min(1.15, kart['v'] / TOP)), False, True
                    kart['drift'], kart['charge'], kart['held'] = 0, 0.0, True       # a new press in the air is the stunt
                elif RAMP <= on < RAMP + GAP:
                    wet = True
                    if self.time - kart['splash'] > 3:
                        self._pop(kart, 'SPLASH', 0)
                    kart['splash'] = self.time
        if wet:
            top = min(top, PUDDLE)
        if self.time < kart['dizzy']:
            x, top = max(-1, min(1, x + .55 * math.sin(self.time * 6))), top * .85
        if kart['home'] is not None:
            top *= .6
        if self.time - kart['spin'] < SPIN_S:
            x, want, pull = 0.0, 0.0, 16.0
        elif not moving:
            want, pull = 0.0, BRAKE
        elif brake:                                      # brake, then back up
            want, pull = (REVERSE, BRAKE if kart['v'] > 0 else PULL)
        elif not gas and not pushed:
            want, pull = 0.0, COAST
        else:
            want, pull = top, 34.0 if pushed else PULL if kart['v'] < top else 15.0
        kart['v'] += max(-pull * dt, min(pull * dt, want - kart['v'])) if not flying else 0.0
        if flying:
            if slide and not kart['held'] and not kart['stunt'] and self.phase == 'race':
                kart['stunt'] = True
                self._pop(kart, 'STUNT', 6)
            kart['held'], x = slide, x * .35
        else:
            if kart['stunt']:                            # a stunt pays off on landing
                kart['stunt'], kart['boost'] = False, max(kart['boost'], self.time + STUNT_S)
            self._slide(kart, x, slide and moving, dt)
        kart['wide'] += ((1.0 if pushed else .35 * max(0, kart['v']) / TOP) - kart['wide']) * min(1, 5 * dt)
        if moving:
            kart['cruise'] += (max(kart['v'], 0) - kart['cruise']) * min(1, dt / 3)
        kart['steer'] += (x - kart['steer']) * min(1, dt * 9)
        grip = max(-1, min(1, kart['v'] / 7)) / (1 + max(0, kart['v'] - TOP) / 30)
        want = TURN * (kart['drift'] * .8 + kart['steer'] * .5 if kart['drift'] else kart['steer']) * grip
        kart['rate'] += (want - kart['rate']) * (1 if self.course.grip == 1 else min(1, 7 * self.course.grip * dt))     # snow answers late
        kart['h'] = wrap(kart['h'] + kart['rate'] * dt)
        kart['x'] += math.sin(kart['h']) * kart['v'] * dt
        kart['z'] += math.cos(kart['h']) * kart['v'] * dt
        if self.gust and kart['v'] > 5:
            way = kart['h'] + math.pi / 2                # the storm pushes everybody to the same side
            kart['x'] += math.sin(way) * self.gust * 2.3 * dt
            kart['z'] += math.cos(way) * self.gust * 2.3 * dt
        kart['cam'] = wrap(kart['cam'] + wrap(kart['h'] - kart['cam']) * min(1, 4.5 * dt))
        for sx, sz, radius in self.course.stops(kart['x'], kart['z']):
            dx, dz = kart['x'] - sx, kart['z'] - sz
            gap = radius + .7
            if abs(dx) < gap and abs(dz) < gap and (d := math.hypot(dx, dz)) < gap:
                d = d or .01
                kart['x'], kart['z'] = sx + dx / d * gap, sz + dz / d * gap
                kart['v'] *= .9 if abs(kart['v']) > 3 else 1
        s, side = self.course.locate(kart['x'], kart['z'], kart['far'] % self.course.length)
        step = self.course.ahead(s, kart['far'])
        kart['far'], kart['side'] = kart['far'] + step, side
        if abs(side) > 24:                               # lost in the heath: back onto the course
            self._bring_back(kart)
        backwards = moving and kart['v'] > 3 and math.cos(kart['h'] - self.course.place(kart['far'])[2]) < -.3
        kart['wrong'] = kart['wrong'] + dt if backwards else 0.0
        if use and kart['item'] and self.phase == 'race' and self.time - kart['item_at'] > .7 and self.time - kart['spin'] > SPIN_S:
            if person:
                person['thrown'] += 1
            self._use(kart)

    def _bring_back(self, kart):
        kart['x'], kart['z'], kart['h'] = self.course.place(kart['far'])
        kart['cam'], kart['side'], kart['v'], kart['safe'] = kart['h'], 0.0, 0.0, self.time
        self._pop(kart, 'BACK ON TRACK', 0)

    def _flying(self, kart):
        start, long = kart['air']
        return self.time - start < long

    def _slide(self, kart, x, held, dt):
        """Hop into a bend, hold the slide, and get the sparks back as a boost."""
        good = kart['v'] > DRIFT_FROM and abs(kart['side']) < self.course.half_width + 1.2 and self.time - kart['spin'] > SPIN_S
        if held and good:
            if not kart['held']:
                kart['hop'] = self.time
            if not kart['drift'] and abs(x) > .3 and self.time - kart['hop'] < .6:
                kart['drift'], kart['charge'] = (1 if x > 0 else -1), 0.0
            if kart['drift']:
                kart['charge'] += dt * (1.15 if x * kart['drift'] > .3 else .75)
        elif kart['drift']:
            earned = [push for need, push in SPARKS if kart['charge'] >= need]
            if good and earned:
                kart['boost'] = max(kart['boost'], self.time + earned[-1])
            kart['drift'], kart['charge'] = 0, 0.0
        kart['held'] = held

    def _pace(self, kart):
        """The rubber band: nobody drives away from the others, and nobody is left behind.

        Computer karts hover around the leading person and take turns in passing;
        people who fall behind get a little faster. It only carries decent drivers:
        the computer never slows below WAITS, so really bad driving still comes last.
        On the last half lap the band loosens and driving decides.
        """
        racing = [k for k in self.karts if k['home'] is None and k is not kart]
        final = max(k['far'] for k in self.karts) > (self.course.laps - .5) * self.course.length
        if self._driver(kart):
            behind = max((k['far'] for k in racing), default=kart['far']) - kart['far']
            return 1 + max(0.0, min(.05 if final else .10, (behind - 8) / 500))
        if not any(self._driver(k) for k in racing):                                   # only computers: stay a bunch
            middle = sum(k['far'] for k in racing) / max(1, len(racing)) if racing else kart['far']
            return kart['skill'] * max(.9, min(1.1, 1 + (middle - kart['far']) / 300))
        lead = max((k for k in racing if self._driver(k)), key=lambda k: k['far'])
        wish = CROWD[0] * math.sin(self.time / 7 + kart['turn']) - CROWD[1] - (10 if final else 0)
        return max(WAITS, min(1.06 if final else 1.24, lead['cruise'] / (TOP * (1 + COIN_SPEED * kart['coins'])) * (1 + (lead['far'] + wish - kart['far']) / 45)))

    def _bot(self, kart, dt):
        lane, v = kart['lane'], max(kart['v'], 0)
        for s, side in self.crossing:
            ahead = self.course.ahead(s, kart['far'])
            if 2 < ahead < 17 and abs(side - lane) < 2 and abs(side) < self.course.half_width:
                lane = side - 3.2 if side > 0 else side + 3.2
        for d in self.dung:
            ahead = self.course.ahead(d['s'], kart['far'])
            if 2 < ahead < 11 and abs(d['side'] - lane) < 1.5 and kart['skill'] > .93:
                lane = d['side'] + (2.4 if d['side'] < 0 else -2.4)
        for s, side, r in self.course.puddles:
            ahead = self.course.ahead(s, kart['far'])
            if 1 < ahead < 14 and abs(side - lane) < r + .8:
                lane = side + (r + 1.3) * (1 if side < 0 else -1)
        x, z, _ = self.course.place(kart['far'] + 6 + v * .42, lane)
        off = wrap(math.atan2(x - kart['x'], z - kart['z']) - kart['h'])
        if kart['back'] > 0:                             # stuck at a tree: back away from it
            kart['back'] -= dt
            return (-1 if off > 0 else 1), -1.0, False, False
        if abs(kart['far'] - kart['mark']) > 2 or self.time - kart['spin'] < SPIN_S + .5:
            kart['mark'], kart['stuck'] = kart['far'], 0.0
        if kart['far'] > kart['free'] + 12:              # only new ground counts, not the way back and forth
            kart['free'], kart['tries'] = kart['far'], 0
        kart['stuck'] += dt
        if kart['stuck'] > 1.6:                          # no way forward, whatever the wheels do
            kart['stuck'], kart['back'], kart['tries'] = 0.0, .9, kart['tries'] + 1
            if kart['tries'] > 2:                        # wedged in: lifted back like everybody who is lost
                kart['back'], kart['tries'] = 0.0, 0
                self._bring_back(kart)
        if self.random.random() < dt / 5:
            edge = min(3.4, self.course.half_width - 1.6)
            kart['lane'] = self.random.uniform(-edge, edge)
        use = False
        if kart['item']:
            if not kart['use']:
                kart['use'] = self.time + self.random.uniform(1.2, 5)
            use = self.time > kart['use']
            if ITEMS[kart['item']] == 'potato' and any(self._driver(k) and k['far'] > (self.course.laps - .4) * self.course.length for k in self.karts):
                use = False                              # people decide the last stretch among themselves
            if use:
                kart['use'] = 0.0
        if self._flying(kart):                           # good drivers do a stunt
            return 0.0, 0.0, use, self.time - kart['air'][0] > .2 and kart['skill'] > .95
        bend = wrap(self.course.place(kart['far'] + 22)[2] - self.course.place(kart['far'] + 3)[2])
        slide = abs(bend) > (.35 if kart['drift'] else .62) and (not kart['drift'] or bend * kart['drift'] > 0)
        x = off * 2.4
        if kart['drift']:                                # the slide turns by itself, the stick corrects
            x = (x - kart['drift'] * .8) * 2
        return max(-1, min(1, x)), 0.0, use, slide

    # ---- things on the course ---------------------------------------------
    def _use(self, kart):
        item, kart['item'] = ITEMS[kart['item']], 0
        if item == 'honey':
            kart['boost'] = self.time + BOOST_S
        elif item == 'potato':
            self.shots.append({'s': kart['far'] + 2.5, 'side': kart['side'], 'wall': kart['wall'], 'at': self.time})
        elif item == 'dung':
            s, side = kart['far'] - 2.6, kart['side']
            x, z, _ = self.course.place(s, side)
            self.dung = self.dung[-MAX_DUNG + 1:] + [{'s': s % self.course.length, 'side': side, 'x': x, 'z': z, 'wall': kart['wall'], 'at': self.time}]

    def _hurt(self, kart, text, by=None):
        if self.time - kart['safe'] < SAFE_S or kart['home'] is not None or self._flying(kart):
            return False
        kart['spin'] = kart['safe'] = self.time
        kart['boost'] = -9.0
        kart['coins'] = max(0, kart['coins'] - 3)
        kart['drift'], kart['charge'] = 0, 0.0
        name = lambda k: DRIVER[WALLS.index(k['wall'])]
        self._pop(kart, text if by in (None, kart) else f'{text} FROM {name(by)}', 1)
        if by is not None and by is not kart:
            by['hits'] += 1
            self._pop(by, f'YOU HIT {name(kart)}', 2)
        return True

    def _things(self):
        now = self.time
        for s, side in self.course.pads:
            for kart in self.karts:
                if self._close(kart, s, side, 1.8) and kart['home'] is None and now - kart['spin'] > SPIN_S:
                    kart['boost'] = max(kart['boost'], now + PAD_S)
        for i, (s, side) in enumerate(self.course.coins):
            if now - self.coins[i] > COIN_BACK_S:
                for kart in self.karts:
                    if self._close(kart, s, side, 1.5) and kart['home'] is None:
                        self.coins[i] = now
                        if kart['coins'] < MAX_COINS:
                            kart['coins'] += 1
                            self._pop(kart, '+1', 6)
                        break
        for i, (s, side) in enumerate(self.course.boxes):
            if now - self.boxes[i] > BOX_BACK_S:
                for kart in self.karts:
                    if self._close(kart, s, side, 1.7) and kart['home'] is None:
                        self.boxes[i] = now
                        if not kart['item']:
                            weights = ((3, 1, 5), (4, 2, 3), (4, 3, 2), (4, 5, 1))[kart['place']]
                            kart['item'], kart['item_at'] = self.random.choices((1, 2, 3), weights)[0], now
                        break
        for shot in self.shots[:]:
            shot['s'] += SHOT_SPEED / 60
            ahead = [(k['far'] - shot['s']) % self.course.length for k in self.karts]
            near = min(((a, k) for a, k in zip(ahead, self.karts) if a < 28 and k['wall'] != shot['wall']), key=lambda t: t[0], default=None)
            want = near[1]['side'] if near else max(-3.5, min(3.5, shot['side']))
            shot['side'] += max(-.16, min(.16, want - shot['side']))
            hit = next((k for k in self.karts if k['wall'] != shot['wall'] and self._close(k, shot['s'], shot['side'], 1.6)), None)
            if hit:
                self._hurt(hit, 'POTATO', self._kart(shot['wall']))
            if hit or now - shot['at'] > SHOT_S:
                self.shots.remove(shot)
        for dung in self.dung[:]:
            for kart in self.karts:
                if not self._flying(kart) and (kart['wall'] != dung['wall'] or now - dung['at'] > 1.5) and math.hypot(kart['x'] - dung['x'], kart['z'] - dung['z']) < 1.45:
                    if self._hurt(kart, 'SHEEP SH@#!T', self._kart(dung['wall'])):
                        self.dung.remove(dung)
                        break
        for kind, s, side, _ in self.moving:
            along, beside = TOUCH[kind]
            for kart in self.karts:
                if abs(kart['side'] - side) > beside or abs(self.course.ahead(kart['far'], s)) > along or kart['home'] is not None or self._flying(kart):
                    continue
                if kind == 'swarm':
                    if now > kart['dizzy'] + .5:
                        self._pop(kart, 'BEES', 6)
                        kart['dizzy'] = now + DIZZY_S
                elif kind == 'whirl':
                    if now - kart['safe'] > SAFE_S:
                        self._pop(kart, 'WHIRLWIND', 0)
                        kart['air'], kart['safe'], kart['stunt'] = (now, 1.3), now, False
                        kart['v'] *= .55
                else:
                    self._hurt(kart, {'roller': 'HAY BALE', 'rock': 'BOULDER', 'log': 'LOG', 'snowball': 'SNOWBALL', 'tractor': 'TRACTOR'}[kind])
        for x, z, _, _ in self.flock:
            for kart in self.karts:
                if not self._flying(kart) and math.hypot(kart['x'] - x, kart['z'] - z) < 1.5 and now - kart['safe'] > SAFE_S:
                    kart['v'] *= .25
                    kart['safe'] = now
                    self._pop(kart, 'BAAA', 5)

    def _close(self, kart, s, side, reach):
        along = self.course.ahead(kart['far'], s)
        return abs(along) < reach and abs(kart['side'] - side) < reach

    def _bumps(self):
        for i, a in enumerate(self.karts):
            for b in self.karts[:i]:
                dx, dz = a['x'] - b['x'], a['z'] - b['z']
                d = math.hypot(dx, dz) or .01
                if d < 2 * KART_R:
                    push = (2 * KART_R - d) / 2
                    for k, way in ((a, 1), (b, -1)):
                        k['x'] += dx / d * push * way
                        k['z'] += dz / d * push * way
                    front, back = (a, b) if a['far'] > b['far'] else (b, a)
                    if back['v'] > front['v']:
                        back['v'], front['v'] = front['v'] * .97, min(BOOST, back['v'])

    # ---- names -----------------------------------------------------------
    def _write_names(self):
        """Everyone writes on the own wall: up and down turn the letter, A takes it, left goes back, Start finishes."""
        waited, open_ = self.time - self.phase_at, False
        for kart in self.karts:
            e, p = kart['entry'], self._driver(kart)
            if e is None or kart['mine'] is not None:
                continue
            finish = p is None or waited > NAME_S
            if p and waited > .8:
                x, y = p['stick']
                way = (0, 0) if max(abs(x), abs(y)) < .55 else (0, 1 if y > 0 else -1) if abs(y) >= abs(x) else (1 if x > 0 else -1, 0)
                back = take = False
                if way == (0, 0):
                    e['held'], e['next'] = 0, 0.0
                elif self.time >= e['next']:
                    e['held'] += 1
                    e['next'] = self.time + (.35 if e['held'] == 1 else .16 if e['held'] < 8 else .08)
                    if way[1]:
                        e['at'] = (e['at'] - way[1]) % len(WHEEL)
                    elif e['held'] == 1:                 # one step per push, sideways never repeats
                        back, take = way[0] < 0, way[0] > 0
                take |= p['tap']
                if back and e['name']:
                    e['at'], e['name'] = WHEEL.index(e['name'][-1]), e['name'][:-1]
                elif take and WHEEL[e['at']] == '<':
                    finish = True
                elif take and len(e['name']) < NAME_LENGTH:
                    e['name'] += WHEEL[e['at']]
                    e['at'] = len(WHEEL) - 1 if len(e['name']) == NAME_LENGTH else 0
                if p['done']:
                    if WHEEL[e['at']] != '<' and e['at'] and len(e['name']) < NAME_LENGTH:
                        e['name'] += WHEEL[e['at']]
                    finish = True
                p['tap'] = p['done'] = False
            if finish:
                kart['mine'] = self.board.add(e['name'] or 'DRIVER', self.cup['score'][kart['wall']], kart['place'] + 1, 1, self.cup['name'],
                                             self.cup['laps'][kart['wall']])
            else:
                open_ = True
        if not open_:
            self._to('board')

    # ---- picture ---------------------------------------------------------
    def crew_list(self):
        return {key: {'colour': WALLS.index(p['wall']), 'role': 'driver'} for key, p in self.crew.items()}

    def news(self):
        lead = max(self.karts, key=lambda k: k['far'])
        lap = max(1, min(self.course.laps, int(lead['far'] // self.course.length) + 1))
        race = f"{self.cup['name'].capitalize()}, race {self.cup['race'] + 1} of {len(self.cup['courses'])}: " if not self.demo else ''
        info = {'race': f"{race}{self.course.name.title()}, lap {lap} of {self.course.laps}", 'lobby': f"{self.cup['name'].capitalize()} starts in a moment",
                'intro': f'Next: {self.course.name.title()}', 'grid': 'Get ready', 'podium': 'Prize giving'}
        return {'kart': True, 'crew': self.crew_list(), 'info': info.get(self.phase, '')}

    def _texts(self):
        out, waited = [], self.time - self.phase_at
        def say(kart, text, y, size, colour=5):
            out.append([text, kart['wall'], y, size, colour])
        for kart in self.karts:
            person, i = self._driver(kart), WALLS.index(kart['wall'])
            if self.phase == 'wait':
                if kart['wall'] in (90, 270):            # front and back show how to pair a controller
                    lists = [('lap', c.name) for c in COURSES] + [('cup', name) for name, _ in CUPS]
                    for line in self._list(lists[int(self.time / 5) % len(lists)]):
                        say(kart, *line)
                    say(kart, 'PRESS A TO DRIVE', -12.6, 1.3, 2)
                else:
                    say(kart, 'HEIDE KART', 4.6, 2.2, 6)
            elif self.phase == 'lobby':
                say(kart, f'YOU ARE THE {DRIVER[i]}' if person else 'PRESS A TO DRIVE HERE', 4.6, 1.7, i if person else 5)
                races = len(self.cup['courses'])
                say(kart, f"< {self.cup['name']} >", 1.9, 1.9, 6)
                say(kart, f'{races} RACES' if races < len(COURSES) else f'ALL {races} COURSES', -.2, 1.1)
                say(kart, f'START IN {max(1, math.ceil(LOBBY_S - waited))}', -1.9, 1.1, 6)
                if person:
                    say(kart, 'STICK PICKS THE CUP   A STARTS   Y CHANGES THE WALL', -4.3, 1.0, 2)
                    say(kart, 'A  GAS     B  BRAKE     STICK  STEER', -6.4, 1.2, 6)
                    say(kart, 'RT  THROW     RB  DRIFT', -8.2, 1.0)
                    say(kart, 'HOLD THE DRIFT IN A BEND FOR A BOOST', -9.7, 1.0)
            elif self.phase == 'intro':
                say(kart, self.course.name, 3.4, 2.5, 6)
                if self.demo:
                    say(kart, 'PRESS A TO DRIVE', .6, 1.3)
                else:
                    say(kart, f"{self.cup['name']}   RACE {self.cup['race'] + 1} OF {len(self.cup['courses'])}", .6, 1.3)
                say(kart, self.course.trick, -8.2, 1.2, 1)
                if self.course.ramps:
                    say(kart, 'RB IN THE AIR   STUNT AND BOOST', -10.2, 1.0)
                best = self.board.best(('lap', self.course.name), 1)
                if best:
                    say(kart, f"BEST LAP EVER {clock(best[0]['laps'][self.course.name])} {best[0]['name']}", -1.4, 1.0, 2)
            elif self.phase == 'grid':
                say(kart, str(max(1, math.ceil(GRID_S - waited - .6))) if waited < GRID_S - .6 else 'GO', 2.4, 3.6, 6)
                if person and person['gas'] is not None and self.cup['race'] == 0:
                    say(kart, 'A  GAS     B  BRAKE     RT  THROW', -8.4, 1.5, 6)
            elif self.phase == 'race':
                if waited < .7:
                    say(kart, 'GO', 2.4, 3.6, 2)
                elif kart['home'] is not None:
                    say(kart, f"{PLACE[kart['place']]}   FINISHED", 2.4, 2.2, 6)
                elif kart['wrong'] > 1:
                    say(kart, 'WRONG WAY', 2.4, 2.2, 1)
                elif person and person['gas'] is not None and not person['gas'] and not person['brake'] and abs(kart['v']) < 3 and waited > 1.5:
                    say(kart, 'HOLD A   GAS', 2.4, 2.2, 2)
                elif self.course.laps * self.course.length - 12 > kart['far'] > (self.course.laps - 1) * self.course.length and kart['far'] < (self.course.laps - 1) * self.course.length + 45:
                    say(kart, 'LAST LAP', 2.4, 1.9, 6)
                elif person and not person['thrown'] and waited > 3:     # short hints, until it worked once
                    if kart['item'] and .7 < self.time - kart['item_at'] < 5:
                        say(kart, ('', 'PRESS RT   THROW THE POTATO', 'PRESS RT   HONEY BOOST', 'PRESS RT   DROP IT BEHIND YOU')[kart['item']], 2.4, 1.5, 2)
                        say(kart, 'RT IS AT THE BACK ON THE RIGHT', .7, 1.0)
                    elif not kart['item'] and waited < 9 and self.cup['race'] == 0:
                        say(kart, 'DRIVE THROUGH A BOX TO GET A WEAPON', 2.4, 1.2, 6)
                if abs(self.gust) > .15:
                    say(kart, '> > SANDSTORM > >' if self.gust > 0 else '< < SANDSTORM < <', -9.4, 1.4, 6)
                if self.demo or not person and waited % 40 < 5:         # a free wall invites now and then
                    say(kart, 'PRESS A TO DRIVE', 4.6, 1.3)
            elif self.phase == 'result':
                say(kart, PLACE[kart['place']], 4.4, 2.6, 6)
                for k in self.karts:
                    lap = clock(k['best']) if k['best'] else '-'
                    name = f"{DRIVER[WALLS.index(k['wall'])]:<9}"
                    out.append([f"{k['place'] + 1} {name} {lap:>7} {k['points']:>5}", kart['wall'], .9 - 1.9 * k['place'], 1.25, WALLS.index(k['wall'])])
            elif self.phase == 'standings':
                say(kart, self.cup['name'], 5.0, 1.7, 6)
                say(kart, f"AFTER {self.cup['race'] + 1} OF {len(self.cup['courses'])} RACES", 3.0, 1.0)
                for n, wall in enumerate(self.cup['order']):
                    own = wall == kart['wall']
                    say(kart, f"{'>' if own else ' '}{n + 1} {DRIVER[WALLS.index(wall)]:<9} {self.cup['points'][wall]:>3} POINTS", .9 - 1.9 * n, 1.25, WALLS.index(wall))
                say(kart, f'NEXT   {COURSES[self._next()].name}', -8.3, 1.2, 2)
            elif self.phase == 'podium':
                say(kart, f"{DRIVER[WALLS.index(self.cup['order'][0])]} WINS THE {self.cup['name']}", -13.2, 1.6, 6)
                say(kart, f"YOU ARE {PLACE[kart['place']]}   {self.cup['points'][kart['wall']]} CUP POINTS" if person else f"{PLACE[kart['place']]}   {self.cup['points'][kart['wall']]} CUP POINTS",
                    -15.4, 1.1, WALLS.index(kart['wall']))
            elif self.phase == 'name':
                self._name_texts(kart, person, say)
            elif self.phase == 'board':
                page = self.cup['courses'][int(waited / PAGE_S) % len(self.cup['courses'])]
                for line in self._list(('lap', COURSES[page].name) if kart['wall'] in (0, 180) else ('cup', self.cup['name'])):
                    say(kart, *line)
                say(kart, 'A   DRIVE AGAIN', -12.6, 1.1, 2)
            if self.phase == 'race' and kart['home'] is None:
                for n, pop in enumerate(p for p in reversed(kart['pops']) if self.time - p['at'] < POP_S):
                    say(kart, pop['text'], -1.2 - 1.6 * n, 1.2, pop['colour'])
        return out

    def _name_texts(self, kart, person, say):
        e = kart['entry']
        if e is None or kart['mine'] is not None:
            say(kart, 'THANK YOU FOR DRIVING' if e is None else 'SAVED', 2, 1.6, 6)
            return
        score, name = self.cup['score'][kart['wall']], self.cup['name']
        place = self.board.rank(score, ('cup', name)) or 0
        lap = f'{score} POINTS   PLACE {place} EVER' if place else f'{score} POINTS'
        records = [(self.board.rank(t, ('lap', c)), t, c) for c, t in self.cup['laps'][kart['wall']].items()]
        if records and min(records)[0] < (place or 999):         # tell the best news
            place, best, name = min(records)
            lap = f'{name} {clock(best)}   PLACE {place} EVER'
        say(kart, lap, 4.8, 1.1, 2 if place == 1 else 6)
        letter = WHEEL[e['at']]
        say(kart, 'YOUR NAME', 2.6, 1.2)
        say(kart, (e['name'] + ('-' if len(e['name']) < NAME_LENGTH else '')).ljust(NAME_LENGTH), .2, 2.2, WALLS.index(kart['wall']))
        say(kart, 'FINISHED' if letter == '<' else 'SPACE' if letter == ' ' else letter, -4.2, 2.8, 2)
        say(kart, 'UP DOWN LETTER   A TAKE   START FINISH', -8, .95)

    def state(self):
        n = lambda v: round(v, 3)
        now = self.time
        karts = sorted(self.karts, key=lambda k: WALLS.index(k['wall']))         # the picture knows a driver by its place in this list
        return {'s': n(now), 'phase': self.phase, 'course': self.course.number, 'next': self._next(), 'length': n(self.course.length), 'laps': self.course.laps,
                'karts': [[k['wall'], n(k['x']), n(k['z']), round(k['h'], 4), n(k['v']), n(k['rate']), round(k['cam'], 4), n(k['steer']),
                           n(max(0, 1 - (now - k['spin']) / SPIN_S)), int(now < k['boost']), k['coins'], k['item'],
                           int(now - k['item_at'] < .7), k['place'], max(1, min(self.course.laps, int(k['far'] // self.course.length) + 1)),
                           int(self._driver(k) is not None), k['drift'], sum(k['charge'] >= need for need, _ in SPARKS) if k['drift'] else 0,
                           n(max(0, 1 - (now - k['hop']) / .28)), n(k['wide']),
                           n((now - k['air'][0]) / k['air'][1]) if self._flying(k) else 0, n(k['air'][1]), int(k['stunt']),
                           int(k['gas']), int(k['brake'])] for k in karts],
                'gust': n(self.gust),
                'coins': ''.join('01'[now - t > COIN_BACK_S] for t in self.coins),
                'boxes': ''.join('01'[now - t > BOX_BACK_S] for t in self.boxes),
                'shots': [[n(s['s'] % self.course.length), n(s['side'])] for s in self.shots],
                'dung': [[n(d['x']), n(d['z'])] for d in self.dung], 'texts': self._texts()}
