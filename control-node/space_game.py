"""One crew, one ship: the room is the ship and the walls are its windows.

The pilot moves the ship sideways and up or down, the gunners aim all around.
Pure rules: no network, no drawing. Space is measured from the ship: x right,
y up, z forward. Directions are degrees around the room, 180 is the middle of
the front wall; heights are degrees above eye level.
"""
import math
import random

from leaderboard import NAME_LENGTH, Leaderboard

LOW, HIGH = -15.0, 6.5
CRUISE, STEER, STEER_DRAG = 36.0, 96.0, 3.0
REACH, SHIP_R = 260.0, 4.5
ORB = 4                                 # what monsters spit, handled like a rock
ROCK_R = {3: 6.5, 2: 4.0, 1: 2.3, ORB: 2.6}
DAMAGE = {3: 22, 2: 14, 1: 8, ORB: 9}
POINTS = {3: 10, 2: 20, 1: 40, ORB: 5}
BOSS_R, BOSS_FAR, EYE_R, BOSS_ARRIVES_S = 16.0, 95.0, 5.0, 3.0
AIM_SPEED, AIM_HELP, GUN_GAP, BEAM_S = 105.0, 1.3, .2, .2
MAX_CREW, IDLE_S = 4, 60.0
NAME_S, BOARD_S, POP_S = 45.0, 15.0, .9
WHEEL = 'ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜ0123456789 <'       # < stands for finished
WALLS = (0, 90, 180, 270)
# The computer crew that plays while nobody else does.
BOTS, DEMO_AFTER_S, UNLUCKY = ('auto-pilot', 'auto-left', 'auto-right'), 20.0, .1
GATES_PER_SECTOR, GATE_GAP, GATE_FLASH_S = 5, 200.0, 1.2
BOOM_S, LOST_S, HELP_S, AUTO_AIM_S = 1.5, 7.0, 9.0, 2.5
DEAD = .16


def stick(x, y):
    size = math.hypot(x, y)
    return (0.0, 0.0) if size <= DEAD else (x / max(1, size), y / max(1, size))


def turn(a):
    return (a + 180.0) % 360.0 - 180.0


def direction(x, y, z):
    """Where on the walls something is, and how far away."""
    flat = math.hypot(x, z)
    return (180 + math.degrees(math.atan2(x, z))) % 360, math.degrees(math.atan2(y, flat)), math.hypot(flat, y)


class SpaceGame:
    def __init__(self, seed=None, monster_first=False, board=None):
        self.board = board or Leaderboard()
        self.random, self.monster_first = random.Random(seed), monster_first
        self.time, self.next_id = 0.0, 1
        self.crew = {}                      # key -> player, in joining order; the first one flies
        self.colours = {}
        self._reset()

    def _reset(self):
        self.phase, self.phase_at = 'wait', self.time
        self.demo = self.unlucky = False
        self.pops, self.entry, self.mine = [], None, None
        self.hull, self.score, self.sector, self.sector_at = 100, 0, 1, self.time
        self.place, self.speed = [0.0, 0.0, 0.0], [0.0, 0.0, CRUISE]
        self.rocks, self.booms, self.beams = [], [], []
        self.gates, self.done, self.streak, self.gate_at, self.gate_news = [], 0, 0, -10.0, ''
        self.dodge = self.boss = None
        self.hit_at, self.spawn_in, self.help_at = -10.0, 0.0, self.time

    def _launch(self):
        self._reset()
        self.phase = 'fly'
        for p in self.crew.values():
            p['points'] = 0
        if self.monster_first:
            self._monster()

    def _id(self):
        self.next_id += 1
        return self.next_id

    # ---- crew ------------------------------------------------------------
    @property
    def pilot(self):
        return next(iter(self.crew), None)

    def control(self, key, x=0.0, y=0.0, x2=0.0, y2=0.0, fire=False, join=False, swap=False, **_):
        if self.demo and key not in BOTS:
            if not (fire or join):
                return
            self.crew.clear()                            # somebody wants to play: the computer hands over at once
            self._reset()
        p = self.crew.get(key)
        if p is None:
            if not (fire or join) or len(self.crew) >= MAX_CREW:
                return
            colour = min(set(range(MAX_CREW)) - {q['colour'] for q in self.crew.values()})
            p = self.crew[key] = {'colour': colour, 'stick': (0.0, 0.0), 'right': (0.0, 0.0), 'aimed': -10.0, 'fire': False, 'swap': True, 'seen': self.time,
                                  'aim': [180.0 + 25 * (-1) ** colour * (colour + 1) // 2, -3.0], 'move': (0.0, 0.0), 'gun': 0.0,
                                  'points': 0, 'tap': False, 'done': False, 'join': True}
            if self.phase == 'wait':
                self._launch()
            self.help_at = self.time
        p['stick'], p['right'] = stick(x, y), stick(x2, y2)
        if any(p['right']):
            p['aimed'] = self.time
        p['tap'] |= bool(fire) and not p['fire']
        p['done'] |= bool(join) and not p['join']
        p['fire'], p['join'] = bool(fire), bool(join)
        if swap and not p['swap'] and key == self.pilot and len(self.crew) > 1:
            self.crew[key] = self.crew.pop(key)          # hand the helm to the next one
        p['swap'] = bool(swap)
        if any(p['stick'] + p['right']) or fire or join or swap:
            p['seen'] = self.time

    def leave(self, key):
        self.crew.pop(key, None)

    # ---- points and names --------------------------------------------------
    def _to(self, phase):
        self.phase, self.phase_at = phase, self.time
        self._tapped('tap'), self._tapped('done')            # presses from before do not count

    def _tapped(self, what):
        hit = [p[what] for p in self.crew.values()]
        for p in self.crew.values():
            p[what] = False
        return any(hit)

    def _score(self, points, player=None, az=None, el=0.0, colour=5):
        self.score += points
        if player:
            player['points'] += points
        if az is not None:
            self.pops.append({'at': self.time, 'text': f'+{points}', 'az': az, 'el': max(-12, min(5.5, el + 2)), 'colour': colour})

    def _write_name(self):
        """Up and down turn the letter, A takes it, left goes back, Start finishes. The pilot writes."""
        e, pilot = self.entry, self.crew.get(self.pilot)
        finish = pilot is None or self.time - self.phase_at > NAME_S
        if pilot and self.time - self.phase_at > .8:
            x, y = pilot['stick']
            way = (0, 0) if max(abs(x), abs(y)) < .55 else (0, 1 if y > 0 else -1) if abs(y) >= abs(x) else (1 if x > 0 else -1, 0)
            if way == (0, 0):
                e['held'], e['next'] = 0, 0.0
            elif self.time >= e['next']:
                e['held'] += 1
                e['next'] = self.time + (.35 if e['held'] == 1 else .16 if e['held'] < 8 else .08)
                if way[1]:
                    e['at'] = (e['at'] - way[1]) % len(WHEEL)
            take = pilot['tap'] or way[0] == 1 and e['held'] == 1 and e['next'] - self.time > .3
            if way[0] == -1 and e['held'] == 1 and e['next'] - self.time > .3 and e['name']:
                e['at'], e['name'] = WHEEL.index(e['name'][-1]), e['name'][:-1]
            elif take and WHEEL[e['at']] == '<':
                finish = True
            elif take:
                e['name'] += WHEEL[e['at']]
                e['at'] = len(WHEEL) - 1 if len(e['name']) == NAME_LENGTH else 0
            if way[0]:
                e['next'] = self.time + .3                   # one step per push, sideways never repeats
            if pilot['done']:
                e['name'] += WHEEL[e['at']] if WHEEL[e['at']] != '<' and len(e['name']) < NAME_LENGTH and e['at'] else ''
                finish = True
            pilot['tap'] = pilot['done'] = False
        if finish:
            self.mine = self.board.add(e['name'], self.score, self.sector, max(1, len(self.crew)))
            self._to('board')

    def _boards(self, walls):
        rows = self.board.rows(mine=[self.mine])
        lines = [('BEST OF ALL TIME', 6.2, 1.5, 0)] + \
                [(f"{place} {e['name']:<{NAME_LENGTH}} {e['score']:>6}", 3.7 - 1.75 * i, 1.2, 6 if e is self.mine else 5)
                 for i, (place, e) in enumerate(rows)] + ([] if rows else [('NO CREW YET   BE THE FIRST', 1, 1.2, 6)])
        return [[text, wall, y, size, colour] for wall in walls for text, y, size, colour in lines]

    # ---- the computer crew -------------------------------------------------
    def _start_demo(self):
        for bot in BOTS:
            self.control(bot, join=True)
        self.demo, self.help_at = True, -100.0
        self.unlucky = self.random.random() < UNLUCKY

    def _autoplay(self):
        """Plays with the same sticks and rules as people for as long as nobody else does.
        Now and then it loses its nerve at a monster, and the ship with it."""
        panic = self.boss is not None and self.unlucky
        ahead = [g for g in self.gates if g['z'] > 0]
        x = y = 0.0
        dodge = None if panic else self._advice()
        if dodge:
            x, y = dodge
        elif ahead and not panic:
            gate, fast = ahead[0], self.speed[2] / max(ahead[0]['z'], 8)
            top = STEER / STEER_DRAG
            x = gate['x'] * fast / top + (gate['x'] * fast - self.speed[0]) / 14
            y = gate['y'] * fast / (top / 2) + (gate['y'] * fast - self.speed[1]) / 9
        self.control(BOTS[0], x=max(-1, min(1, x)), y=max(-1, min(1, y)), join=True)
        threats = sorted((t, r['id'], r) for r in self.rocks if (t := self.danger(r)) is not None)
        for i, bot in enumerate(BOTS[1:]):
            aim = self.crew[bot]['aim']
            if i < len(threats):
                rock = threats[i][2]
                az, el, _ = direction(rock['x'], rock['y'], rock['z'])
            elif self.boss:
                az, el = self.boss['az'] + (i - .5) * 2, self.boss['el']
            else:
                near = [direction(r['x'], r['y'], r['z']) for r in self.rocks]
                near = [d for d in near if d[2] < REACH * .7]
                az, el, _ = min(near, key=lambda d: abs(turn(d[0] - aim[0])) + d[2] / 10) if near else (180 + (i - .5) * 60, -3, 0)
            if panic:                                    # wild shots
                az, el = az + 24 * math.sin(self.time * 1.9 + i * 2), el + 7 * math.sin(self.time * 2.7 + i)
            dx, dy = turn(az - aim[0]) / 16, (el - aim[1]) / 8
            ready = self._aimed(aim, AIM_HELP) is not None or self._on_boss(aim) > 0
            self.control(bot, x=max(-.85, min(.85, dx)), y=max(-.85, min(.85, dy)), join=True,
                         fire=(ready or panic) and math.sin(self.time * 5 + i * 2) > (-.2 if not panic else .5))

    # ---- world -----------------------------------------------------------
    def step(self, dt):
        self.time += dt
        for key in [k for k, p in self.crew.items() if self.time - p['seen'] > IDLE_S]:
            del self.crew[key]
        if self.phase == 'fly' and not self.crew:
            if self.board.rank(self.score) and not self.demo:
                self.board.add('CREW', self.score, self.sector, 1)      # walked away from a good flight
            self._reset()
        if self.phase == 'wait' and self.time - self.phase_at > DEMO_AFTER_S:
            self._start_demo()
        if self.demo and self.phase == 'fly':
            self._autoplay()
        if self.phase == 'lost' and self.time - self.phase_at > LOST_S:
            if self.demo or not self.crew:
                self.crew.clear()
                self._reset()
            else:
                self._to('name' if self.board.rank(self.score) else 'board')
                self.entry = {'name': '', 'at': 0, 'next': 0.0, 'held': 0}
        elif self.phase == 'name':
            self._write_name()
        elif self.phase == 'board':
            if self._tapped('tap') and self.time - self.phase_at > 1:
                self._launch()
            elif self.time - self.phase_at > BOARD_S or not self.crew:
                self.crew.clear()
                self._reset()
        self._steer(dt)
        self._spawn(dt)
        sx, sy, sz = self.speed
        for gate in self.gates:
            gate['was'] = gate['z']
        for body in self.rocks + self.booms + self.gates:
            body['x'] += (body['vx'] - sx) * dt
            body['y'] += (body['vy'] - sy) * dt
            body['z'] += (body['vz'] - sz) * dt
        self.rocks = [r for r in self.rocks if r['z'] > -170 and math.hypot(r['x'], r['z']) < REACH * 2]
        self.pops = [p for p in self.pops if self.time - p['at'] < POP_S]
        self.booms = [b for b in self.booms if self.time - b['at'] < BOOM_S]
        self.beams = [b for b in self.beams if self.time - b['at'] < BEAM_S]
        if self.phase == 'fly':
            for key, p in list(self.crew.items()):
                self._gun(key, p, dt)
            self._route()
            self._prowl(dt)
            self._crashes()

    # ---- the route -------------------------------------------------------
    def _route(self):
        """Rings to fly through: they are the pilot's targets and the way to the next sector."""
        for gate in self.gates:
            if gate['z'] <= 0 < gate['was']:
                gate['state'] = 1 if math.hypot(gate['x'], gate['y']) < gate['r'] else 2
                self.gate_at = self.time
                if gate['state'] == 1:
                    self.streak, self.done = self.streak + 1, self.done + 1
                    points = 50 * min(self.streak, 5)
                    self._score(points, self.crew.get(self.pilot))
                    self.hull = min(100, self.hull + 3)
                    self.gate_news = f'RING  {points}'
                    if self.boss:
                        self._cannon()
                    elif self.done >= GATES_PER_SECTOR:
                        self._monster()
                else:
                    self.streak, self.gate_news = 0, 'RING MISSED'
        self.gates = [g for g in self.gates if g['z'] > -90]
        ahead = [g for g in self.gates if g['z'] > 0]
        while len(ahead) < 2:
            last = ahead[-1] if ahead else {'x': 0.0, 'y': 0.0, 'z': 60.0}
            r = self.random
            wide = min(30 + 4 * self.sector, 55)
            gate = {'id': self._id(), 'x': last['x'] * .5 + r.uniform(-wide, wide), 'y': last['y'] * .3 + r.uniform(-12, 9),
                    'z': last['z'] + GATE_GAP, 'was': 1.0, 'vx': 0.0, 'vy': 0.0, 'vz': 0.0,
                    'r': max(9.0, 13.0 - .5 * self.sector), 'state': 0}
            self.gates.append(gate)
            ahead.append(gate)
            for _ in range(r.randint(0, 1 + min(self.sector, 4) // 2)):     # the gunners clear the ring for the pilot
                self.rocks.append({'id': self._id(), 'size': r.choice((2, 3)), 'x': gate['x'] + r.uniform(-8, 8),
                                   'y': gate['y'] + r.uniform(-6, 6), 'z': gate['z'] - r.uniform(12, 45),
                                   'vx': 0.0, 'vy': 0.0, 'vz': 0.0})

    # ---- the monster at the end of a sector --------------------------------
    def _monster(self):
        self.unlucky = self.demo and self.random.random() < UNLUCKY
        guns = max(1, len(self.crew) - 1)
        life = (110 + 30 * min(self.sector, 8)) * (.7 + .5 * (guns - 1))
        self.boss = {'kind': (self.sector - 1) % 3, 'born': self.time, 'hp': life, 'max': life, 'az': 180.0, 'el': -3.5,
                     'far': REACH, 'open': False, 'hit_at': -10.0, 'spit': 1.5, 'swing': self.random.choice((-1, 1))}

    def _prowl(self, dt):
        """It keeps pace with the ship, circles the room and spits where the ship is heading."""
        b = self.boss
        if b is None:
            return
        age = self.time - b['born']
        wide = min(38 + 28 * (self.sector - 1), 170)             # later monsters go all the way round
        away = max(0.0, age - BOSS_ARRIVES_S)
        b['az'] = (180 + b['swing'] * wide * math.sin(away * 30 / (wide + 20))) % 360
        b['el'] = -3.5 + 3 * math.sin(away * .8)
        lunge = 28 * max(0.0, math.sin(away * .55)) ** 4
        b['far'] += (BOSS_FAR - lunge - b['far']) * min(1, 1.6 * dt)
        b['open'] = age > BOSS_ARRIVES_S and away % 5 < 3
        b['spit'] -= dt if age > BOSS_ARRIVES_S else 0
        if b['spit'] <= 0:
            b['spit'] = max(1.0, 2.3 - .15 * self.sector) * self.random.uniform(.8, 1.2)
            x, y, z = self._boss_place()
            far, fast = math.sqrt(x * x + y * y + z * z), 38 + 2 * min(self.sector, 8)
            for side in ((0,) if self.sector < 3 else (-9, 9)):
                aside = side * z / far, 0, -side * x / far
                self.rocks.append({'id': self._id(), 'size': ORB, 'x': x * .85, 'y': y * .85, 'z': z * .85,
                                   **{'v' + k: self.speed[i] - (x, y, z)[i] / far * fast + aside[i]
                                      for i, k in enumerate('xyz')}})

    def _boss_place(self):
        a, e, far = math.radians(self.boss['az'] - 180), math.radians(self.boss['el']), self.boss['far']
        return math.sin(a) * math.cos(e) * far, math.sin(e) * far, math.cos(a) * math.cos(e) * far

    def _on_boss(self, aim):
        """0 misses, 1 hits the hide, 3 hits the open eye."""
        b = self.boss
        if b is None or self.time - b['born'] < BOSS_ARRIVES_S:
            return 0
        off = math.hypot(turn(b['az'] - aim[0]), b['el'] - aim[1])
        if b['open'] and off < math.degrees(EYE_R / b['far']) + AIM_HELP:
            return 3
        return 1 if off < math.degrees(BOSS_R * .9 / b['far']) else 0

    def _wound(self, damage):
        b = self.boss
        b['hp'], b['hit_at'] = b['hp'] - damage, self.time
        self.boss_az = b['az']
        if b['hp'] > 0:
            return
        x, y, z = self._boss_place()
        for i in range(7):
            r = self.random
            self._boom({'x': x + r.uniform(-14, 14) * bool(i), 'y': y + r.uniform(-7, 7) * bool(i), 'z': z + r.uniform(-14, 14) * bool(i),
                        'vx': self.speed[0], 'vy': self.speed[1], 'vz': self.speed[2], 'size': 3}, 3 if i % 2 else 4)
        self.rocks = [r for r in self.rocks if r['size'] != ORB]
        self.boss, self.done = None, 0
        self._score(500 * self.sector, None, self.boss_az, 0, 6)
        self.sector, self.sector_at = self.sector + 1, self.time
        self.hull = min(100, self.hull + 30)

    def _cannon(self):
        """Flying through a ring during the fight fires the ship's main gun."""
        b = self.boss
        self.beams += [{'id': self._id(), 'at': self.time + i * .05, 'az': b['az'], 'el': b['el'], 'colour': 2, 'hit': True} for i in range(3)]
        self.gate_news = 'MAIN CANNON  HIT'
        self._wound(b['max'] * .15)

    def _clearance(self, speed):
        """Closest anything comes within four seconds at this speed."""
        best = 99.0
        for rock in self.rocks:
            v = [rock['v' + k] - s for k, s in zip('xyz', speed)]
            p = [rock[k] for k in 'xyz']
            t = max(0.0, min(4.0, -sum(a * b for a, b in zip(p, v)) / (sum(a * a for a in v) or 1)))
            best = min(best, math.sqrt(sum((a + b * t) ** 2 for a, b in zip(p, v))) - ROCK_R[rock['size']] * .8 - SHIP_R)
        return best

    def _advice(self):
        """Which way the pilot should dodge, or None while the course is clear."""
        soon = [t for r in self.rocks if (t := self.danger(r)) is not None and t < 3.5]
        if self.phase != 'fly' or not soon:
            self.dodge = None
            return None
        top = STEER / STEER_DRAG
        ways = {(-1, 0): (-top, 0), (1, 0): (top, 0), (0, 1): (0, top / 2), (0, -1): (0, -top / 2)}
        room = {way: self._clearance((x, y, self.speed[2])) + (4 if way == self.dodge else 0) for way, (x, y) in ways.items()}
        self.dodge = max(room, key=room.get)
        return self.dodge

    def _steer(self, dt):
        pilot = self.crew.get(self.pilot)
        x, y = pilot['stick'] if pilot and self.phase == 'fly' else (0.0, 0.0)
        rush = 1.35 if self.streak and self.time - self.gate_at < .8 else 1
        boost = pilot and pilot['fire'] and len(self.crew) > 1 and self.phase == 'fly'
        self.speed[0] += (x * STEER - self.speed[0] * STEER_DRAG) * dt
        self.speed[1] += (y * STEER * .5 - self.speed[1] * STEER_DRAG) * dt
        want = (CRUISE + 3 * min(self.sector, 8)) * (1.6 if boost else rush) * (.35 if self.phase == 'lost' else 1)
        self.speed[2] += (want - self.speed[2]) * min(1, 1.5 * dt)
        for i in range(3):
            self.place[i] = (self.place[i] + self.speed[i] * dt) % 12000

    def _spawn(self, dt):
        self.spawn_in -= dt
        if self.spawn_in > 0 or len(self.rocks) >= 40:
            return
        r = self.random
        gunners = max(1, len(self.crew) - 1)
        rate = .3 if self.boss else .8 + .22 * min(self.sector, 8) + .35 * (gunners - 1)
        self.spawn_in = r.expovariate(rate) if self.phase == 'fly' else r.expovariate(.8)
        size = r.choices((3, 2, 1), (3, 4, 2))[0]
        rock = {'id': self._id(), 'size': size, 'vx': 0.0, 'vy': 0.0, 'vz': 0.0}
        kind = r.random()
        if kind < .3 and self.phase == 'fly':            # from any side, straight at the ship
            a, far, closing = r.uniform(0, 2 * math.pi), REACH * .75, r.uniform(20, 28) + self.sector
            rock.update(x=math.sin(a) * far, z=math.cos(a) * far, y=r.uniform(-22, 12))
            rock.update(vx=-rock['x'] / far * closing + self.speed[0] * 0, vy=-rock['y'] / far * closing,
                        vz=-rock['z'] / far * closing + self.speed[2])
        else:                                            # ahead: some on course, most passing by
            spread = 7 if kind < .6 else 95
            rock.update(x=r.uniform(-spread, spread), y=r.uniform(-20, 9) if spread > 7 else r.uniform(-5, 4), z=REACH,
                        vx=r.uniform(-2, 2), vy=0.0, vz=r.uniform(-6, 2))
            if self.phase != 'fly' and abs(rock['x']) < 25:
                rock['x'] += math.copysign(25, rock['x'])
        self.rocks.append(rock)

    def danger(self, rock):
        """Seconds until this rock hits the ship on its present course, or None."""
        v = [rock['v' + k] - s for k, s in zip('xyz', self.speed)]
        p = [rock[k] for k in 'xyz']
        vv = sum(a * a for a in v)
        t = -sum(a * b for a, b in zip(p, v)) / vv if vv else -1
        if not 0 < t < 6:
            return None
        miss = math.sqrt(sum((a + b * t) ** 2 for a, b in zip(p, v)))
        return t if miss < SHIP_R + ROCK_R[rock['size']] * .8 else None

    def _aimed(self, aim, slack):
        best = None
        for rock in self.rocks:
            az, el, far = direction(rock['x'], rock['y'], rock['z'])
            reach = math.degrees(math.asin(min(1, ROCK_R[rock['size']] / max(far, .1)))) + slack
            if far < REACH and math.hypot(turn(az - aim[0]), el - aim[1]) < reach and (best is None or far < best[0]):
                best = far, rock
        return best

    def _gun(self, key, p, dt):
        p['gun'] = max(0.0, p['gun'] - dt)
        alone = len(self.crew) == 1
        if key == self.pilot and not alone:
            p['move'] = (0.0, 0.0)
            return
        if alone and self.time - p['aimed'] > AUTO_AIM_S:     # right stick untouched: the gun finds the nearest danger
            idle = (self.boss['az'], self.boss['el']) if self.boss else (180.0, -3.0)
            threats = [(t, r['id'], r) for r in self.rocks if (t := self.danger(r)) is not None]
            if threats:
                az, el, _ = direction(*(min(threats)[2][k] for k in 'xyz'))
            else:
                az, el = idle
            step = 150 * dt
            dx, dy = max(-step, min(step, turn(az - p['aim'][0]))), max(-step, min(step, el - p['aim'][1]))
            p['move'] = (0.0, 0.0)
        else:
            x, y = (v * abs(v) ** .6 for v in (p['right'] if alone or any(p['right']) else p['stick']))     # fine near the middle, fast at the edge
            p['move'] = (x * AIM_SPEED, y * AIM_SPEED * .45)
            dx, dy = p['move'][0] * dt, p['move'][1] * dt
        p['aim'][0] = (p['aim'][0] + dx) % 360
        p['aim'][1] = max(LOW, min(HIGH, p['aim'][1] + dy))
        if not p['fire'] or p['gun']:
            return
        p['gun'] = GUN_GAP
        found = self._aimed(p['aim'], AIM_HELP)
        monster = self._on_boss(p['aim']) if not found or found[0] > self.boss_far else 0
        if monster:
            found = None
        self.beams.append({'id': self._id(), 'at': self.time, 'az': p['aim'][0], 'el': p['aim'][1],
                           'colour': p['colour'], 'hit': bool(found or monster)})
        if monster:
            self._score(monster, p)
            self._wound(monster)
        elif found:
            rock = found[1]
            self.rocks.remove(rock)
            self._score(POINTS[rock['size']], p, p['aim'][0], p['aim'][1], p['colour'])
            self._boom(rock, 4)
            if rock['size'] == 3:
                for side in (-1, 1):
                    away = self.random.uniform(5, 9)
                    c, s = rock['z'] / found[0], -rock['x'] / found[0]
                    self.rocks.append({'id': self._id(), 'size': 2, 'x': rock['x'] + side * 3 * c, 'y': rock['y'],
                                       'z': rock['z'] + side * 3 * s, 'vx': rock['vx'] + side * away * c,
                                       'vy': rock['vy'] + self.random.uniform(-2, 2), 'vz': rock['vz'] + side * away * s})

    @property
    def boss_far(self):
        return self.boss['far'] if self.boss else REACH

    def _boom(self, rock, colour):
        self.booms.append({**{k: rock[k] for k in ('x', 'y', 'z', 'vx', 'vy', 'vz')}, 'id': self._id(),
                           'at': self.time, 'size': ROCK_R[rock['size']], 'colour': colour})

    def _crashes(self):
        for rock in list(self.rocks):
            if math.sqrt(rock['x'] ** 2 + rock['y'] ** 2 + rock['z'] ** 2) < SHIP_R + ROCK_R[rock['size']] * .8:
                self.rocks.remove(rock)
                far = math.sqrt(rock['x'] ** 2 + rock['y'] ** 2 + rock['z'] ** 2) or 1
                near = {**rock, **{k: rock[k] / far * 14 for k in 'xyz'}}
                self._boom(near, 1)
                self.booms[-1].update(vx=self.speed[0], vy=self.speed[1], vz=self.speed[2])
                self.hull, self.hit_at = max(0, self.hull - DAMAGE[rock['size']]), self.time
        if not self.hull:
            self.phase, self.phase_at = 'lost', self.time

    # ---- picture ---------------------------------------------------------
    def news(self):
        return {'hull': self.hull, 'score': self.score, 'sector': self.sector, 'crew': self.crew_list()}

    def crew_list(self):
        return {key: {'colour': p['colour'], 'role': 'pilot' if key == self.pilot else 'gunner'} for key, p in self.crew.items()}

    def state(self):
        n = lambda v: round(v, 3)
        texts = []
        if self.phase == 'wait':
            texts += [['STAR CREW', wall, 5.0, 2.2, 5] for wall in (0, 180)] + self._boards((90, 270))
        elif self.phase == 'lost':
            for wall in range(0, 360, 90):
                texts += [['SHIP LOST', wall, 4.5, 2.6, 1], [f'SCORE {self.score}', wall, .2, 2.0, 5]]
                if not self.demo:
                    texts += [[f"{'PILOT' if key == self.pilot else 'GUNNER'}  {p['points']}", wall, -3.4 - 2 * i, 1.3, p['colour']]
                              for i, (key, p) in enumerate(self.crew.items())]
        elif self.phase == 'name':
            e, rank = self.entry, self.board.rank(self.score)
            sign = WHEEL[e['at']]
            for wall in WALLS:
                texts += [['NEW HIGH SCORE' if rank == 1 else 'WELL FLOWN', wall, 5.6, 1.9, 2], [f'{self.score}   PLACE {rank} OF ALL TIME', wall, 2.9, 1.3, 5],
                          ['UP AND DOWN  LETTER', wall, -7.2, 1.2, 5], ['A  NEXT      LEFT  BACK', wall, -9.2, 1.2, 5],
                          ['START  FINISHED', wall, -11.2, 1.2, 5]]
                for i in range(NAME_LENGTH):
                    at = wall + (i - (NAME_LENGTH - 1) / 2) * 3.1
                    letter = e['name'][i] if i < len(e['name']) else '-'
                    if i == len(e['name']) and sign != '<':
                        letter = '-' if sign == ' ' else sign
                    texts.append([letter, at, -2.4, 3.0, 6 if i == len(e['name']) and sign != '<' else 5 if i < len(e['name']) else 0])
                if sign == '<':
                    texts.append(['A  SAVE THIS NAME', wall, -5.2, 1.3, 6])
        elif self.phase == 'board':
            texts += self._boards(WALLS) + [['PRESS A TO PLAY AGAIN', wall, -12, 1.5, 2] for wall in WALLS]
        elif self.boss and self.time - self.boss['born'] < BOSS_ARRIVES_S:
            for wall in range(0, 360, 90):
                texts += [['WARNING', wall, 5.5, 2.4, 1], ['MONSTER AHEAD', wall, 2.4, 1.6, 1]]
        elif self.boss and self.time - self.boss['born'] < BOSS_ARRIVES_S + 6:
            texts += [[line, wall, y, 1.2, 6] for wall in (0, 90, 270) if not self.demo for line, y in
                      (('SHOOT ITS EYE WHEN IT OPENS', 5, ), ('RINGS FIRE THE MAIN CANNON', 3))]
        elif self.time - self.sector_at < 3.5:
            if self.sector > 1:
                texts += [['MONSTER DEFEATED', wall, 5, 1.8, 2] for wall in range(0, 360, 90)]
            texts += [[f'SECTOR {self.sector}', wall, 1.5, 2.8, 5] for wall in range(0, 360, 90)]
        if self.phase == 'fly':
            texts += [[p['text'], round(p['az'], 1), round(p['el'], 1), 1.5 if p['colour'] == 6 else 1.0, p['colour']] for p in self.pops]
        if self.demo and self.phase == 'fly':
            texts += self._boards((0,))
            if self.time % 6 < 4.5:
                lines = (('SWITCH ON A CONTROLLER', 'OR PRESS A TO PLAY'), ('NEW CONTROLLER', 'HOLD THE SMALL BUTTON ON TOP'))[int(self.time // 6 % 2)]
                texts += [[line, wall, -5.2 - 2.4 * i, 1.5, 6] for i, line in enumerate(lines) for wall in (90, 180, 270)]
        elif self.phase == 'fly' and self.time - self.help_at < HELP_S:
            lines = (('LEFT STICK  FLY THROUGH THE RINGS', 'RIGHT STICK  AIM', 'A  SHOOT') if len(self.crew) == 1 else
                     ('PILOT  FLY THROUGH THE RINGS', 'GUNNERS  SHOOT THE WAY CLEAR', 'Y  HAND OVER THE HELM'))
            texts += [[line, wall, -4.2 - 1.9 * i, 1.2, 6] for i, line in enumerate((*lines, 'VIEW  ADD PLAYERS'))
                      for wall in range(0, 360, 90)]
        elif self.phase == 'fly' and self.time - self.gate_at < GATE_FLASH_S:
            texts.append([self.gate_news, 180, -6.5, 1.8, 2 if self.streak else 1])
        return {'s': n(self.time), 'phase': self.phase, 'hull': self.hull, 'score': self.score, 'sector': self.sector,
                'hit': n(self.hit_at), 'pilot': self.crew[self.pilot]['colour'] if self.crew else 0, 'place': [n(v) for v in self.place], 'speed': [n(v) for v in self.speed],
                'rocks': [[r['id'], n(r['x']), n(r['y']), n(r['z']), n(r['vx']), n(r['vy']), n(r['vz']), r['size'],
                           int(self.phase == 'fly' and self.danger(r) is not None)] for r in self.rocks],
                'aims': [[n(p['aim'][0]), n(p['aim'][1]), n(p['move'][0]), n(p['move'][1]), p['colour'],
                          int(self._aimed(p['aim'], AIM_HELP) is not None or self._on_boss(p['aim']) > 0)] for key, p in self.crew.items()
                         if self.phase == 'fly' and (key != self.pilot or len(self.crew) == 1)],
                'beams': [[b['id'], n(b['at']), n(b['az']), n(b['el']), b['colour'], int(b['hit'])] for b in self.beams],
                'booms': [[b['id'], n(b['at']), n(b['x']), n(b['y']), n(b['z']), n(b['vx']), n(b['vy']), n(b['vz']),
                           b['size'], b['colour']] for b in self.booms],
                'gates': [[g['id'], n(g['x']), n(g['y']), n(g['z']), g['r'], g['state']] for g in self.gates],
                'done': self.done, 'need': GATES_PER_SECTOR, 'gate_at': n(self.gate_at), 'streak': self.streak,
                'boss': self.boss and [n(self.boss['az']), n(self.boss['el']), n(self.boss['far']), self.boss['kind'], int(self.boss['open']),
                                       n(max(0, self.boss['hp'] / self.boss['max'])), n(self.boss['hit_at']), n(self.boss['born'])],
                'dodge': self._advice(), 'texts': texts}
