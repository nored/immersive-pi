"""Even out the overlaps between projectors by hand, from the app "Room Scan" at the wall.

  hand.py ROOM.json CONTROL-PI:8080 --state LINES.json [--start EDGES.json ...] [--port 8765]

Black is not black: where two projectors overlap it is brighter. Each border of a projector's
light is a line with a few points. Outside of it light is added until the border disappears.
The person at the wall drags the points and sets the light; the wall follows at once.
Added light is grey, with red or blue on top if wanted. Green is never the strongest colour.
"""
import argparse
import copy
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

import black_map as B
import measure as M

FADE = 1.0                                               # metres until the added light has run out
SHARP = .003                                             # half the width of the step at the line
STRONGEST, COLOUR = .6, .6                               # light at the end of the slider, 1 = picture value 80; most extra red or blue
RING, STROKE, RING_LIGHT = .07, .008, .06                # the marks around the points, metres and light
REST = .3                                                # seconds without a change until the wall gets the full resolution
SCOPES = ('line', 'point', 'picture')


def light_of(slider):
    """Slider positions (brightness, red, blue) as light in red, green, blue."""
    s = np.asarray(slider, float)
    return (STRONGEST * s[..., :1] ** 2) * np.stack([1 + COLOUR * s[..., 1], np.ones(s.shape[:-1]), 1 + COLOUR * s[..., 2]], -1)


def simplify(p, tolerance):
    """The points that are needed to follow a curve this closely."""
    a, b = p[0], p[-1]
    d = (b - a) / max(np.linalg.norm(b - a), 1e-9)
    off = np.abs((p - a) @ [-d[1], d[0]])
    k = int(off.argmax())
    if off[k] <= tolerance or len(p) < 3:
        return [a, b]
    return simplify(p[:k + 1], tolerance)[:-1] + simplify(p[k:], tolerance)


class Line:
    """One stretch of the border of projector m's light on wall w."""
    def __init__(self, w, m, centre, points):
        self.w, self.m, self.centre = w, m, np.array(centre, float)
        self.points = np.array(points, float)
        self.slider = np.zeros((len(points), 3))             # per point: brightness, red, blue
        self.rgb = None                                      # per point: light measured by the camera, instead of the sliders
        self.used = False                                    # not on the wall until somebody works on it
        self.key = f'{M.WALLS[w]}-{m + 1}-{"left" if self.points[:, 0].mean() < self.centre[0] else "right"}'

    def turns(self, u, y):
        """Direction seen from inside, counted from the floor."""
        return np.mod(np.arctan2(y - self.centre[1], u - self.centre[0]) + np.pi / 2, 2 * np.pi)

    def valid(self, points):
        turn, length = self.turns(*points.T), np.linalg.norm(np.diff(points, axis=0), axis=1)
        return bool((np.diff(turn) > .01).all() and (length > .04).all() and (np.abs(points[:, 1]) < 2.2).all()
                    and (np.abs(points - self.points) < 3).all())

    def light(self, u, y):
        """Light to add at wall positions, before it is shared between projectors."""
        p, c = self.points, self.centre
        step = np.diff(p, axis=0)
        length = np.linalg.norm(step, axis=1)
        normal = np.c_[step[:, 1], -step[:, 0]] / length[:, None]
        reach = (normal * (p[:-1] - c)).sum(1)
        normal, reach = normal * np.sign(reach)[:, None], np.abs(reach)
        x, z = (u - c[0]).astype(np.float32), (y - c[1]).astype(np.float32)
        away = [x * np.float32(a) + z * np.float32(b) for a, b in normal]
        far = np.max([a - np.float32(r) for a, r in zip(away, reach)], 0)
        at = np.flatnonzero((far > -SHARP) & (far < FADE))
        x, z, far = x.ravel()[at], z.ravel()[at], far.ravel()[at]
        k = np.searchsorted(self.turns(*p[1:-1].T), np.mod(np.arctan2(z, x) + np.pi / 2, 2 * np.pi)) if len(p) > 2 else np.zeros(len(at), int)
        a = np.stack([v.ravel()[at] for v in away])[k, np.arange(len(at))]
        ray = reach[k] / np.maximum(a, 1e-6)                 # where the view from inside crosses the line
        t = ((x * ray + c[0] - p[k, 0]) * step[k, 0] + (z * ray + c[1] - p[k, 1]) * step[k, 1]) / length[k] ** 2
        beyond = np.maximum(np.where(k == 0, -t, 0), np.where(k == len(step) - 1, t - 1, 0)) * length[k]
        weight = np.clip((a - reach[k]) / (2 * SHARP) + .5, 0, 1) * (.5 + .5 * np.cos(np.pi * np.clip(far / FADE, 0, 1)))
        weight = weight * np.clip(2 - beyond / .15, 0, 1)
        t = np.clip(t, 0, 1)[:, None]
        value = light_of(self.slider) if self.rgb is None else self.rgb
        out = np.zeros((u.size, 3), np.float32)
        out[at] = weight[:, None] * (value[k] * (1 - t) + value[k + 1] * t)
        return out.reshape(*u.shape, 3)


class Hand:
    def __init__(self, room, walls, state=None, start=()):
        self.room, self.walls, self.state = room, walls, state
        self.names = [g['node'] for g in room.geometry]
        base = M.Room(room)
        self.where = {n: tuple(np.nan_to_num(v, nan=1e3) for v in base.where[n]) for n in range(12)}
        self.curve = {n: list(M.CURVE[n // 3 % 2]) for n in range(12)}
        self.tint = np.zeros((12, 3))                        # sliders for the whole picture of each projector
        self.lines = [line for e in base.edges for line in self.split(e)]
        self.load(base, start)
        order = lambda line: (line.w, line.points[:, 0].mean())
        self.lines.sort(key=order)
        self.weights = {(w, m, n): self.weight(m, n) for w in range(4) for n in range(3 * w, 3 * w + 3)
                        for m in {line.m for line in self.lines if line.w == w} if m != n}
        # while a finger moves, a quarter of the pixels keeps the wall close behind it
        half = lambda v: cv2.resize(v, (B.W // 2, B.H // 2), interpolation=cv2.INTER_AREA)
        self.coarse = {n: tuple(half(v) for v in self.where[n]) for n in range(12)}, {k: half(v) for k, v in self.weights.items()}
        self.rough, self.travel = set(), []
        self.parts, self.at, self.point, self.scope, self.hidden = {}, 0, 0, 'line', False
        self.undo, self.last, self.reply = [], {}, {}
        self.lock, self.wake, self.dirty, self.error = threading.RLock(), threading.Condition(), set(range(12)), None
        self.pool = ThreadPoolExecutor(4)
        self.use(self.lines[0])
        self.walls.send({'cmd': 'stop'})
        self.walls.send(*[{'cmd': 'testpattern', 'node': n, 'kind': 'color', 'on': True, 'panel': True, 'color': [0, 0, 0]} for n in self.names])
        self.render()

    def split(self, e):
        """The stretches of a calculated border that lie in the picture, as lines with few points."""
        wanted = np.flatnonzero(e.wanted)
        p = e.points() + np.c_[np.cos(e.turn), np.sin(e.turn)] * e.shift[:, None]
        for run in np.split(wanted, np.flatnonzero(np.diff(wanted) > 5) + 1):
            if len(run) > 12:
                yield Line(e.w, e.m, e.centre, simplify(p[run], .015))

    def load(self, base, start):
        """What was set by hand before; otherwise what the camera measured."""
        for file in start:
            measured = M.Room(self.room, Path(file))
            self.curve.update({n: np.mean(c, 0).tolist() for n, c in measured.curve.items() if c != base.curve[n]})
            for e in measured.edges:
                if not e.known.any():
                    continue
                for line in self.split(e):
                    near = np.linalg.norm(e.points()[:, None] - line.points[None], axis=2)
                    near[~e.known] = 9
                    grey = e.level.mean(1)
                    line.slider[:, 0] = [np.sqrt(np.clip(np.median(grey[np.argsort(d)[:15]]), 0, STRONGEST) / STRONGEST) for d in near.T]
                    line.used = True
                    self.lines = [line if x.key == line.key else x for x in self.lines]
        if self.state and self.state.exists():
            saved = json.loads(self.state.read_text())
            self.tint = np.array(saved['tint'])
            self.curve = {int(n): c for n, c in saved['curve'].items()}
            for line in self.lines:
                if line.key in saved['lines']:
                    v = saved['lines'][line.key]
                    line.points, line.slider, line.used = np.array(v['points']), np.array(v['slider']), v['used']

    def store(self):
        if self.state:
            with self.lock:
                text = json.dumps({'curve': self.curve, 'tint': self.tint.tolist(), 'lines': {
                    x.key: dict(points=x.points.round(5).tolist(), slider=x.slider.round(5).tolist(), used=x.used) for x in self.lines}})
            fresh = self.state.with_suffix('.new')
            fresh.write_text(text)
            fresh.replace(self.state)

    def weight(self, m, n):
        """Projector n's part of the light added outside of projector m's border, for every pixel."""
        w = n // 3
        c, r = np.meshgrid(np.arange(0, B.W + 1, 8), np.arange(0, B.H + 1, 8))
        u, y = self.room.on_wall(n, w, np.c_[c.ravel(), r.ravel()].astype(float))
        u, y = np.nan_to_num(u, nan=1e3), np.nan_to_num(y, nan=1e3)
        share = {a: self.room.share(a, w, u, y) for a in range(3 * w, 3 * w + 3) if a != m}
        part = np.where(share[n] > 0, share[n] / np.maximum(sum(share.values()), 1e-6), 0).reshape(c.shape).astype(np.float32)
        x, z = np.meshgrid((np.arange(B.W, dtype=np.float32) + .5) / 8, (np.arange(B.H, dtype=np.float32) + .5) / 8)
        u, _ = self.where[n]
        return cv2.remap(part, x, z, cv2.INTER_LINEAR) * ((u > -.02) & (u < self.room.length[w] + .02))

    # what the person does

    def line(self):
        return self.lines[self.at]

    def owners(self, line):
        return [n for n in range(3 * line.w, 3 * line.w + 3) if n != line.m]

    def use(self, line):
        """A line nobody worked on starts with the usual light, so that there is something to see."""
        if not line.used:
            alike = [x.slider[:, 0].mean() for x in self.lines if x.used and x.w % 2 == line.w % 2]
            line.slider[:, 0], line.used = np.median(alike) if alike else .3, True

    def touch(self, projectors):
        with self.wake:
            self.dirty |= set(projectors)
            self.wake.notify_all()

    def values(self):
        line = self.line()
        return self.tint[line.m] if self.scope == 'picture' else line.slider[self.point] if self.scope == 'point' else line.slider.mean(0)

    def act(self, a):
        line, kind = self.line(), a['do']
        if kind == 'line':
            i = int(a['line'])
            if not 0 <= i < len(self.lines):
                raise ValueError('no such line')
            self.at = i
            self.point = min(max(int(a.get('point', 0)), 0), len(self.line().points) - 1)
            self.use(self.line())
            self.touch([n for w in {line.w, self.line().w} for n in range(3 * w, 3 * w + 3)])      # the marks move
        elif kind == 'scope':
            if a['scope'] not in SCOPES:
                raise ValueError('no such choice')
            self.scope = a['scope']
            self.touch(range(3 * line.w, 3 * line.w + 3))
        elif kind == 'begin':                                # a finger went down: this is where undo leads back to
            self.undo.append((self.at, line.points.copy(), line.slider.copy(), self.tint.copy()))
            del self.undo[:-100]
        elif kind == 'undo':
            if self.undo:
                self.at, points, slider, self.tint = self.undo.pop()
                line = self.line()
                line.points, line.slider = points, slider
                self.point = min(self.point, len(points) - 1)
                self.touch(range(12))
        elif kind == 'move':
            if self.scope != 'picture':
                p = line.points.copy()
                p[self.point if self.scope == 'point' else slice(None)] += [float(a['u']), float(a['y'])]
                if np.isfinite(p).all() and line.valid(p):
                    line.points = p
                    self.touch(range(3 * line.w, 3 * line.w + 3))
        elif kind == 'set':
            c, value = ('light', 'red', 'blue').index(a['what']), float(np.clip(float(a['value']), 0, 1))
            if not np.isfinite(value):
                raise ValueError('not a number')
            if self.scope == 'picture':
                self.tint[line.m, c] = value
                self.touch([line.m])
            else:
                if self.scope == 'point':
                    line.slider[self.point, c] = value
                else:
                    line.slider[:, c] = np.clip(line.slider[:, c] + value - line.slider[:, c].mean(), 0, 1)
                self.touch(self.owners(line))
        elif kind == 'result':
            self.hidden = bool(a['on'])
            self.touch(range(12))
        else:
            raise ValueError('unknown command')

    def handle(self, ask):
        """Everything the app sends. A request that was repeated because the Wi-Fi dropped the answer counts once."""
        with self.lock:
            who, number = str(ask.get('who', '')), int(ask.get('n', 0))
            if ask.get('do') and ask.get('trip'):
                self.travel.append(float(ask['trip']))
            if ask.get('do') and self.last.get(who) != number:
                self.last[who] = number
                for a in ask['do']:
                    self.act(a)
            line = self.line()
            return dict(wall=line.w, line=self.at, point=self.point, scope=self.scope, hidden=self.hidden, projector=line.m + 1,
                        undo=len(self.undo), error=self.error, length=[float(x) for x in self.room.length], values=[round(float(x), 5) for x in self.values()],
                        lines=[dict(wall=x.w, projector=x.m + 1, used=x.used, points=x.points.round(4).tolist()) for x in self.lines])

    # the wall

    def rings(self, n, line, points, where):
        """Marks around the points that move, shared between projectors like any picture."""
        u, y = where
        out = np.zeros(u.shape, np.float32)
        if n // 3 != line.w:
            return out
        for pu, py in points:
            near = np.flatnonzero((np.abs(u - pu) < RING + STROKE) & (np.abs(y - py) < RING + STROKE))
            if len(near):
                a, b = u.ravel()[near], y.ravel()[near]
                ring = np.clip((STROKE / 2 - np.abs(np.hypot(a - pu, b - py) - RING)) / .003 + .5, 0, 1)
                out.ravel()[near] = np.maximum(out.ravel()[near], (RING_LIGHT * ring * self.room.share(n, n // 3, a, b)) ** (1 / B.GAMMA))
        return out

    def map(self, n, lines, tint, marks, fine):
        w = n // 3
        where, weights = (self.where, self.weights) if fine else self.coarse
        total = np.zeros((*where[n][0].shape, 3), np.float32) + np.float32(light_of(tint[n]))
        for x in lines:
            if x.w != w or x.m == n or not x.used:
                continue
            mark = x.points.tobytes() + x.slider.tobytes()
            if self.parts.get((x.key, n, fine), (None,))[0] != mark:
                self.parts[x.key, n, fine] = mark, x.light(*where[n]) * weights[w, x.m, n][..., None]
            total += self.parts[x.key, n, fine][1]
        if (total[..., 0] == total[..., 1]).all() and (total[..., 2] == total[..., 1]).all():
            total = total[..., :1]                           # plain grey is a third of the work for the projector
        toe, power = self.curve[n]
        value = np.where(total > 1e-4, (toe + (M.FULL - toe) * cv2.pow(total, 1 / power).reshape(total.shape)) / 255, 0)
        if marks:
            value = np.maximum(value, self.rings(n, *marks, where[n])[..., None])
        value = value[..., 0] if value.shape[2] == 1 else value
        return {'cmd': 'set_black', 'node': self.names[n], 'black': B.pack(self.names[n], np.minimum(value, 1), toe / 255)['black']}

    def render(self, fine=True):
        """Brings the wall up to date with the newest state. Steps in between are skipped."""
        with self.wake:
            todo, self.dirty = sorted(self.dirty), set()
        if not todo:
            return
        with self.lock:
            lines, tint, line = copy.deepcopy(self.lines), self.tint.copy(), self.line()
            points = [] if self.hidden or self.scope == 'picture' else line.points[[self.point]] if self.scope == 'point' else line.points
            marks, hidden = (copy.deepcopy(line), points.copy()) if len(points) else None, self.hidden
        try:
            self.walls.send(*self.pool.map(lambda n: self.map(n, lines, tint, marks, fine), todo))
            self.rough = self.rough - set(todo) if fine else self.rough | set(todo)
            self.store()
            if fine and hidden and len(todo) == 12:
                self.walls.send({'cmd': 'save', 'message': 'black level'})
            self.error = None
        except Exception:
            self.touch(todo)
            raise

    def run(self):
        times = []
        while True:
            with self.wake:
                live = self.wake.wait_for(lambda: bool(self.dirty), REST if self.rough or self.travel else None)
                if not live:
                    self.dirty |= self.rough
            try:
                start = time.time()
                self.render(fine=not live or self.hidden)
                if live:
                    times.append(time.time() - start)
                elif times:                                  # the finger rests: how fast was it
                    text = f'  {len(times)} pictures, {np.median(times) * 1000:.0f} ms each, slowest {max(times) * 1000:.0f} ms'
                    if self.travel:
                        text += f'; iPhone to Mac and back {np.median(self.travel):.0f} ms, slowest {max(self.travel):.0f} ms'
                    print(text, flush=True)
                    times, self.travel = [], []
                else:
                    self.travel = []
            except Exception as exc:
                traceback.print_exc()
                self.error = f'The room does not answer: {exc}'
                time.sleep(1)


def server(hand, port):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        disable_nagle_algorithm = True                       # answers leave at once
        wbufsize = -1

        def log_message(self, *a):
            pass

        def do_POST(self):
            size = int(self.headers.get('Content-Length', 0))
            if self.path != '/hand' or size > 1 << 20:
                self.send_error(404)
                self.close_connection = True
                return
            try:
                code, reply = 200, hand.handle(json.loads(self.rfile.read(size)))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                code, reply = 400, {'error': str(exc)}
            data = json.dumps(reply).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client):             # an app that was closed is no error
            pass
    return Server(('0.0.0.0', port), Handler)


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('room'), a.add_argument('control', nargs='?', help='host:port, default: the control Pi in site.json'), a.add_argument('--port', type=int, default=8765)
    a.add_argument('--state', type=Path, help='file that keeps the lines'), a.add_argument('--start', nargs='*', default=[], help='files of measure.py to begin with')
    a = a.parse_args()
    if not a.control:
        import sys
        sys.path.append(str(Path(__file__).resolve().parents[2]))
        from shared import site_config
        a.control = f'{site_config.load().control_address}:8080'
    walls = M.Walls(a.control)
    walls.patience = 8
    hand = Hand(B.Room(json.load(open(a.room))), walls, a.state, a.start)
    threading.Thread(target=hand.run, daemon=True).start()
    print('ready, open Room Scan', flush=True)
    server(hand, a.port).serve_forever()
