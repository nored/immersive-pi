"""Rescue flights over the Lüneburg Heath. Whoever presses A flies one duty of four missions for points: a missing
hiker, a heath fire, a runaway flock and a winch rescue in the woods. Others who press A help with water and winch.
When nobody flies, the room sees a sightseeing flight. Pure rules: no network, no drawing."""
import math
import random

from leaderboard import NAME_LENGTH, Leaderboard
from shared.heli_land import MIDDLE, Land, Treetops
from space_game import WHEEL

EYE = 2.4                                              # the crew's eyes above the skids
FORWARD, BACK, SIDE, CLIMB, SINK = 45.0, 12.0, 14.0, 9.0, 7.0     # metres a second
TURN_RATE = math.radians(26)                           # a whole room turns with it, so not faster
CEILING, EDGE = 320.0, 120.0
IDLE_S = 60
WALLS = 180, 270, 0, 90
TOUR = (1000, 900), (1450, 1650), (900, 2300), (700, 3200), (1700, 3300), (2350, 2500), (2300, 1400), (1700, 700)

# Places on the real map, all checked for flat and open ground: metres east and north.
BASE, POND, FOLD = (1615, 265), (1255, 905), (1225, 1655)
HIKERS = (1625, 2895), (1755, 3145), (375, 2345), (1385, 2235)
FIRES = (1215, 1935), (825, 1825), (1495, 1885)
FLOCKS = (900, 1500), (1385, 2060), (930, 1800)
WOODS = (2135, 1385), (2455, 1805), (1915, 645), (2085, 895)
PAD, POND_WIDE, FOLD_WIDE = 24.0, 28.0, 20.0           # how near is near enough
MISSIONS = (('hiker', 170), ('fire', 210), ('flock', 190), ('winch', 170))
NAMES = {'hiker': 'MISSING HIKER', 'fire': 'HEATH FIRE', 'flock': 'RUNAWAY SHEEP', 'winch': 'WINCH RESCUE IN THE WOODS'}
SOLVED, EACH_SECOND = 1000, 10
SHEEP, HOME_ENOUGH = 12, 10
SCOOP_S, POUR_S, WINCH_S = 5.0, 7.0, 7.0
SPREAD_S, SPOTS = 22.0, 9
# What stands around besides trees: east, north, half width, height.
SOLID = [(BASE[0] + x, BASE[1] + y, 6, 4.6) for x, y in ((-27, 14), (-27, 0), (-27, -14), (4, 30))] + \
        [(FOLD[0] + x, FOLD[1] + 29, 6, 7.2) for x in (-6, 6)]
TREE, BELLY, TOUCHDOWN = 4.5, 2.0, 14.0                # smaller bushes give way; how deep the hull hangs below the eyes; fastest landing
CRASH_S, WARN_S = 6.0, (.6, 1.2, 1.8, 2.4)
BRIEF_S, DONE_S, RESULT_S, NAME_S, BOARD_S = 5.0, 4.5, 9.0, 60.0, 14.0


def ease(now, goal, dt, seconds):
    return now + (goal - now) * (1 - math.exp(-dt / seconds))


class HeliGame:
    def __init__(self, board=None, home=None, seed=None):
        self.board, self.crew, self.pilot = board or Leaderboard(), {}, None
        self.land, self.tops = Land(home), Treetops(home)
        self.random = random.Random(seed)
        self.sticks, self.time, self.idle = {}, 0.0, 0.0
        self.place = [*TOUR[0], self.land.floor(*TOUR[0]) + 70]
        self.heading, self.turn, self.speed = 0.6, 0.0, [0.0, 0.0, 0.0]        # forward, right, up
        self.pitch = self.roll = 0.0
        self.goal, self.blocked, self.landed, self.above = 1, 0.0, False, 70.0
        self.phase, self.phase_at = 'fly', 0.0
        self.number, self.mission, self.score, self.log, self.mine = -1, None, 0, [], None
        self.wreck, self.danger = None, False

    @property
    def demo(self):
        return self.pilot is None

    # ---- people ----------------------------------------------------------
    def control(self, player, x=0, y=0, x2=0, y2=0, gas=None, fire=False, throw=False, join=False, **_):
        a = (gas if gas is not None else fire) or join
        before = self.sticks.get(player, {'a': False, 'tap': False})
        tap = a and not before['a']
        self.sticks[player] = {'x': x, 'y': y, 'x2': x2, 'y2': y2, 'a': a, 'pour': throw, 'start': join, 'tap': before['tap'] or tap}
        if tap and player not in self.crew:
            if self.pilot is None:
                self.pilot, self.crew = player, {player: {'role': 'pilot'}}
                self.sticks[player]['tap'] = False
                self._duty()
            else:
                self.crew[player] = {'role': 'crew'}

    def leave(self, player):
        self.sticks.pop(player, None)
        self.crew.pop(player, None)
        if player == self.pilot:
            self.pilot = next(iter(self.crew), None)            # somebody of the crew takes over
            if self.pilot is None:
                self._rest()
            else:
                self.crew[self.pilot]['role'] = 'pilot'

    def _tapped(self):
        stick = self.sticks.get(self.pilot)
        tapped = bool(stick and stick['tap'])
        if stick:
            stick['tap'] = False
        return tapped

    # ---- one duty ----------------------------------------------------------
    def _to(self, phase):
        self.phase, self.phase_at = phase, self.time

    def _rest(self):
        self.pilot, self.crew, self.mission, self.number = None, {}, None, -1
        self._to('fly')

    def _duty(self):
        self.score, self.log, self.idle, self.mine = 0, [], 0.0, None
        self._fresh()
        self.number = -1
        self._next()

    def _fresh(self):
        """A helicopter ready on the landing pad."""
        self.place = [*BASE, self.land.floor(*BASE) + EYE]
        self.heading, self.turn, self.speed, self.pitch, self.roll = 0.0, 0.0, [0.0, 0.0, 0.0], 0.0, 0.0
        self.wreck, self.danger, self.landed, self.blocked = None, False, True, 0.0

    def hits(self, e, n, up):
        """Would the hull or the rotor touch a tree, a tent or the sheepfold here?"""
        belly = up - BELLY
        for a, b in ((0, 0), (5, 0), (-5, 0), (0, 5), (0, -5)):
            top = self.tops(e + a, n + b)
            if top > belly and top - self.land.floor(e + a, n + b) > TREE:
                return True
        return any(abs(e - x) < wide + 3 and abs(n - y) < wide + 3 and belly < self.land.floor(x, y) + tall for x, y, wide, tall in SOLID)

    def _crash(self):
        """The helicopter is lost, and with it the mission it was on."""
        e, n, up = self.place
        self.wreck = {'e': e, 'n': n, 'up': max(self.land.floor(e, n), min(up - BELLY, self.tops(e, n) - 5)), 'way': self.heading}
        if self.mission['done'] is None:
            self._finish(False)
        self.speed, self.turn, self.pitch, self.roll, self.danger = [0.0, 0.0, 0.0], 0.0, 0.0, 0.0, False
        self._to('crash')

    def _aftermath(self, dt):
        """The view draws back from the fire; then the next helicopter stands ready."""
        w = self.wreck
        e, n = (min(MIDDLE[i] - EDGE, max(EDGE, w[k] - f(w['way']) * 48)) for i, k, f in ((0, 'e', math.sin), (1, 'n', math.cos)))
        goal = e, n, max(self.lowest(e, n), self.lowest(*self.place[:2]), w['up']) + 14
        self.place = [ease(p, g, dt, 1.1) for p, g in zip(self.place, goal)]
        if self.time - self.phase_at > CRASH_S:
            self._fresh()
            self._next()

    def _next(self):
        self.number += 1
        if self.number == len(MISSIONS):
            self.mission = None
            return self._to('result')
        kind, limit = MISSIONS[self.number]
        m = self.mission = {'kind': kind, 'left': float(limit), 'at': self.time, 'done': None, 'aboard': False}
        if kind == 'hiker':
            m['person'] = list(self.random.choice(HIKERS))
        elif kind == 'winch':
            m['person'], m['up'] = list(self.random.choice(WOODS)), 0.0
        elif kind == 'fire':
            m.update(site=self.random.choice(FIRES), spots=[], tank=0.0, spread=self.time + BRIEF_S + SPREAD_S, pouring=False)
            for _ in range(5):
                self._ignite()
        else:
            e, n = self.random.choice(FLOCKS)
            m['sheep'] = [{'e': e + self.random.uniform(-16, 16), 'n': n + self.random.uniform(-16, 16), 'way': self.random.uniform(0, 6.28), 'pace': 0.0}
                          for _ in range(SHEEP)]
        self._to('fly')

    def _ignite(self):
        m = self.mission
        if m['spots']:
            old = self.random.choice(m['spots'])
            a, d = self.random.uniform(0, 6.28), self.random.uniform(15, 24)
            m['spots'].append([old[0] + math.sin(a) * d, old[1] + math.cos(a) * d, 1.0])
        else:
            m['spots'].append([*m['site'], 1.0])

    def _finish(self, solved):
        m = self.mission
        m['done'], m['at'] = solved, self.time
        m['points'] = SOLVED + EACH_SECOND * int(m['left']) if solved else 0
        self.score += m['points']
        self.log.append((m['kind'], m['points']))

    def apart(self, e, n):
        return math.hypot(self.place[0] - e, self.place[1] - n)

    def _mission(self, dt):
        m = self.mission
        if m['done'] is not None:
            if self.time - m['at'] > DONE_S:
                self._next()
            return
        if self.time - m['at'] > BRIEF_S:
            m['left'] -= dt
            if m['left'] <= 0:
                return self._finish(False)
        getattr(self, '_' + m['kind'])(m, dt)

    def _home(self):
        return self.landed and self.apart(*BASE) < PAD

    def _hiker(self, m, dt):
        if m['aboard']:
            if self._home():
                self._finish(True)
        elif self.landed and self.apart(*m['person']) < 45:             # comes running once the skids are down
            e, n = self.place[0] - m['person'][0], self.place[1] - m['person'][1]
            far = math.hypot(e, n)
            if far < 4:
                m['aboard'] = True
            else:
                m['person'] = [m['person'][0] + e / far * 7 * dt, m['person'][1] + n / far * 7 * dt]

    def _winch(self, m, dt):
        if m['aboard']:
            if self._home():
                self._finish(True)
            return
        steady = self.apart(*m['person']) < 7 and self.above < 25 and math.hypot(*self.speed[:2]) < 4
        m['steady'] = steady
        m['up'] = min(1.0, m['up'] + dt / WINCH_S) if steady else max(0.0, m['up'] - dt / WINCH_S / 2)
        m['aboard'] = m['up'] >= 1

    def aim(self):
        """Where the water lands: as far ahead as the crew can still see the ground on the wall."""
        far = max(14.0, min(140.0, self.height() * 3.5))
        return self.place[0] + math.sin(self.heading) * far, self.place[1] + math.cos(self.heading) * far

    def _fire(self, m, dt):
        if self.apart(*POND) < POND_WIDE and self.height() < 14 and math.hypot(*self.speed[:2]) < 12:
            m['tank'] = min(1.0, m['tank'] + dt / SCOOP_S)
        m['pouring'] = m['tank'] > 0 and any(self.sticks.get(p, {}).get('pour') for p in self.crew)
        if m['pouring']:
            m['tank'] = max(0.0, m['tank'] - dt / POUR_S)
            e, n = self.aim()
            for spot in m['spots']:
                if math.hypot(spot[0] - e, spot[1] - n) < 17:
                    spot[2] -= dt * 1.1
            m['spots'] = [s for s in m['spots'] if s[2] > 0]
            if not m['spots']:
                return self._finish(True)
        for spot in m['spots']:
            spot[2] = min(1.0, spot[2] + dt * .02)
        if self.time > m['spread']:
            m['spread'] = self.time + SPREAD_S
            if len(m['spots']) < SPOTS:
                self._ignite()

    def _flock(self, m, dt):
        middle = [sum(s[k] for s in m['sheep']) / SHEEP for k in 'en']
        home = 0
        for i, s in enumerate(m['sheep']):
            inside = math.hypot(s['e'] - FOLD[0], s['n'] - FOLD[1]) < FOLD_WIDE
            home += inside
            e, n = s['e'] - self.place[0], s['n'] - self.place[1]
            far = math.hypot(e, n) or 1
            push = max(0.0, 1 - far / 75) if self.height() < 45 and not inside else 0.0
            if inside:                                                   # the gate shuts behind it
                e, n, want = FOLD[0] - s['e'], FOLD[1] - s['n'], .5 if math.hypot(s['e'] - FOLD[0], s['n'] - FOLD[1]) > FOLD_WIDE - 7 else 0
            elif push > 0:                                               # away from the wind, together with the others
                e, n = e / far + (middle[0] - s['e']) * .02, n / far + (middle[1] - s['n']) * .02
                near = math.hypot(FOLD[0] - s['e'], FOLD[1] - s['n'])
                if near < 60:                                            # it smells the fold
                    e, n = e + (FOLD[0] - s['e']) / near * 1.1, n + (FOLD[1] - s['n']) / near * 1.1
                want = 4 + 8 * push
            else:
                e, n, want = math.sin(self.time * .2 + i * 2), math.cos(self.time * .17 + i * 3), .25
            s['pace'] = ease(s['pace'], want, dt, .5)
            s['way'] += math.remainder(math.atan2(e, n) - s['way'], 2 * math.pi) * min(1, dt * 4)
            s['e'] = min(MIDDLE[0] - EDGE, max(EDGE, s['e'] + math.sin(s['way']) * s['pace'] * dt))
            s['n'] = min(MIDDLE[1] - EDGE, max(EDGE, s['n'] + math.cos(s['way']) * s['pace'] * dt))
        m['home'] = home
        if home >= HOME_ENOUGH:
            self._finish(True)

    # ---- the end of a duty ---------------------------------------------------
    def _write_name(self, dt):
        e, s = self.entry, self.sticks.get(self.pilot, {'x': 0, 'y': 0, 'start': False})
        way = (0, 1 if s['y'] > 0 else -1) if abs(s['y']) > .55 else (-1 if s['x'] < 0 else 1, 0) if abs(s['x']) > .6 else (0, 0)
        if way == (0, 0):
            e['held'], e['next'] = 0, 0.0
        elif self.time >= e['next'] and not (way[0] and e['held']):      # one step per push, sideways never repeats
            e['held'] += 1
            e['next'] = self.time + (.32 if e['held'] == 1 else .11)
            if way[1]:
                e['at'] = (e['at'] - way[1]) % len(WHEEL)
            elif way[0] < 0 and e['name']:
                e['at'], e['name'] = WHEEL.index(e['name'][-1]), e['name'][:-1]
        sign, tapped = WHEEL[e['at']], self._tapped()
        finish = self.time - self.phase_at > NAME_S or s['start'] and self.time - self.phase_at > 1 or tapped and sign == '<'
        if tapped and sign != '<' and (not s['start'] or e['at'] and len(e['name']) < NAME_LENGTH):      # START keeps a letter just chosen
            e['name'] += sign
            e['at'] = len(WHEEL) - 1 if len(e['name']) == NAME_LENGTH else 0
        if finish:
            self.mine = self.board.add(e['name'], self.score, sum(points > 0 for _, points in self.log), max(1, len(self.crew)))
            self._to('board')

    def _paperwork(self, dt):
        waited = self.time - self.phase_at
        if self.phase == 'result' and (waited > RESULT_S or waited > 2 and self._tapped()):
            self._tapped()
            self.entry = {'name': '', 'at': 0, 'next': 0.0, 'held': 0}
            self._to('name' if self.score else 'board')
        elif self.phase == 'name':
            self._write_name(dt)
        elif self.phase == 'board':
            if waited > 1.5 and self._tapped():
                self._duty()
            elif waited > BOARD_S:
                self._rest()

    # ---- flight ----------------------------------------------------------
    def lowest(self, e, n):
        """How low the eyes may go here: the ground, or the treetops around."""
        return max(self.land.floor(e, n) + EYE, max(self.tops(e + a, n + b) for a, b in ((0, 0), (4, 0), (-4, 0), (0, 4), (0, -4))) + 3)

    def _autopilot(self):
        goal = TOUR[self.goal]
        e, n = goal[0] - self.place[0], goal[1] - self.place[1]
        if math.hypot(e, n) < 170:
            self.goal = (self.goal + 1) % len(TOUR)
        off = math.remainder(math.atan2(e, n) - self.heading, 2 * math.pi)
        s, c = math.sin(self.heading), math.cos(self.heading)
        ahead = [self.lowest(self.place[0] + s * d + c * a, self.place[1] + c * d - s * a) for d in (0, 50, 100, 170, 240, 320) for a in (-d / 5 - 15, 0, d / 5 + 15)]
        height = max(ahead) + 58 + 12 * math.sin(self.time * .07)
        return {'x': max(-.55, min(.55, off * 1.3)), 'y': .5, 'x2': 0, 'y2': max(-.6, min(.9, (height - self.place[2]) * .08))}

    def step(self, dt):
        self.time += dt
        if self.pilot is not None:
            s = self.sticks.get(self.pilot, {'x': 0, 'y': 0, 'x2': 0, 'y2': 0})
            self.idle = 0.0 if any(abs(s[k]) > .15 for k in ('x', 'y', 'x2', 'y2')) or s.get('a') or s.get('pour') else self.idle + dt
            if self.idle > IDLE_S and self.phase == 'fly':
                self._rest()
        if self.phase == 'crash':
            return self._aftermath(dt)
        if self.phase != 'fly':
            self._paperwork(dt)
        if self.pilot is None or self.phase != 'fly':
            s = self._autopilot()

        def stick(key):                                 # nothing near the middle, fine beside it
            v = s[key]
            return math.copysign(max(0, abs(v) - .12) / .88, v) * (.45 + .55 * abs(v))
        flown = self.pilot is not None and self.phase == 'fly'      # the autopilot stays above the woods, a person has to
        self.above = self.place[2] - self.lowest(*self.place[:2])
        above = self.place[2] - self.land.floor(*self.place[:2]) - EYE if flown else self.above
        self.landed = landed = above < .15 and stick('y2') <= 0
        y, side = stick('y'), stick('x2')
        want = [0, 0, 0] if landed else [y * (FORWARD if y > 0 else BACK), side * SIDE, stick('y2') * (CLIMB if stick('y2') > 0 else SINK)]
        if want[2] < 0:
            want[2] = max(want[2], -above * .9 - .4)     # soft landing
        before = self.speed[:]
        for i, seconds in enumerate((.35, .35, .2) if landed else (1.9, 1.2, .8)):
            self.speed[i] = ease(self.speed[i], want[i], dt, seconds)
        self.turn = ease(self.turn, 0 if landed else stick('x') * TURN_RATE, dt, .7)
        self.heading = math.remainder(self.heading + self.turn * dt, 2 * math.pi)
        push = (self.speed[0] - before[0]) / dt
        self.pitch = ease(self.pitch, math.radians(max(-4, min(4, -push * .28 - self.speed[0] * .03))), dt, .5)
        self.roll = ease(self.roll, math.radians(max(-6, min(6, math.degrees(self.turn) * self.speed[0] * .005 + self.speed[1] * .22))), dt, .5)
        self.place = [p + v * dt for p, v in zip(self.place, self.velocity())]
        self.blocked = max(0.0, self.blocked - dt)
        for i in (0, 1):                                # the edge of the heath holds the helicopter gently
            inside = min(MIDDLE[i] - EDGE, max(EDGE, self.place[i]))
            if inside != self.place[i]:
                self.place[i], self.blocked = inside, 2.0
        low = self.land.floor(*self.place[:2]) + EYE if flown else self.lowest(*self.place[:2])
        if flown:
            way = self.velocity()
            if self.hits(*self.place) or self.place[2] < low - .02 and math.hypot(*way[:2]) > TOUCHDOWN:
                return self._crash()
            ahead = [[p + v * t for p, v in zip(self.place, way)] for t in WARN_S]
            self.danger = any(self.hits(*p) for p in ahead) or math.hypot(*way[:2]) > TOUCHDOWN and \
                any(p[2] < self.land.floor(*p[:2]) + BELLY for p in ahead[:3])
        if self.place[2] < low:
            self.place[2] = ease(self.place[2], low, dt, .12) if low - self.place[2] < 25 else low
            self.speed[2] = max(0.0, self.speed[2])
        self.place[2] = min(self.place[2], self.land.floor(*self.place[:2]) + CEILING)
        if self.mission and self.phase == 'fly':
            self._mission(dt)

    def velocity(self):
        s, c = math.sin(self.heading), math.cos(self.heading)
        ahead, right, up = self.speed
        return [ahead * s + right * c, ahead * c - right * s, up]

    # ---- what everyone sees ------------------------------------------------
    def height(self):
        return max(0, self.place[2] - EYE - self.land.floor(*self.place[:2]))

    def target(self):
        """Where to fly now, or None."""
        m = self.mission
        if m is None or m['done'] is not None:
            return None
        if m['aboard']:
            return BASE
        if m['kind'] in ('hiker', 'winch'):
            return tuple(m['person'])
        if m['kind'] == 'fire':
            return POND if m['tank'] < .05 or self.apart(*POND) < POND_WIDE * 1.5 and m['tank'] < 1 else tuple(m['spots'][0][:2])
        strays = [s for s in m['sheep'] if math.hypot(s['e'] - FOLD[0], s['n'] - FOLD[1]) >= FOLD_WIDE] or m['sheep']
        return sum(s['e'] for s in strays) / len(strays), sum(s['n'] for s in strays) / len(strays)

    def _orders(self):
        """What the mission wants right now: one line, and its colour."""
        m, target = self.mission, self.target()
        far = self.apart(*target)
        if m['aboard']:
            return ('LAND ON THE H AT THE HOSPITAL' if far < 200 else 'FLY TO THE HOSPITAL'), 2
        if m['kind'] == 'hiker':
            return ('HOLD STILL   THE HIKER IS COMING' if self.landed and far < 45 else 'LAND BESIDE THE ORANGE SMOKE'), 6
        if m['kind'] == 'winch':
            if m.get('steady'):
                return f"HOLD STEADY   WINCH {round(m['up'] * 100)} %", 2
            return ('LOWER   CLOSE ABOVE THE TREES' if far < 7 and self.above >= 25 else 'HOVER ABOVE THE RED SMOKE'), 6
        if m['kind'] == 'fire':
            if target == POND:
                if far < POND_WIDE:
                    return (f"TAKING WATER {round(m['tank'] * 100)} %", 0) if self.height() < 14 else ('LOWER   DOWN TO THE WATER', 6)
                return 'FETCH WATER FROM THE POND', 0
            return 'HOLD RT   WATER ON THE FLAMES', 1
        return f"DRIVE THE SHEEP TO THE FOLD   {m.get('home', 0)} OF {HOME_ENOUGH}", 6

    def texts(self):
        if self.phase == 'result':
            lines = [['DUTY COMPLETE', 5.2, 1.9, 2]]
            lines += [[f"{NAMES[kind]}   {points if points else 'FAILED'}", 1.9 - 2.3 * i, 1.3, 5 if points else 1] for i, (kind, points) in enumerate(self.log)]
            return [[t, wall, y, size, colour] for wall in WALLS for t, y, size, colour in lines + [[f'{self.score} POINTS', -8.6, 2.0, 6]]]
        if self.phase == 'name':
            return self._name_texts()
        if self.phase == 'board':
            return self._board_texts(3.7) + [['PRESS A TO FLY AGAIN', wall, -13.0, 1.5, 2] for wall in WALLS]
        if self.phase == 'crash':
            last = self.number == len(MISSIONS) - 1
            return [[t, wall, y, size, colour] for wall in WALLS for t, y, size, colour in (
                ('HELICOPTER LOST', 5.2, 2.0, 1), *([] if last else [('A NEW ONE IS READY AT THE HOSPITAL', 2.3, 1.25, 5)]))]
        if self.demo:
            page = int(self.time / 12) % 3
            head = [['HELICOPTER OVER THE HEATH', wall, 5.2, 1.5, 0] for wall in WALLS] if page < 2 else self._board_texts(3.7)
            return head + [['PRESS A TO FLY RESCUE MISSIONS', wall, -13.0, 1.5, 2] for wall in WALLS]
        m, front = self.mission, 180
        speed = round(math.hypot(*self.speed[:2]) * 3.6)
        out = [[f'HEIGHT {round(self.height()):>3} M   {speed:>3} KM/H   SCORE {self.score}', front, -15.4, 1.1, 0]]
        if m['done'] is not None:
            return out + ([['MISSION COMPLETE', front, 4.6, 2.1, 2], [f"+{m['points']}", front, 1.4, 2.0, 6]] if m['done'] else
                          [['TOO LATE', front, 4.6, 2.1, 1], ['ON TO THE NEXT MISSION', front, 1.6, 1.3, 5]])
        since = self.time - m['at']
        if since < BRIEF_S:
            out += [[f'MISSION {self.number + 1} OF {len(MISSIONS)}', front, 5.6, 1.2, 0], [NAMES[m['kind']], front, 3.2, 1.9, 6]]
            if self.number == 0:
                out += [['LEFT STICK   FORWARD AND TURN', front, -9.6, 1.25, 5], ['RIGHT STICK   UP AND DOWN', front, -11.8, 1.25, 5]]
        else:
            order, colour = self._orders()
            out += [[order, front, 5.9, 1.25, colour], [f"TIME {int(m['left']) // 60}:{int(m['left']) % 60:02d}", front, 3.7, 1.25, 1 if m['left'] < 30 else 5]]
            if m['kind'] == 'fire' and m['tank'] > 0:
                out.append([f"WATER {round(m['tank'] * 100)} %", front, -13.3, 1.1, 0])
        if self.danger and self.time % .5 < .36:
            out.append(['PULL UP', front, -1.6, 2.6, 1])
        if self.blocked:
            out.append(['EDGE OF THE HEATH   TURN AROUND', front, 1.4, 1.4, 1])
        target = self.target()
        far, off = self.apart(*target), math.degrees(math.atan2(target[0] - self.place[0], target[1] - self.place[1]) - self.heading)
        if far > 60:
            wall = round((180 + off) % 360 * 2) / 2
            if abs((wall - front + 180) % 360 - 180) > 24:               # not beside the orders on the front wall
                out.append([f'{round(far, -1):.0f} M', wall, 5.6, 1.5, 6])
            else:
                out.append([f'{round(far, -1):.0f} M', wall, 1.5, 1.2, 6])
        return out

    def _board_texts(self, top):
        rows = self.board.rows(mine=[self.mine])
        lines = [('BEST CREWS EVER', 6.0, 1.5, 0)] + [(f"{place} {e['name']:<{NAME_LENGTH}} {e['score']:>6}", top - 1.75 * i, 1.2, 6 if e is self.mine else 5)
                                                      for i, (place, e) in enumerate(rows)]
        if not rows:
            lines.append(('NOBODY YET   BE THE FIRST', 1.0, 1.2, 6))
        return [[text, wall, y, size, colour] for wall in WALLS for text, y, size, colour in lines]

    def _name_texts(self):
        e, rank, out = self.entry, self.board.rank(self.score), []
        sign = WHEEL[e['at']]
        for wall in WALLS:
            out += [['WELL FLOWN', wall, 5.6, 1.9, 2], [f'{self.score} POINTS   PLACE {rank} EVER', wall, 2.9, 1.3, 5],
                    ['UP AND DOWN  LETTER', wall, -7.2, 1.2, 5], ['A  NEXT      LEFT  BACK', wall, -9.2, 1.2, 5], ['START  FINISHED', wall, -11.2, 1.2, 5]]
            for i in range(NAME_LENGTH):
                letter, here = e['name'][i] if i < len(e['name']) else '-', i == len(e['name']) and sign != '<'
                out.append([('-' if sign == ' ' else sign) if here else letter, wall + (i - (NAME_LENGTH - 1) / 2) * 3.1, -2.4, 3.0, 6 if here else 5 if i < len(e['name']) else 0])
            if sign == '<':
                out.append(['A  SAVE THIS NAME', wall, -5.2, 1.3, 6])
        return out

    def things(self):
        """Everything that stands, burns or runs on the heath: kind, east, north, height of the ground, and what it needs."""
        def at(kind, e, n, *more):
            return [kind, round(e, 1), round(n, 1), round(self.land.floor(e, n), 1), *more]
        out, m = [at('pad', *BASE), at('pond', *POND, POND_WIDE), at('fold', *FOLD, FOLD_WIDE)], self.mission
        if self.wreck:
            w = self.wreck
            out.append(['wreck', round(w['e'], 1), round(w['n'], 1), round(w['up'], 1), round(w['way'], 2), round(self.time - self.phase_at, 2)])
        if m is None:
            return out
        if m['kind'] in ('hiker', 'winch') and not m['aboard']:
            e, n = m['person']
            if m['kind'] == 'hiker':
                out += [at('smoke', e + 6, n + 6, 0, 1.0), at('person', e, n, 1)]
            else:
                out.append(['smoke', e, n, round(max(self.land.floor(e, n), self.tops(e, n) - 6), 1), 3, 1.0])
        elif m['kind'] == 'fire':
            out += [at('fire', *spot[:2], round(spot[2], 2)) for spot in m['spots']]
            if m['tank'] > 0 and self.target() != POND:
                e, n = self.aim()
                out.append(at('aim', e, n, 15, int(m['pouring'])))
        elif m['kind'] == 'flock':
            out += [at('sheep', s['e'], s['n'], round(s['way'], 2), round(s['pace'], 1)) for s in m['sheep']]
        target = self.target()
        if target and self.apart(*target) > 70:
            out.append(at('beam', *target))
        return out

    def dial(self):
        """For the winch: where the person is below, right and ahead in metres. The walls end above the ground right below."""
        m = self.mission
        if not m or m['kind'] != 'winch' or m['aboard'] or m['done'] is not None or self.apart(*m['person']) > 60:
            return None
        e, n = m['person'][0] - self.place[0], m['person'][1] - self.place[1]
        s, c = math.sin(self.heading), math.cos(self.heading)
        return [round(e * c - n * s, 1), round(e * s + n * c, 1), int(bool(m.get('steady')))]

    def state(self):
        velocity = self.velocity()
        return {'eye': [round(v, 3) for v in self.place], 'speed': [round(v, 3) for v in velocity], 'heading': round(self.heading, 5),
                'turn': round(self.turn, 5), 'pitch': round(self.pitch, 5), 'roll': round(self.roll, 5), 's': round(self.time, 3),
                'texts': self.texts(), 'things': self.things(), 'dial': self.dial()}

    def news(self):
        info = 'Sightseeing flight' if self.demo else NAMES[self.mission['kind']].capitalize() if self.mission else f'{self.score} points'
        return {'crew': self.crew, 'demo': self.demo, 'phase': self.phase, 'info': info}
