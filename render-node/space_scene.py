"""Draw what the crew sees through one projector's part of the windows.

The picture covers exactly this node's source_region (viewing directions), so
the normal live warp, blending and corners apply to games just as to films.
Everything is a pure function of the shared clock and the game state:
neighbouring projectors therefore draw identical pixels in their overlap.
"""
import ctypes
import math
import time

import numpy as np

WIDTH, HEIGHT = 1280, 800
STALE_S = 5.0
COLOURS = np.array([[.25, .75, 1], [1, .45, .2], [.35, 1, .45], [1, .35, .85],
                    [1, .7, .35], [1, 1, 1], [1, .85, .3]], np.float32)
FONT = {k: bytes.fromhex(v) for k, v in {
    '0': '3E5149453E', '1': '00427F4000', '2': '4261514946', '3': '2141454B31', '4': '1814127F10', '5': '2745454539',
    '6': '3C4A494930', '7': '0171090503', '8': '3649494936', '9': '064949291E', 'A': '7E1111117E', 'B': '7F49494936',
    'C': '3E41414122', 'D': '7F4141221C', 'E': '7F49494941', 'F': '7F09090901', 'G': '3E4149497A', 'H': '7F0808087F',
    'I': '00417F4100', 'J': '2040413F01', 'K': '7F08142241', 'L': '7F40404040', 'M': '7F020C027F', 'N': '7F0408107F',
    'O': '3E4141413E', 'P': '7F09090906', 'Q': '3E4151215E', 'R': '7F09192946', 'S': '4649494931', 'T': '01017F0101',
    'U': '3F4040403F', 'V': '1F2040201F', 'W': '3F4038403F', 'X': '6314081463', 'Y': '0708700807', 'Z': '6151494543',
    'Ä': '7815141578', 'Ö': '3845444538', 'Ü': '3C4140413C',
    '@': '324979413E', '#': '147F147F14', '!': '00005F0000',
    ' ': '0000000000', '+': '08083E0808', '-': '4040404040',
    '.': '0060600000', ':': '0036360000', '/': '2010080402', '%': '2313086462', '<': '0814224100', '>': '0041221408'}.items()}
VERTEX = '''attribute vec3 a_pos; attribute vec2 a_uv; attribute vec3 a_edge; varying vec2 v_uv; varying vec3 v_col;
void main(){ v_uv=a_uv; v_col=a_edge; gl_Position=vec4(a_pos,1.0); }'''
# uv beyond 5 marks a solid face; otherwise a soft round glow.
FRAGMENT = '''precision mediump float; varying vec2 v_uv; varying vec3 v_col;
void main(){ float f=1.0; if(v_uv.x<5.0){ f=max(0.0,1.0-length(v_uv)); f*=f; } gl_FragColor=vec4(v_col*f,1.0); }'''
# A monster is one still mesh; the graphics chip puts each numbered part in its place.
PARTS = 90
CREATURE = f'''attribute vec3 a_pos; attribute vec2 a_uv; attribute vec3 a_edge; varying vec2 v_uv; varying vec3 v_col;
uniform vec4 u_part[{PARTS}]; uniform vec3 u_tint[{PARTS}]; uniform mat3 u_frame; uniform vec3 u_origin;
uniform vec3 u_sun; uniform vec4 u_view; uniform vec2 u_ahead;
void main(){{ int n=int(a_uv.x+0.5); vec4 part=u_part[n]; vec3 p=u_frame*(part.xyz+a_pos*part.w)+u_origin;
 float across=p.x*u_ahead.y-p.z*u_ahead.x, along=p.x*u_ahead.x+p.z*u_ahead.y, level=length(p.xz);
 float az=degrees(atan(across,along)), el=degrees(atan(p.y,level));
 v_uv=vec2(9.0); v_col=u_tint[n]*(0.15+0.97*max(dot(u_frame*a_edge,u_sun),0.0));
 gl_Position=vec4(az/u_view.x, (u_view.y-el)*2.0/u_view.z-1.0, clamp(length(p)/200.0-1.0,-1.0,1.0), 1.0); }}'''
QUAD = np.array([[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]], np.float32)
PLANETS = ((232, 0, 7.5, (.85, .5, .28), (.95, .75, .5)), (68, -3, 4.2, (.25, .5, .75), (.6, .8, .95)))
LIGHT = np.array([-.5, .65, .57], np.float32)
SUN = np.array([-.62, .5, .6], np.float32)       # one sun for the whole room, front left


def rock_mesh(seed):
    """An icosahedron split once and dented: 80 faces as (80, 3, 3)."""
    g = (1 + 5 ** .5) / 2
    v = np.array([[-1, g, 0], [1, g, 0], [-1, -g, 0], [1, -g, 0], [0, -1, g], [0, 1, g], [0, -1, -g], [0, 1, -g],
                  [g, 0, -1], [g, 0, 1], [-g, 0, -1], [-g, 0, 1]], float)
    f = np.array([[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2],
                  [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5],
                  [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]])
    a, b, c = (v[f[:, i]] for i in range(3))
    ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
    t = np.concatenate([np.stack(s, 1) for s in ((a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca))])
    t /= np.linalg.norm(t, axis=2, keepdims=True)
    waves = np.random.RandomState(seed).normal(size=(5, 3)) * 2.2
    dents = sum(np.sin(t @ w + i) for i, w in enumerate(waves)) * .085
    return (t * (1 + dents)[..., None]).astype(np.float32)


ROCKS = np.stack([rock_mesh(s) for s in range(6)])
_n = np.cross(ROCKS[:, :, 1] - ROCKS[:, :, 0], ROCKS[:, :, 2] - ROCKS[:, :, 0])
_n /= np.linalg.norm(_n, axis=2, keepdims=True)
# Look of the monsters: arms, links per arm, first thickness, reach, spikes, eyes, hide, glow.
MONSTERS = ((8, 7, .3, 2.5, 0, 1, (.62, .25, .72), (1, .75, .15)), (2, 13, .52, 3.6, 7, 2, (.22, .6, .34), (1, .25, .1)),
            (6, 6, .36, 2.1, 11, 3, (.75, .2, .15), (.3, 1, .9)))
NORMALS = (_n * np.where((_n * ROCKS.mean(2)).sum(2, keepdims=True) < 0, -1, 1)).astype(np.float32)
# Every fourth of the 80 faces group is one of the 20 original faces: enough for small parts.
def _coarse(mesh):
    corners = np.stack([mesh[0:20, 0], mesh[20:40, 0], mesh[40:60, 0]], 1)
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    return corners, normal * np.where((normal * corners.mean(1)).sum(1, keepdims=True) < 0, -1, 1)


SMALL, SMALL_NORMALS = (np.stack(v).astype(np.float32) for v in zip(*(_coarse(m) for m in ROCKS)))


def _arms(kind):
    """Which arm and link each part of a monster's arms is, and how far out."""
    arms, links = MONSTERS[kind][:2]
    i, j = (v.ravel().astype(np.float32) for v in np.meshgrid(np.arange(arms), np.arange(1, links + 1), indexing='ij'))
    return i, j, j / links


ARMS = [_arms(k) for k in range(len(MONSTERS))]
STONE = np.array([[.74, .62, .52], [.58, .6, .7], [.78, .56, .42]], np.float32)


def _pad_lines():
    """Outline of the controller: top edge with bumpers, USB port, two grips, Xbox logo."""
    def line(*points):
        points = np.array(points, np.float32)
        return np.concatenate([a + (b - a) * np.linspace(0, 1, max(2, int(np.hypot(*(b - a)) / .16)))[:, None]
                               for a, b in zip(points, points[1:])])
    a = np.linspace(0, 2 * math.pi, 18)
    return np.concatenate([
        line((-2.1, 1.2), (2.1, 1.2), (3.6, .9), (4.4, -.2), (4.7, -2.3), (4.0, -3.0), (3.0, -2.3), (2.2, -1.6),
             (-2.2, -1.6), (-3.0, -2.3), (-4.0, -3.0), (-4.7, -2.3), (-4.4, -.2), (-3.6, .9), (-2.1, 1.2)),
        line((-2.2, 1.6), (-3.9, 1.25)), line((2.2, 1.6), (3.9, 1.25)),
        line((-.4, 1.0), (.4, 1.0), (.4, .7), (-.4, .7), (-.4, 1.0)),
        np.stack([np.cos(a) * .5, np.sin(a) * .5 - .3], 1)]).astype(np.float32)


PAD_LINES = _pad_lines()
CROSS = np.array([[math.cos(a) * d, math.sin(a) * d] for a in np.arange(4) * math.pi / 2 for d in np.linspace(1.9, 2.8, 5)], np.float32)
BEAM = np.linspace(0, 1, 60, dtype=np.float32)


def rotation(x, y, z):
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return (np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
            @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])).astype(np.float32)


def background(region, width, height):
    """Nebula and two planets for the given directions, periodic around the room."""
    a = (region['x'] + (np.arange(width) + .5) / width * region['w']) * 2 * math.pi
    e = (.5 - region['y'] - (np.arange(height) + .5) / height * region['h']) * 180
    a, e = np.meshgrid(a, e)
    rng = np.random.RandomState(7)
    def clouds(low, high, count):
        total = np.zeros_like(a)
        for _ in range(count):
            k, ky = rng.randint(low, high), rng.uniform(-.35, .35)
            total += np.sin(k * a + ky * e + rng.uniform(0, 6.28) + 1.5 * np.sin(rng.randint(1, 5) * a + ky * e)) / k ** .5
        return total
    dust = np.clip(clouds(2, 9, 7) * .32 + clouds(9, 40, 9) * .18, -1, 1.6) * .5 + .3
    tint = .5 + .5 * np.sin(2 * a + .08 * e)
    dust = np.clip(dust, 0, 1)[..., None] ** 2
    out = np.array([.02, .024, .06]) + dust * (tint[..., None] * [.62, .16, .70] + (1 - tint[..., None]) * [.07, .36, .66])
    for az, el, radius, base, band in PLANETS:
        dx = ((np.degrees(a) - az + 180) % 360 - 180) / radius
        dy = (e - el) / radius
        d2 = dx * dx + dy * dy
        nz = np.sqrt(np.clip(1 - d2, 0, 1))
        light = np.clip(dx * LIGHT[0] + dy * LIGHT[1] + nz * LIGHT[2], 0, 1) * .95 + .03
        stripes = .5 + .5 * np.sin(9 * dy + .8 * np.sin(3 * dx + 5 * dy))
        disc = (np.array(base) * (1 - stripes[..., None]) + np.array(band) * stripes[..., None]) * light[..., None]
        cover = np.clip((1 - np.sqrt(d2)) * radius * 12, 0, 1)[..., None]
        halo = np.clip(1.25 - np.sqrt(d2), 0, .25)[..., None] * .5 * np.array(base)
        out = out * (1 - cover) + disc * cover + halo * (1 - cover)
    # A little fixed noise hides colour steps in the dark sky.
    out += np.random.RandomState(3).uniform(-.5, .5, out.shape) / 255
    rgba = np.full((height, width, 4), 255, np.uint8)
    rgba[..., :3] = np.clip(out * 255 + .5, 0, 255)
    return rgba


class Batch:
    """Collect triangles as x, y, depth, uv, colour; lights are expanded together at the end."""
    def __init__(self, scene):
        self.scene, self.parts, self.lights = scene, [], []

    def add(self, az, el, depth, uv, colour):
        s = self.scene
        out = np.empty((len(az), 8), np.float32)
        out[:, 0] = (az - s.left) * (2 / s.span) - 1
        out[:, 1] = (s.top - el) * (2 / s.height) - 1        # texture row 0 is the top edge
        out[:, 2] = depth
        out[:, 3:5] = uv
        out[:, 5:] = colour
        self.parts.append(out)

    def glow(self, az, el, radius, colour):
        """Soft lights: numbers or arrays of the same length."""
        count = max(np.size(az), np.size(el))
        out = np.empty((count, 6), np.float32)
        out[:, 0], out[:, 1], out[:, 2], out[:, 3:] = az, el, radius, colour
        self.lights.append(out)

    def panel(self, az, el, colour, depth=-1):
        """A flat four-cornered part of the ship itself; corner colours may differ."""
        order = [0, 1, 2, 0, 2, 3]
        self.add(np.asarray(az, np.float32)[order], np.asarray(el, np.float32)[order], depth, 9,
                 np.broadcast_to(np.asarray(colour, np.float32), (4, 3))[order])

    def data(self):
        if self.lights:
            v = np.concatenate(self.lights)
            self.lights = []
            self.add((v[:, :1] + v[:, 2:3] * QUAD[:, 0]).ravel(), (v[:, 1:2] + v[:, 2:3] * QUAD[:, 1]).ravel(), 0,
                     np.tile(QUAD, (len(v), 1)), np.repeat(v[:, 3:], 6, 0))
        return np.concatenate(self.parts) if self.parts else np.empty((0, 8), np.float32)


class GameScene:
    """What every game on a projector needs: a picture to draw into and its way through the room geometry."""
    state = received = None

    def _init_target(self, w, h):
        gl = self.gl
        self.target = self._texture(None, w, h)
        self.depth = gl.glGenRenderbuffers(1)
        gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, self.depth)
        gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, gl.GL_DEPTH_COMPONENT16, w, h)
        self.fbo = gl.glGenFramebuffers(1)
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glFramebufferTexture2D(gl.GL_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, self.target, 0)
        gl.glFramebufferRenderbuffer(gl.GL_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER, self.depth)
        status = gl.glCheckFramebufferStatus(gl.GL_FRAMEBUFFER)
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, 0)
        if status != gl.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError(f'game framebuffer incomplete: 0x{status:x}')

    def _texture(self, data, w, h):
        gl = self.gl
        texture = gl.glGenTextures(1)
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
        gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA, w, h, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, data)
        for key, value in ((gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR), (gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR),
                           (gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE), (gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)):
            gl.glTexParameteri(gl.GL_TEXTURE_2D, key, value)
        return texture

    def update(self, state):
        self.state, self.received = state, time.monotonic()

    @property
    def stale(self):
        return self.received is not None and time.monotonic() - self.received > STALE_S

    def _present(self):
        stage = self.stage
        texture, stage.tex, nv12, stage._nv12 = stage.tex, self.target, stage._nv12, False
        try:
            stage.render_screen()
        finally:
            stage.tex, stage._nv12 = texture, nv12


class SpaceScene(GameScene):
    def __init__(self, stage, region, width=WIDTH, height=HEIGHT):
        self.stage, self.gl = stage, stage.gl
        self.size = width, height
        self.region = dict(region)
        self.left, self.span = region['x'] * 360, region['w'] * 360
        self.top, self.height = (.5 - region['y']) * 180, region['h'] * 180
        self.state = self.received = None
        rng = np.random.RandomState(11)
        stars = np.stack([rng.uniform(0, 360, 2600), rng.uniform(-24, 14, 2600), rng.pareto(2.2, 2600).clip(0, 5),
                          rng.uniform(0, 6.28, 2600), rng.uniform(.75, 1, 2600)], 1).astype(np.float32)
        for az, el, radius, _, _ in PLANETS:
            stars = stars[np.hypot(stars[:, 0] - az, stars[:, 1] - el) > radius]
        self.stars = stars
        self.dust = rng.uniform(0, 160, (900, 3)).astype(np.float32)
        self.lettering = {}
        self.creatures = self.creature = None
        self.gauge_key, self.gauge = None, []
        self._init_gl()

    def _init_gl(self):
        gl, (w, h) = self.gl, self.size
        self.program = self.stage._link(VERTEX, FRAGMENT)
        self.buffer = gl.glGenBuffers(1)
        self.sky = self._texture(background(self.region, 640, 400)[::-1].tobytes(), 640, 400)
        self._init_target(w, h)

    def near(self, az, margin):
        """Direction as seen by this projector (its range may pass 360), or None when out of sight."""
        middle = self.left + self.span / 2
        az = middle + (az - middle + 180) % 360 - 180
        return az if abs(az - middle) < self.span / 2 + margin else None

    def _still(self, light, key, draw):
        """Lettering and dials change rarely: keep their triangles until they do."""
        if key not in self.lettering:
            if len(self.lettering) > 120:
                self.lettering.clear()
            part = Batch(self)
            draw(part)
            self.lettering[key] = part.data()
        if len(self.lettering[key]):
            light.parts.append(self.lettering[key])

    def look(self, points):
        """Directions of points in space (x right, y up, z forward), unwrapped around this projector."""
        x, y, z = np.asarray(points, np.float32).T
        flat = np.hypot(x, z)
        middle = self.left + self.span / 2
        az = 180 + np.degrees(np.arctan2(x, z))
        return middle + (az - middle + 180) % 360 - 180, np.degrees(np.arctan2(y, flat)), np.hypot(flat, y)

    def _visible(self, centre, radius):
        az, _, far = (float(v[0]) for v in self.look([centre]))
        wide = 180 if far < radius * 1.3 else math.degrees(math.asin(radius * 1.25 / far))
        return abs(az - self.left - self.span / 2) < self.span / 2 + wide, far

    def build(self, clock_ns):
        """All triangles for this moment: (solid faces, lights behind them, lights in front)."""
        solid, back, front, s = Batch(self), Batch(self), Batch(self), self.state
        self.creature = None
        if s is None:
            return solid.data(), back.data(), front.data()
        ahead = max(0.0, min(.25, (clock_ns - s['t']) / 1e9))
        now = s['s'] + ahead
        speed = np.array(s['speed'])
        self._stars(back, now)
        self._dust(back, np.array(s['place']) + speed * ahead, speed)
        bodies = []
        if s['rocks']:
            table = np.array(s['rocks'], np.float32)
            centres = table[:, 1:4] + (table[:, 4:7] - speed.astype(np.float32)) * ahead
            az, _, away = self.look(centres)
            limits = np.array([0, 2.3, 4.0, 6.5, 2.6], np.float32)[table[:, 7].astype(int)]
            wide = np.where(away < limits * 1.3, 180, np.degrees(np.arcsin(np.minimum(1, limits * 1.25 / away))))
            shown = np.flatnonzero((np.abs(az - self.left - self.span / 2) < self.span / 2 + wide) & (away >= limits * 1.15))
        else:
            shown = ()
        for index in shown:
            ident, *_, size, danger = s['rocks'][index]
            radius = {3: 6.5, 2: 4.0, 1: 2.3, 4: 2.6}[size]
            centre, far = centres[index], float(away[index])
            if size == 4:
                self._orb(front, centre, far, now, ident)
                continue
            spin = .3 + ident % 7 * .1
            haze = min(1, (300 - far) / 60) if far > 240 else 1       # fade in instead of popping up
            bodies.append((ident % len(ROCKS), rotation(ident + now * spin, ident * 2.1 + now * spin * .7, ident),
                           centre, radius, haze * STONE[ident % 3]))
            if danger:
                az, el, _ = (v[0] for v in self.look([centre]))
                ring = max(1.6, math.degrees(math.asin(min(.9, radius / far))) * 1.35)
                self._ring(front, az, el, ring, 4, .32, np.array([1, .16, .1]) * (.55 + .45 * math.sin(now * 11)), now * .8)
        if s.get('boss'):
            self._monster(solid, front, s['boss'], now)
        if bodies:
            self._rocks(solid, bodies)
        for boom in s['booms']:
            self._boom(front, boom, now, ahead, speed)
        for beam in s['beams']:
            self._beam(front, beam, now)
        if s['phase'] == 'fly':
            self._pilot(front, s, speed, ahead, now)
        for az, el, vx, vy, colour, locked in s['aims']:
            self._crosshair(front, az + vx * ahead, el + vy * ahead, COLOURS[colour], locked, now)
        self._cabin(solid, front, s, now)
        if s.get('pair'):
            self._controller(front, now, s['pair'])
        for text in s['texts']:
            string, x, y, height, colour = text
            self._still(front, tuple(text), lambda part: self._text(part, string, x, y, height, COLOURS[colour] * .85))
        return solid.data(), back.data(), front.data()

    def _orb(self, light, centre, far, now, ident):
        az, el, _ = (v[0] for v in self.look([centre]))
        wide = min(14, math.degrees(2.6 / max(far, 5)))
        beat = 1 + .15 * math.sin(now * 17 + ident)
        light.glow(np.full(3, az), el, np.array([3.2, 1.6, .7]) * wide * beat, np.array([[.5, .05, .6], [1, .2, .9], [1, 1, 1]]))
        if far < 90:
            self._ring(light, az, el, max(1.6, wide * 2), 4, .3, np.array([1, .16, .1]), now)

    def _monster(self, solid, light, boss, now):
        """A creature as large as the wall allows, built from the same dented bodies as the rocks."""
        az, el, far, kind, is_open, life, hit_at, born = boss
        if self.near(az, 62) is None:
            return
        arms, links, thick, reach, spikes, eyes, hide, glow = MONSTERS[kind]
        a, e, size = math.radians(az - 180), math.radians(el), 14.0
        out = np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)])
        side = np.array([math.cos(a), 0, -math.sin(a)])
        up = np.cross(out, side)
        frame = np.stack([side, up, -out], 1).astype(np.float32)  # local x right, y up, z towards the crew
        place = lambda x, y, z: out * far + frame @ (np.array([x, y, z]) * size)
        flash = max(0.0, 1 - (now - hit_at) / .15) if now >= hit_at else 0.0
        hide, glow = np.array(hide) * (1 + flash * 1.4), np.array(glow)
        breathe = 1 + .04 * math.sin(now * 2.4)
        i, j, k = ARMS[kind]
        way = (i + .5) / arms * 2 * math.pi + np.sin(now * 2.1 + i * 1.7 - j * .55) * .42 * k
        along = .75 + (reach - .75) * k
        limbs = np.stack([np.cos(way) * along, np.sin(way) * along * .5, -.35 + .5 * np.sin(now * 1.3 + i + j * .4) * k], 1)
        meshes = [False] * len(i) + [True]                       # which parts get the fine mesh
        places = [*limbs, (0, 0, 0)]
        sizes = [*(thick * (1.05 - .75 * k)), breathe * .95]
        tints = [*(hide * (1 - .45 * k)[:, None]), hide]

        def add(at, radius, colour, fine=False):
            places.append(at), sizes.append(radius), tints.append(colour), meshes.append(fine)
        for i in range(spikes):
            way = i / spikes * 2 * math.pi + .3
            for j, r in enumerate((.2, .13, .07)):
                add((math.cos(way) * (1.0 + .2 * j), math.sin(way) * (.95 + .2 * j), .1), r, (.85, .82, .7))
        look = .1 * math.sin(now * 1.1), .06 * math.sin(now * 1.7)
        for i in range(eyes):
            x = (i - (eyes - 1) / 2) * .62
            big = .4 if eyes == 1 else .27
            y = .12 + (.16 if eyes == 3 and i == 1 else 0)
            add((x, y, .78), big, (1.1, 1.05, .95) if is_open else hide * .7, True)
            add((x + look[0], y + look[1], .8 + big * .8), big * .52 * is_open, glow * 1.1, True)       # closed: no iris
            add((x + look[0] * 1.3, y + look[1] * 1.3, .8 + big * 1.22), big * .24 * is_open, (.02, .02, .02))
            if is_open:
                p, q, away = (v[0] for v in self.look([place(x, y, 1.2)]))
                light.glow(p, q, math.degrees(big * size * 2 / away), glow * (.3 + .1 * math.sin(now * 9)))
        for i in range(7):                                       # teeth
            x = (i - 3) * .15
            add((x, -.5 - .05 * (3 - abs(i - 3)) - .06 * abs(math.sin(now * 3)), .82 - .04 * abs(i - 3)), .085, (.95, .92, .8))
        self.creature = (kind, meshes, np.column_stack([np.array(places, np.float32) * size, np.array(sizes, np.float32) * size]).astype(np.float32),
                         np.array(tints, np.float32), frame, (out * far).astype(np.float32))
        if now - born > 3:
            middle = self.near(az, 13)
            if middle is not None:
                cells = np.arange(24)
                bright = np.where(cells < math.ceil(life * 24), .95, .14)
                solid.add((middle - 12 + cells[:, None] + np.array([.08, .9, .9, .08, .9, .08])).ravel(),
                          np.tile([7.3, 7.3, 6.5, 7.3, 6.5, 6.5], 24), -1, 9,
                          np.repeat(bright[:, None] * np.array([1, .22, .15]), 6, 0))

    def _rocks(self, solid, bodies):
        """All visible bodies at once, every corner in its true direction from the crew."""
        kind, turn, centre, radius, colour = (np.array(v, np.float32 if i else int) for i, v in enumerate(zip(*bodies)))
        turned = np.swapaxes(turn, 1, 2)
        normals = NORMALS[kind] @ turned
        seen = (normals * centre[:, None]).sum(2) < radius[:, None] * -.8       # faces turned towards the crew
        which, face = np.nonzero(seen)
        points = np.einsum('nij,njk->nik', ROCKS[kind[which], face], turned[which]) * radius[which, None, None] + centre[which, None]
        self._faces(solid, points, normals[which, face], colour[which])

    def _faces(self, solid, points, normals, colours):
        light = .15 + .97 * np.clip(normals @ SUN, 0, 1)
        az, el, far = self.look(points.reshape(-1, 3))
        solid.add(az, el, np.clip(far / 200 - 1, -1, 1), 9, np.repeat(light[:, None] * colours, 3, 0))

    def _stars(self, light, now):
        x, y, size, phase, warm = self.stars.T
        middle = self.left + self.span / 2
        az = middle + (x - middle + 180) % 360 - 180
        seen = np.abs(az - middle) < self.span / 2 + 1
        shine = (.35 + .13 * size[seen]) * (.82 + .18 * np.sin(now * 2.2 + phase[seen]))
        colour = np.stack([shine * warm[seen], shine * .93, shine * (1.75 - warm[seen])], 1)
        light.glow(az[seen], y[seen], .1 + .055 * size[seen], colour)

    def _dust(self, light, place, speed):
        """Fine dust rushing past: it is what makes the crew feel the ship move."""
        size = 160.0
        p = (self.dust - place) % size - size / 2
        az, el, far = self.look(p)
        middle = self.left + self.span / 2
        seen = (np.abs(az - middle) < self.span / 2 + 3) & (far > 6) & (far < size / 2) & (el > -26) & (el < 14)
        p, az, el, far = p[seen], az[seen], el[seen], far[seen]
        tail_az, tail_el, _ = self.look(p + speed * .035)
        step = (tail_az - az + 180) % 360 - 180
        seen = np.abs(step) < 25
        az, el, far, dx, dy = az[seen], el[seen], far[seen], step[seen], (tail_el - el)[seen]
        fade = np.clip((size / 2 - far) / 25, 0, 1) * np.clip((far - 6) / 8, 0, 1)
        length, thick = np.hypot(dx, dy) + 1e-4, np.clip(2.6 / far, .05, .22)
        ux, uy = dx / length, dy / length
        corner = np.broadcast_to(QUAD, (len(az), 6, 2))
        along = (corner[..., 0] + 1) / 2 * length[:, None] + corner[..., 0] * thick[:, None]
        across = corner[..., 1] * thick[:, None]
        light.add((az[:, None] + along * ux[:, None] - across * uy[:, None]).ravel(),
                  (el[:, None] + along * uy[:, None] + across * ux[:, None]).ravel(), 0, corner.reshape(-1, 2),
                  np.repeat(np.array([.55, .7, 1], np.float32) * (fade * .8)[:, None], 6, 0))

    def _ring(self, light, az, el, radius, parts, dot, colour, angle=0.0):
        az = self.near(az, radius + 1)
        if az is None:
            return
        count = max(16, min(90, int(radius * 14)))
        a = np.arange(count) / count * 2 * math.pi
        if parts:
            a = a[np.cos(a * parts) > -.1]
        a = a + angle
        light.glow(az + radius * np.cos(a), el + radius * np.sin(a), dot, colour)

    def _pilot(self, light, s, speed, ahead, now):
        """The pilot's display: rings to fly through, the way there, where to dodge, and the radar."""
        green, red = COLOURS[2], np.array([1, .18, .1])
        gates = [(np.array([x, y, z]) - speed * ahead, r, state) for _, x, y, z, r, state in s['gates']]
        coming = sorted((g for g in gates if g[2] == 0 and g[0][2] > 0), key=lambda g: g[0][2])
        for place, radius, state in gates:
            first = bool(coming) and place is coming[0][0]
            colour = green if first or state == 1 else red * .6 if state == 2 else np.array([.25, .45, .8])
            self._gate(light, place, radius, colour, now)
        x, y, z = speed
        course = 180 + math.degrees(math.atan2(x, z)), max(-14, min(6, math.degrees(math.atan2(y, math.hypot(x, z)))))
        colour = COLOURS[s.get('pilot', 0)]
        if coming:
            place, radius, _ = coming[0]
            gx, gy, gz = place
            goal = 180 + math.degrees(math.atan2(gx, gz)), max(-14, min(6, math.degrees(math.atan2(gy, math.hypot(gx, gz)))))
            wide = math.degrees(math.atan2(radius, gz))
            off = math.hypot(goal[0] - course[0], goal[1] - course[1])
            if off < wide * .85:
                colour = green                                   # on course: this goes through
            elif off > wide + 2:
                for k in np.arange((now * 1.2) % 1, 9) / 9:      # dots running towards the ring
                    at = self.near(course[0] + (goal[0] - course[0]) * k, 1)
                    if at is not None and wide < off * (1 - k) and off * k > 4.6:
                        light.glow(at, course[1] + (goal[1] - course[1]) * k, .38, green * .8)
            at = self.near(goal[0], wide + 3)
            if at is not None and wide < 16:
                box = max(2.2, wide * 1.25)
                arm = np.linspace(0, box * .35, 5)
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        light.glow(at + sx * (box - arm), goal[1] + sy * box, .24, green * .8)
                        light.glow(at + sx * box, goal[1] + sy * (box - arm), .24, green * .8)
                self._text(light, str(int(gz // 10 * 10)), goal[0], goal[1] - box - 1, .9, green * .8)
        self._course(light, speed, colour)
        if s.get('dodge') and now * 3 % 1 < .7:
            dx, dy = s['dodge']
            at = self.near(course[0], 14)
            if at is not None:
                arm = np.linspace(0, 1.3, 8)
                for k in range(3):
                    tip = (6 + 1.9 * k) if dx else (3.6 + 1.5 * k)
                    for side in (-1, 1):
                        light.glow(at + dx * (tip - arm) + dy * side * arm, course[1] + dy * (tip - arm) + dx * side * arm, .42, red)
        self._radar(light, s, gates, speed, ahead, red, green)
        self._still(light, ('rings', s['done'], s['sector'], s['streak'], bool(s.get('boss'))), lambda part: self._progress(part, s, green))

    def _gate(self, light, place, radius, colour, now):
        seen, far = self._visible(place, radius + 2)
        if not seen or far > 480:
            return
        a = np.arange(0, 96, 2 if far > 110 else 1) / 96 * 2 * math.pi
        turning = a + now * .5
        shine = min(1, (480 - far) / 160)
        for size, width, points, bright in ((radius, .55, a, .8), (radius * 1.12, .9, turning[::4 if far > 110 else 8], 1)):
            az, el, away = self.look(place + np.stack([np.cos(points) * size, np.sin(points) * size, points * 0], 1))
            light.glow(az, el, np.clip(np.degrees(width / np.maximum(away, 2)), .14, 5), colour * bright * shine)

    def _radar(self, light, s, gates, speed, ahead, red, green):
        """Everything around the ship from above, straight ahead is up."""
        middle, height, size, reach = 153, -9.6, 4.6, 150
        az = self.near(middle, size + 1)
        if az is None:
            return

        def dial(light):
            a = np.arange(60) / 60 * 2 * math.pi
            light.glow(az + size * np.cos(a), height + size * np.sin(a), .17, np.array([.2, .5, .8]))
            light.glow(az + size / 2 * np.cos(a[::3]), height + size / 2 * np.sin(a[::3]), .13, np.array([.12, .3, .5]))
            for side in (-1, 0, 1):
                light.glow(az + side * .28, height - .3 * abs(side), .24, (1, 1, 1))
        self._still(light, 'dial', dial)
        way = np.linspace(.8, size - .4, 8) / math.hypot(speed[0], speed[2])
        light.glow(az + speed[0] * way, height + speed[2] * way, .13, np.array([.4, .6, .8]))
        if s['rocks']:
            rocks = np.array(s['rocks'], np.float32)
            x, z = rocks[:, 1] + (rocks[:, 4] - speed[0]) * ahead, rocks[:, 3] + (rocks[:, 6] - speed[2]) * ahead
            close, danger = np.hypot(x, z) < reach, rocks[:, 8]
            light.glow(az + x[close] / reach * size, height + z[close] / reach * size, (.2 + .09 * rocks[:, 7] + .15 * danger)[close],
                       np.where(danger[close, None] > 0, red, np.array([.75, .65, .55])))
        if s.get('boss'):
            way, _, far = s['boss'][:3]
            way = math.radians(way - 180)
            light.glow(az + math.sin(way) * far / reach * size, height + math.cos(way) * far / reach * size,
                       1.1 + .2 * math.sin(self.state['s'] * 6), np.array([1, .2, .9]))
        for place, _, state in gates:
            far = math.hypot(place[0], place[2])
            if state == 0:
                part = size / max(far, reach)                    # beyond the radar: shown on its edge
                light.glow(az + place[0] * part, height + place[2] * part, .45, green)

    def _progress(self, light, s, green):
        """Rings still needed for the next sector."""
        az = self.near(207, 6)
        if az is None:
            return
        a = np.arange(14) / 14 * 2 * math.pi
        for i in range(s['need']):
            x, lit = az + (i - (s['need'] - 1) / 2) * 1.9, i < s['done']
            light.glow(x + .65 * np.cos(a), -9.6 + .65 * np.sin(a), .22, green if lit else np.array([.2, .35, .5]))
            if lit:
                light.glow(x, -9.6, .7, green * .8)
        de = s.get('german')
        if s.get('boss'):
            self._text(light, 'RINGE LADEN DIE KANONE' if de else 'RINGS CHARGE THE CANNON', 207, -12.9, .7, green * .8)
        self._text(light, f"{'SEKTOR' if de else 'SECTOR'} {s['sector']}", 207, -7.6, 1, COLOURS[5] * .8)
        if s['streak'] > 1:
            self._text(light, f"{s['streak']} {'IN FOLGE' if de else 'IN A ROW'}", 207, -11.8, .9, COLOURS[6] * .8)

    def _course(self, light, speed, colour):
        """Where the ship is really heading: this is what the pilot's stick moves."""
        x, y, z = speed
        az = self.near(180 + math.degrees(math.atan2(x, z)), 6)
        if az is None:
            return
        el = max(-14, min(6, math.degrees(math.atan2(y, math.hypot(x, z)))))
        wing = np.linspace(1.5, 4.2, 12)
        for side in (-1, 1):
            light.glow(az + side * wing, el, .3, colour)
            light.glow(az + side * 4.2, el - np.linspace(0, .9, 4), .3, colour)
        light.glow(az, el + np.linspace(1.5, 2.6, 5), .3, colour)
        self._ring(light, az, el, 1.5, 0, .3, colour)

    def _crosshair(self, light, az, el, colour, locked, now):
        near = self.near(az, 4)
        if near is None:
            return
        self._ring(light, az, el, 1.25 if locked else 1.7, 0, .22, colour * .9)
        light.glow(near, el, .28, (1, 1, 1))
        light.glow(near + CROSS[:, 0], el + CROSS[:, 1], .2, colour)
        if locked:
            self._ring(light, az, el, 2.2, 4, .24, np.array([1, 1, 1]) * .8, now * 2)

    def _beam(self, light, beam, now):
        _, at, az, el, colour, hit = beam
        age = (now - at) / .2
        near = self.near(az, 14)
        if near is None or not 0 <= age < 1:
            return
        t = BEAM
        for side in (-1, 1):
            x, y = near + side * 11 * (1 - t), -19 + (el + 19) * t
            light.glow(x, y, .75 - .55 * t, COLOURS[colour] * (1 - age) * .6)
            light.glow(x, y, .3 - .2 * t, np.array([1, 1, 1]) * (1 - age) * .7)
        light.glow(near, el, 1.6 if hit else .8, COLOURS[colour] * (1 - age))

    def _cabin(self, solid, light, s, now):
        """Hull and score below the front and back window, and a red flash when hit. Corners stay dark on purpose:
        that is where neighbouring projectors spill the most light."""
        hurt = now - s['hit']
        if 0 <= hurt < .6:
            step = np.arange(self.left - 4, self.left + self.span + 4, 3.0)
            for edge in (self.top + 1, self.top - self.height - 1):
                light.glow(step, edge, 9.0, np.array([1, .12, .05]) * (1 - hurt / .6) * .5)
        if s['phase'] != 'fly':
            return
        if self.gauge_key != s['hull']:
            self.gauge_key, self.gauge = s['hull'], self._hull_gauge(s['hull'])
        solid.parts += self.gauge
        for middle in (180, 0):
            self._still(light, ('score', s['score'], middle),
                        lambda part: self._text(part, f"{s['score']}", middle, -12.1, 1.3, COLOURS[5] * .85))

    def _hull_gauge(self, hull):
        solid = Batch(self)
        colour = np.array([1, .2, .12]) if hull <= 30 else np.array([1, .75, .2]) if hull <= 60 else np.array([.25, .9, .6])
        for middle in (180, 0):
            az = self.near(middle, 14)
            for i in range(20) if az is not None else ():
                left = az - 10 + i
                solid.panel([left + .1, left + .88, left + .88, left + .1], [-13.6, -13.6, -14.5, -14.5],
                            colour * (.95 if i < round(hull / 5) else .13))
        return solid.parts

    def _boom(self, light, boom, now, ahead, speed):
        ident, at, x, y, z, vx, vy, vz, size, colour = boom
        age = now - at
        if not 0 <= age < 1.5:
            return
        centre = np.array([x, y, z]) + (np.array([vx, vy, vz]) - speed) * ahead
        seen, far = self._visible(centre, size * 5)
        if not seen or far < 3:
            return
        rng = np.random.RandomState(ident)
        count = int(40 + size * 7)
        way = rng.normal(size=(count, 3))
        way /= np.linalg.norm(way, axis=1, keepdims=True)
        spread = size * 5 * (1 - math.exp(-2.6 * age)) * rng.uniform(.25, 1, (count, 1))
        fade = (1 - age / 1.5) ** 2
        scale = math.degrees(1 / max(far, 6))
        az, el, _ = self.look(centre + way * spread)
        light.glow(az, el, np.clip(rng.uniform(.12, .32, count) * size * scale * (.4 + fade), .12, 3),
                   COLOURS[colour] * fade * rng.uniform(.6, 1.3, (count, 1)))
        az, el, _ = self.look([centre])
        if age < .4:
            light.glow(az, el, min(16, size * scale * (1.3 + 4 * age)), np.array([1, .9, .7]) * (1 - age / .4))
        self._ring(light, float(az[0]), float(el[0]), min(25, size * scale * 4 * (1 - math.exp(-3 * age))), 0, .35, COLOURS[colour] * fade * .4)

    def _controller(self, light, now, walls):
        """The controller from above as you hold it, with the pair button blinking."""
        for wall in walls:
            az = self.near(wall, 8)
            if az is None:
                continue
            light.glow(az + PAD_LINES[:, 0], PAD_LINES[:, 1], .2, np.array([.35, .5, .75]))
            blink = .55 + .45 * math.sin(now * 7)
            light.glow(np.full(2, az - 1.5), .85, np.array([.45, 1.3]), np.array([1, .8, .15]) * blink)
            self._text(light, 'KOPPELN' if self.state.get('german') else 'PAIR', wall - 1.5, 2.45, .8, COLOURS[6] * .9)

    def _text(self, light, string, x, y, height, colour):
        dot = height / 7
        wide = (len(string) * 6 - 1) * dot
        az = self.near(x, wide / 2 + 1)
        if az is None:
            return
        spots = [(i * 6 + col, row) for i, char in enumerate(string) for col, bits in enumerate(FONT.get(char, FONT[' ']))
                 for row in range(7) if bits >> row & 1]
        if not spots:
            return
        p = np.array(spots, np.float32) * dot
        centre = np.stack([az - wide / 2 + p[:, 0] + dot / 2, y + height / 2 - p[:, 1] - dot / 2], 1)
        q = (centre[:, None] + QUAD * dot * .46).reshape(-1, 2)
        light.add(q[:, 0], q[:, 1], 0, 9, colour)
        light.glow(centre[:, 0], centre[:, 1], dot * 1.8, colour * .3)

    def draw(self, clock_ns):
        """Scene into the texture, then the texture through the room geometry onto the wall."""
        gl, (w, h) = self.gl, self.size
        solid, back, front = self.build(clock_ns)
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glViewport(0, 0, w, h)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
        self._draw_sky()
        gl.glUseProgram(self.program)
        data = np.concatenate([back, solid, front])
        if len(data):
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.buffer)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, data.nbytes, data, gl.GL_STREAM_DRAW)
            self._layout(self.buffer)
            gl.glEnable(gl.GL_BLEND)
            gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE)
            gl.glDrawArrays(gl.GL_TRIANGLES, 0, len(back))
            gl.glDisable(gl.GL_BLEND)
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthFunc(gl.GL_LEQUAL)
            gl.glDrawArrays(gl.GL_TRIANGLES, len(back), len(solid))
            if self.creature:
                self._draw_creature()
                self._layout(self.buffer)
                gl.glUseProgram(self.program)
            gl.glDisable(gl.GL_DEPTH_TEST)
            gl.glEnable(gl.GL_BLEND)
            gl.glDrawArrays(gl.GL_TRIANGLES, len(back) + len(solid), len(front))
            gl.glDisable(gl.GL_BLEND)
        self._present()

    def _layout(self, buffer):
        gl = self.gl
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        for index, size, offset in ((0, 3, 0), (1, 2, 12), (2, 3, 20)):
            gl.glEnableVertexAttribArray(index)
            gl.glVertexAttribPointer(index, size, gl.GL_FLOAT, gl.GL_FALSE, 32, ctypes.c_void_p(offset))

    def _draw_creature(self):
        gl = self.gl
        kind, meshes, parts, tints, frame, origin = self.creature
        if self.creatures is None:
            self.creatures = {}
            self.creature_program = self.stage._link(CREATURE, FRAGMENT)
            self.places = {n: gl.glGetUniformLocation(self.creature_program, n)
                           for n in ('u_part', 'u_tint', 'u_frame', 'u_origin', 'u_sun', 'u_view', 'u_ahead')}
        if kind not in self.creatures:
            rows = []
            for number, fine in enumerate(meshes):
                mesh, normal = (ROCKS, NORMALS) if fine else (SMALL, SMALL_NORMALS)
                corners, facing = mesh[number % 6].reshape(-1, 3), np.repeat(normal[number % 6], 3, 0)
                rows.append(np.column_stack([corners, np.full((len(corners), 2), number), facing]))
            data = np.concatenate(rows).astype(np.float32)
            buffer = gl.glGenBuffers(1)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, data.nbytes, data, gl.GL_STATIC_DRAW)
            self.creatures[kind] = buffer, len(data)
        buffer, count = self.creatures[kind]
        gl.glUseProgram(self.creature_program)
        self._layout(buffer)
        middle = math.radians(self.left + self.span / 2 - 180)
        at = self.places
        gl.glUniform4fv(at['u_part'], len(parts), parts)
        gl.glUniform3fv(at['u_tint'], len(tints), tints)
        gl.glUniformMatrix3fv(at['u_frame'], 1, gl.GL_FALSE, np.ascontiguousarray(frame.T, np.float32))
        gl.glUniform3f(at['u_origin'], *(float(v) for v in origin))
        gl.glUniform3f(at['u_sun'], *(float(v) for v in SUN))
        gl.glUniform4f(at['u_view'], self.span / 2, self.top, self.height, 0)
        gl.glUniform2f(at['u_ahead'], math.sin(middle), math.cos(middle))
        gl.glDrawArrays(gl.GL_TRIANGLES, 0, count)

    def _draw_sky(self):
        gl, stage = self.gl, self.stage
        gl.glUseProgram(stage.raw_prog)
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.sky)
        gl.glUniform1i(gl.glGetUniformLocation(stage.raw_prog, 'u_tex'), 0)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, stage.raw_vbo)
        gl.glDisableVertexAttribArray(2)
        gl.glEnableVertexAttribArray(0)
        gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 16, ctypes.c_void_p(0))
        gl.glEnableVertexAttribArray(1)
        gl.glVertexAttribPointer(1, 2, gl.GL_FLOAT, gl.GL_FALSE, 16, ctypes.c_void_p(8))
        gl.glDrawArrays(gl.GL_TRIANGLES, 0, 6)

    def close(self):
        gl = self.gl
        gl.glDeleteFramebuffers(1, [self.fbo])
        gl.glDeleteRenderbuffers(1, [self.depth])
        gl.glDeleteTextures(2, [self.sky, self.target])
        gl.glDeleteBuffers(1, [self.buffer])
        gl.glDeleteProgram(self.program)
        if self.creatures is not None:
            for buffer, _ in self.creatures.values():
                gl.glDeleteBuffers(1, [buffer])
            gl.glDeleteProgram(self.creature_program)
