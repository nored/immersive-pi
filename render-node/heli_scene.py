"""The Lüneburg Heath from a helicopter: real terrain and light calculated beforehand, put together 60 times a second.

Ground, trees and sky are baked pictures (tools/heli). A projector sees one part of the full circle; every point is
turned into a direction, so all twelve pictures meet. The ground is a fan of cells around the helicopter, fine at hand
and coarse far away; the trees are pictures from eight sides that turn towards the viewer.

A Pi has time for each pixel only about once. So the solid cores of all trees come first, nearest first, and hide what
is behind them; then the ground and the sky where nothing else is; last the soft leaves around the cores, farthest
first. The list of visible trees is put together beside the drawing and reaches a little past the picture."""
import ctypes
import json
import math
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heli_things import Things, dial                    # noqa: E402
from heli_trees import Lister                          # noqa: E402
from shared.heli_land import Land, folder              # noqa: E402
from space_scene import COLOURS, FONT, WIDTH, HEIGHT, GameScene      # noqa: E402

TILES = 4, 5                                           # baked ground pictures of 800 m
AROUND = math.radians(9)                               # how far the list of trees turns past the picture
CROWDED, SIZES = (330, 430), (1, .75, .6)              # so many trees at hand: back to the full and down to the smaller picture
SLOW, CALM_S = .0362, 12                               # seconds from picture to picture that are too many; when to try the larger size again
RINGS, SPOKES = 120, 60
HAZE = 7500.0

VIEW = '''#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
uniform vec4 u_view;                                   /* left, span, top, height of this projector in degrees */
uniform vec3 u_eye; uniform float u_heading; uniform mat3 u_tilt;
uniform sampler2D u_heights; uniform mediump sampler2D u_sky;
float height(vec2 p){ vec2 q=clamp(vec2(p.x+7000.0,10000.0-p.y)/10.0-0.5,vec2(0.0),vec2(1597.9)); ivec2 i=ivec2(q); vec2 f=q-vec2(i);
 return mix(mix(texelFetch(u_heights,i,0).r,texelFetch(u_heights,i+ivec2(1,0),0).r,f.x),mix(texelFetch(u_heights,i+ivec2(0,1),0).r,texelFetch(u_heights,i+ivec2(1,1),0).r,f.x),f.y); }
vec4 onto_wall(vec3 p){                                /* p: right, up, forward as the crew sees it */
 float middle=u_view.x+u_view.y*0.5, az=180.0+degrees(atan(p.x,p.z)); az=middle+mod(az-middle+180.0,360.0)-180.0;
 float el=degrees(atan(p.y,length(p.xz))), far=max(length(p),0.5);
 vec2 at=vec2((az-u_view.x)/u_view.y*2.0-1.0,(u_view.z-el)/u_view.w*2.0-1.0);                 /* the picture's first row is its top */
 return vec4(at*far,(1.0-2.0*1.5/(far+1.5))*far,far); }
vec4 air(vec2 way,float far){ float clear=exp(-far/%.1f); return vec4(textureLod(u_sky,vec2(0.5+atan(way.x,way.y)/6.2831853,0.80),5.0).rgb*(1.0-clear),clear); }
vec3 seen(vec3 world){ vec3 d=world-u_eye; float s=sin(u_heading), c=cos(u_heading); return u_tilt*vec3(d.x*c-d.y*s,d.z,d.x*s+d.y*c); }
'''.replace('%.1f', f'{HAZE:.1f}')
GROUND_VERTEX = VIEW + '''in vec3 a_pos; uniform vec3 u_fan; out vec2 v_at; out vec4 v_air;
void main(){ float turn=radians(u_fan.x+a_pos.x*u_fan.y-180.0)+u_heading, r=u_fan.z*pow(11000.0/u_fan.z,a_pos.y);
 vec2 way=vec2(sin(turn),cos(turn)); v_at=u_eye.xy+way*r; v_air=air(way,r); gl_Position=onto_wall(seen(vec3(v_at,height(v_at)))); }'''
HEAD = '''#version 300 es
precision highp float; precision highp int; precision mediump sampler2D; precision mediump sampler2DArray; out vec4 colour;
'''
GROUND = HEAD + '''in vec2 v_at; in vec4 v_air; uniform sampler2DArray u_ground; uniform sampler2D u_far;
void main(){ vec2 q=v_at/800.0, dx=dFdx(v_at), dy=dFdy(v_at); vec3 c;
 float inside=min(min(v_at.x,2985.0-v_at.x),min(v_at.y,3995.0-v_at.y));
 if(inside>0.0){ vec2 cell=floor(q), f=clamp(q-cell,0.0004,0.9996), seam=fwidth(cell); vec3 at=vec3(f.x,1.0-f.y,cell.y*4.0+cell.x);
  /* across a seam the chip would measure a giant step and take the blurriest picture */
  c=seam.x+seam.y>0.0?textureLod(u_ground,at,max(0.0,log2(min(length(dx),length(dy))*5.12)+0.5)).rgb:textureGrad(u_ground,at,vec2(dx.x,-dx.y)/800.0,vec2(dy.x,-dy.y)/800.0).rgb; }
 if(inside<40.0){ vec2 u=vec2(v_at.x+7000.0,10000.0-v_at.y)/16000.0; vec3 o=textureGrad(u_far,u,vec2(dx.x,-dx.y)/16000.0,vec2(dy.x,-dy.y)/16000.0).rgb; c=inside>0.0?mix(o,c,inside/40.0):o; }
 colour=vec4(c*v_air.a+v_air.rgb,1.0); }'''
TREE_VERTEX = VIEW + '''in vec3 a_pos; in vec4 a_uv; uniform int u_first; uniform sampler2D u_shapes; out vec3 v_uv; out vec4 v_air;
void main(){ vec2 d=a_pos.xy-u_eye.xy; float far=length(d); vec2 way=d/max(far,0.1), side=vec2(way.y,-way.x);
 float big=a_uv.x*1.08, turn=floor(a_uv.z*0.5), dense=a_uv.z-turn*2.0;
 float view=mod(floor(atan(way.x,way.y)/0.7853982+0.5)+turn+16.0,8.0);
 int corner=u_first==0?(gl_VertexID==9?1:gl_VertexID):u_first==1?gl_VertexID*2+2:u_first+gl_VertexID;       /* 0 core, 1 plain core, 9 frame */
 vec2 at=u_first<0?vec2(gl_VertexID&1,gl_VertexID>>1):texelFetch(u_shapes,ivec2(corner,int(a_uv.y)*8+int(view)),0).rg;
 vec3 p=vec3(a_pos.xy+side*(at.x-0.5)*big,a_pos.z+(at.y-0.5)*big+a_uv.x*0.5);
 v_uv=vec3((view+0.004+at.x*0.992)/8.0,0.996-at.y*0.992,a_uv.y); v_air=air(way,far); v_air.a*=mix(1.0,mix(0.42,1.0,smoothstep(0.15,0.8,at.y)),dense);
 gl_Position=onto_wall(seen(p)); }'''
CORE = HEAD + '''in vec3 v_uv; in vec4 v_air; uniform sampler2DArray u_trees;
void main(){ colour=vec4(texture(u_trees,v_uv).rgb*v_air.a+v_air.rgb,1.0); }'''
TREE = HEAD + '''in vec3 v_uv; in vec4 v_air; uniform sampler2DArray u_trees;
void main(){ vec4 c=texture(u_trees,v_uv); float leaf=clamp((c.a-0.43)*3.0+0.5,0.0,1.0); colour=vec4((c.rgb*v_air.a+v_air.rgb)*leaf,leaf); }'''
SKY_VERTEX = '''#version 300 es
precision highp float; in vec3 a_pos; uniform vec4 u_view; uniform float u_heading; uniform mat3 u_tilt; out vec2 v_at;
vec3 way(vec2 q){ float az=radians(u_view.x+q.x*u_view.y-180.0), el=radians(u_view.z-q.y*u_view.w); return vec3(sin(az)*cos(el),sin(el),cos(az)*cos(el))*u_tilt; }
void main(){ vec3 m=way(vec2(0.5)), p=way(a_pos.xy); float middle=atan(m.x,m.z), turn=mod(atan(p.x,p.z)-middle+3.14159265,6.2831853)-3.14159265+middle+u_heading;
 v_at=vec2(0.5+turn/6.2831853,(39.0-degrees(asin(clamp(p.y,-1.0,1.0))))/45.0); gl_Position=vec4(a_pos.x*2.0-1.0,a_pos.y*2.0-1.0,0.99999,1.0); }'''
SKY = HEAD + '''in vec2 v_at; uniform sampler2D u_sky; void main(){ colour=vec4(textureLod(u_sky,v_at,0.0).rgb,1.0); }'''

THING_VERTEX = VIEW + '''in vec3 a_pos; in vec4 a_uv; in vec3 a_edge; out vec4 v_colour; out vec2 v_at;
void main(){ vec2 d=a_pos.xy-u_eye.xy; float far=length(d); v_at=a_edge.xy; vec2 way=d/max(far,0.1);
 vec3 p=a_pos+vec3(vec2(way.y,-way.x)*a_edge.x,a_edge.y)*a_edge.z; if(a_edge.z==0.0) p.z+=max(0.0,far-60.0)*0.003;       /* the ground is coarser far away: stay above it */
 vec4 hazy=air(d/max(far,0.1),far);
 v_colour=vec4(a_uv.rgb*hazy.a+hazy.rgb*a_uv.a,a_uv.a); gl_Position=onto_wall(seen(p)); }'''
THING = HEAD + '''in vec4 v_colour; in vec2 v_at; void main(){ float f=1.0; if(v_at.x<5.0){ f=max(0.0,1.0-dot(v_at,v_at)); f*=f; } colour=v_colour*f; }'''

LETTERS_VERTEX = '''#version 300 es
in vec3 a_pos; in vec4 a_uv; out vec4 v_colour; void main(){ v_colour=a_uv; gl_Position=vec4(a_pos.xy,0.0,1.0); }'''
LETTERS = HEAD + '''in vec4 v_colour; void main(){ colour=v_colour; }'''


def tilt(pitch, roll):
    """Turns a level direction (right, up, forward) into the one the crew sees; columns as the graphics chip wants them."""
    a, b, c, d = math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch)
    lean = np.array([[a, -b, 0], [b, a, 0], [0, 0, 1]])                 # right wing down: the horizon climbs on the right
    nose = np.array([[1, 0, 0], [0, c, -d], [0, d, c]])                 # nose up: the horizon sinks
    return (lean @ nose).astype(np.float32)


class HeliScene(GameScene):
    refreshes = 2                                      # an even 30 pictures a second look calmer than 45 uneven ones

    def __init__(self, stage, region, width=WIDTH, height=HEIGHT):
        from OpenGL import GLES3
        self.stage, self.gl, self.gl3 = stage, stage.gl, GLES3
        self.size = width, height
        self.left, self.span = region['x'] * 360, region['w'] * 360
        self.top, self.height = (.5 - region['y']) * 180, region['h'] * 180
        self.state = self.received = None
        self.home = folder()
        self.world = json.loads((self.home / 'world.json').read_text())
        self.land = Land(self.home)
        self.floor = self.land.floor
        gl = GLES3
        self.programs = {}
        for name, vertex, fragment in (('ground', GROUND_VERTEX, GROUND), ('cores', TREE_VERTEX, CORE), ('trees', TREE_VERTEX, TREE), ('things', THING_VERTEX, THING), ('sky', SKY_VERTEX, SKY)):
            program = stage._link(vertex, fragment)
            if name == 'things':
                self.corner = gl.glGetAttribLocation(program, 'a_edge')
            self.programs[name] = program, {n: gl.glGetUniformLocation(program, n) for n in
                                            ('u_view', 'u_eye', 'u_heading', 'u_tilt', 'u_heights', 'u_fan', 'u_sky', 'u_ground', 'u_far', 'u_trees', 'u_shapes', 'u_first')}
        self._textures()
        x, y = np.meshgrid(np.linspace(0, 1, SPOKES + 1), np.linspace(0, 1, RINGS + 1))
        fan = np.stack([x, y, 0 * x], 2).reshape(-1, 3).astype(np.float32)
        i = np.arange(len(fan)).reshape(x.shape)
        faces = np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[:-1, :-1], i[1:, 1:], i[1:, :-1]], 2).astype(np.uint16)
        self.faces = faces.size
        x, y = np.meshgrid(np.linspace(0, 1, 17), np.linspace(0, 1, 11))
        dome = np.stack([x, y, 0 * x], 2).astype(np.float32)
        rows = [np.stack([dome[r], dome[r + 1]], 1).reshape(-1, 3) for r in range(10)]
        dome = np.concatenate([np.concatenate([q[:1], q, q[-1:]]) for q in rows])
        self.dome_size = len(dome)
        self.fan, self.index, self.dome, self.cores, self.leaves, self.goods = gl.glGenBuffers(6)
        self.things, self.standing = Things(self.floor), {}
        self.lister, self.asked, self.listed = Lister(self.home), None, None
        for kind, buffer, data in ((gl.GL_ARRAY_BUFFER, self.fan, fan), (gl.GL_ELEMENT_ARRAY_BUFFER, self.index, faces),
                                   (gl.GL_ARRAY_BUFFER, self.dome, dome)):
            gl.glBindBuffer(kind, buffer)
            gl.glBufferData(kind, data.nbytes, np.ascontiguousarray(data), gl.GL_STATIC_DRAW)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, 0)
        # Close to a wood the picture gets a little smaller, so the flight stays even.
        self.targets = []
        for scale in SIZES:
            w, h = int(width * scale), int(height * scale)
            self._init_target(w, h)
            self.targets.append((self.target, self.depth, self.fbo, (w, h)))
        self.crowded, self.slow, self.pace, self.last, self.calm = False, 0, 1 / 30, None, CALM_S
        self.sized = 0.0
        self._size()
        program = stage._link(LETTERS_VERTEX, LETTERS)
        self.letters = program, gl.glGenBuffers(1)
        self.written, self.corners_written = None, 0

    def _size(self):
        self.target, self.depth, self.fbo, self.size = self.targets[max(self.slow, int(self.crowded))]

    def _keep_pace(self, now):
        """Down to a smaller picture when the pictures come too slowly; later a careful try with the larger one."""
        step, self.last = now - self.last if self.last is not None else 1 / 30, now
        if step > .3:                                       # loading, not drawing
            return
        self.pace += (step - self.pace) * .12
        if self.pace > SLOW and self.slow < len(SIZES) - 1 and now - self.sized > .7:
            self.calm = min(60, self.calm * 2) if now - self.sized < 3 else CALM_S       # the last try was too early
            self.slow, self.pace, self.sized = max(self.slow, int(self.crowded)) + 1, 1 / 30, now
            self.slow = min(self.slow, len(SIZES) - 1)
        elif self.slow and self.pace < SLOW and now - self.sized > self.calm:
            self.slow, self.sized = self.slow - 1, now
        self._size()

    # ---- pictures ------------------------------------------------------------
    def _texture_of(self, unit, kind, sharp=1, tiled=False, smooth=True):
        gl = self.gl3
        texture = gl.glGenTextures(1)
        gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
        gl.glBindTexture(kind, texture)
        for key, value in ((gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_LINEAR if smooth else gl.GL_NEAREST), (gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR if smooth else gl.GL_NEAREST),
                           (gl.GL_TEXTURE_WRAP_S, gl.GL_REPEAT if tiled else gl.GL_CLAMP_TO_EDGE), (gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)):
            gl.glTexParameteri(kind, key, value)
        if sharp > 1:
            try:
                gl.glTexParameterf(kind, 0x84FE, sharp)      # sharp at flat angles
            except Exception:
                pass
        return texture

    @staticmethod
    def _levels(width, height):
        """Offset, width, height and bytes of every size of a compressed picture."""
        at = 0
        while True:
            size = (width + 3) // 4 * ((height + 3) // 4) * 8
            yield at, width, height, size
            at += size
            if width == height == 1:
                return
            width, height = max(1, width // 2), max(1, height // 2)

    def _compressed(self, unit, name, width, height, **how):
        gl, data = self.gl3, np.fromfile(self.home / name, np.uint8)
        texture = self._texture_of(unit, gl.GL_TEXTURE_2D, **how)
        for level, (at, w, h, size) in enumerate(self._levels(width, height)):
            gl.glCompressedTexImage2D(gl.GL_TEXTURE_2D, level, gl.GL_COMPRESSED_RGB8_ETC2, w, h, 0, size, data[at:at + size])
        return texture

    def _textures(self):
        gl, (columns, rows) = self.gl3, TILES
        self.stack = self._texture_of(1, gl.GL_TEXTURE_2D_ARRAY, sharp=4)
        gl.glTexStorage3D(gl.GL_TEXTURE_2D_ARRAY, 13, gl.GL_COMPRESSED_RGB8_ETC2, 4096, 4096, columns * rows)
        for layer in range(columns * rows):
            path = self.home / f'ground-{layer:02d}.etc'
            if not path.exists():
                raise RuntimeError(f'helicopter game: {path} is missing')
            data = np.fromfile(path, np.uint8)
            for level, (at, w, h, size) in enumerate(self._levels(4096, 4096)):
                gl.glCompressedTexSubImage3D(gl.GL_TEXTURE_2D_ARRAY, level, 0, 0, layer, w, h, 1, gl.GL_COMPRESSED_RGB8_ETC2, size, data[at:at + size])
        self.outer = self._compressed(2, 'far.etc', 4096, 4096, sharp=4)
        self.sky = self._compressed(3, 'sky.etc', 4096, 512, tiled=True)
        self.atlas, data, at = self._texture_of(4, gl.GL_TEXTURE_2D_ARRAY), np.fromfile(self.home / 'trees.rgba', np.uint8), 0
        for level in range(self.world['levels']):
            w, h, many = 2048 >> level, 256 >> level, self.world['models']            # one layer for each tree
            gl.glTexImage3D(gl.GL_TEXTURE_2D_ARRAY, level, gl.GL_RGBA8, w, h, many, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, data[at:at + w * h * many * 4])
            at += w * h * many * 4
        gl.glTexParameteri(gl.GL_TEXTURE_2D_ARRAY, gl.GL_TEXTURE_MAX_LEVEL, self.world['levels'] - 1)
        self.relief = self._texture_of(5, gl.GL_TEXTURE_2D, smooth=False)
        gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_R32F, 1600, 1600, 0, gl.GL_RED, gl.GL_FLOAT, self.land.heights)
        shapes = np.fromfile(self.home / 'shapes.f32', '<f4')
        self.shapes = self._texture_of(6, gl.GL_TEXTURE_2D, smooth=False)
        gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RG32F, 17, len(shapes) // 34, 0, gl.GL_RG, gl.GL_FLOAT, shapes)
        gl.glActiveTexture(gl.GL_TEXTURE0)

    # ---- one picture -----------------------------------------------------------
    def eye(self, ahead):
        s = self.state
        place = [p + v * ahead for p, v in zip(s['eye'], s.get('speed', (0, 0, 0)))]
        return place, s['heading'] + s.get('turn', 0) * ahead, s.get('pitch', 0), s.get('roll', 0)

    def _use(self, name, place, heading, lean):
        gl = self.gl3
        program, at = self.programs[name]
        gl.glUseProgram(program)
        gl.glUniform4f(at['u_view'], self.left, self.span, self.top, self.height)
        gl.glUniform1f(at['u_heading'], heading)
        gl.glUniformMatrix3fv(at['u_tilt'], 1, gl.GL_TRUE, lean)
        gl.glUniform1i(at['u_sky'], 3)
        if name != 'sky':
            gl.glUniform3f(at['u_eye'], *place)
            gl.glUniform1i(at['u_heights'], 5)
        return at

    def _visible(self, place, heading):
        """Hands the newest list to the graphics chip; the next one is made while pictures go on."""
        gl, look = self.gl3, math.radians(self.left + self.span / 2 - 180) + heading
        if not self.lister.busy and (self.listed is None or math.dist(self.asked[0], place[:2]) > 8
                                     or abs(math.remainder(self.asked[1] - look, 2 * math.pi)) > AROUND / 4):
            self.asked = tuple(place[:2]), look
            self.lister.ask(*place[:2], look, math.radians(self.span / 2) + AROUND)
        jumped = self.listed is None or math.dist(self.shown, place[:2]) > 300
        answer = self.lister.take(wait=jumped)
        if answer:
            for buffer, rows in ((self.cores, answer[0]), (self.leaves, answer[1])):
                gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
                gl.glBufferData(gl.GL_ARRAY_BUFFER, max(24, len(rows)), rows or None, gl.GL_STREAM_DRAW)
            self.listed, self.shown = answer[2:], self.asked[0]
            if self.listed[3] > CROWDED[1] or self.listed[3] < CROWDED[0]:
                self.crowded = self.listed[3] > CROWDED[1]
        return self.listed

    def draw(self, clock_ns):
        gl = self.gl3
        self._keep_pace(time.monotonic())
        if self.state is not None:
            ahead = max(0.0, min(.25, (clock_ns - self.state['t']) / 1e9))
            view = self.eye(ahead)
            solid, soft = self._goods(view, ahead)
            trees = self._visible(*view[:2])
        w, h = self.size
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glViewport(0, 0, w, h)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
        if self.state is not None:
            self._outside(*view, trees, solid, soft)
            self._write(self.state.get('texts', []), self.state.get('dial'))
        self._present()

    def _goods(self, view, ahead):
        """Puts what belongs to the mission into buffers: parts as (buffer, first corner, corners), solid ones and soft ones."""
        gl, look = self.gl3, math.radians(self.left + self.span / 2 - 180) + view[1]
        place, moving, solid = view[0], [], []
        for thing in self.state.get('things', ()):
            e, n = thing[1] - place[0], thing[2] - place[1]
            far = math.hypot(e, n)
            wide = math.atan2(45, max(1, far - 20))                      # nothing for walls that cannot show it
            if far > 60 and thing[0] != 'aim' and abs(math.remainder(math.atan2(e, n) - look, 2 * math.pi)) > math.radians(self.span / 2 + 8) + wide:
                continue
            if thing[0] in ('pad', 'pond', 'fold'):
                if thing[0] not in self.standing:
                    data = self.things.standing(thing)
                    buffer = int(gl.glGenBuffers(1))
                    gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
                    gl.glBufferData(gl.GL_ARRAY_BUFFER, data.nbytes, data, gl.GL_STATIC_DRAW)
                    self.standing[thing[0]] = buffer, 0, len(data)
                solid.append(self.standing[thing[0]])
            else:
                moving.append(thing)
        if not moving:
            return solid, []
        parts = self.things.build(moving, self.state['s'] + ahead, ahead, place)
        data = np.concatenate(parts)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.goods)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, max(40, data.nbytes), data if len(data) else None, gl.GL_STREAM_DRAW)
        first = len(parts[0])
        return solid + [(self.goods, 0, first)], [(self.goods, first, len(data) - first)]

    def _draw_goods(self, parts, place, heading, lean):
        gl = self.gl3
        if not any(count for _, _, count in parts):
            return
        self._use('things', place, heading, lean)
        for buffer, first, count in parts:
            if count:
                for index, size, offset in ((0, 3, 0), (1, 4, 12), (self.corner, 3, 28)):
                    self._corners(index, buffer, size, 40, offset)
                gl.glDrawArrays(gl.GL_TRIANGLES, first, count)
        for index in (1, self.corner):
            gl.glDisableVertexAttribArray(index)

    def _outside(self, place, heading, pitch, roll, trees, solid=(), soft=()):
        gl, lean = self.gl3, tilt(pitch, roll)
        for unit, kind, texture in ((1, gl.GL_TEXTURE_2D_ARRAY, self.stack), (2, gl.GL_TEXTURE_2D, self.outer), (3, gl.GL_TEXTURE_2D, self.sky),
                                    (4, gl.GL_TEXTURE_2D_ARRAY, self.atlas), (5, gl.GL_TEXTURE_2D, self.relief), (6, gl.GL_TEXTURE_2D, self.shapes)):
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(kind, texture)
        gl.glEnable(gl.GL_DEPTH_TEST)
        gl.glDepthFunc(gl.GL_LESS)
        cores, near, leaves, near_leaves = trees
        self._trees('cores', self.cores, ((0, 10, 0, near), (1, 4, near, cores)), place, heading, lean)
        self._draw_goods(solid, place, heading, lean)
        at = self._use('ground', place, heading, lean)
        gl.glUniform1i(at['u_ground'], 1)
        gl.glUniform1i(at['u_far'], 2)
        margin = 2 + math.degrees(abs(roll)) * .5
        above = max(1.0, place[2] - self.floor(place[0], place[1]))
        steep = math.radians(min(80, self.height - self.top + math.degrees(abs(pitch) + abs(roll)) + 3))
        gl.glUniform3f(at['u_fan'], self.left - margin, self.span + 2 * margin, max(1.0, above / math.tan(steep) * .6))
        self._corners(0, self.fan, 3, 12, 0)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, self.index)
        gl.glDrawElements(gl.GL_TRIANGLES, self.faces, gl.GL_UNSIGNED_SHORT, ctypes.c_void_p(0))
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, 0)
        gl.glDepthFunc(gl.GL_LEQUAL)
        self._use('sky', place, heading, lean)
        self._corners(0, self.dome, 3, 12, 0)
        gl.glDrawArrays(gl.GL_TRIANGLE_STRIP, 0, self.dome_size)
        gl.glDepthFunc(gl.GL_LESS)
        gl.glDepthMask(False)
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
        self._trees('trees', self.leaves, ((-1, 4, 0, leaves - near_leaves), (9, 8, leaves - near_leaves, leaves)), place, heading, lean)
        self._draw_goods(soft, place, heading, lean)
        gl.glDisable(gl.GL_BLEND)
        gl.glDepthMask(True)
        gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glActiveTexture(gl.GL_TEXTURE0)

    def _trees(self, name, buffer, parts, place, heading, lean):
        """parts: shape, number of corners, first and last tree"""
        gl = self.gl3
        self._corners(0, buffer, 3, 24, 0)
        self._corners(1, buffer, 3, 24, 12)
        at = self._use(name, place, heading, lean)
        gl.glUniform1i(at['u_trees'], 4)
        gl.glUniform1i(at['u_shapes'], 6)
        for index in (0, 1):
            gl.glVertexAttribDivisor(index, 1)
        for shape, corners, start, end in parts:
            if end > start:
                gl.glUniform1i(at['u_first'], shape)
                for index, offset in ((0, 0), (1, 12)):
                    gl.glVertexAttribPointer(index, 3, gl.GL_FLOAT, False, 24, ctypes.c_void_p(start * 24 + offset))
                gl.glDrawArraysInstanced(gl.GL_TRIANGLE_FAN if shape >= 0 else gl.GL_TRIANGLE_STRIP, 0, corners, end - start)
        for index in (0, 1):
            gl.glVertexAttribDivisor(index, 0)
        gl.glDisableVertexAttribArray(1)

    def _corners(self, index, buffer, size, stride, offset):
        gl = self.gl3
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        gl.glEnableVertexAttribArray(index)
        gl.glVertexAttribPointer(index, size, gl.GL_FLOAT, False, stride, ctypes.c_void_p(offset))

    def _write(self, texts, winch=None):
        """Lines on the walls: text, direction, height, size in degrees, colour. Built anew only when they change."""
        gl = self.gl3
        key = json.dumps([texts, winch])
        program, buffer = self.letters
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        if key != self.written:
            self.written, boxes = key, []
            for text, wall, y, size, colour in texts:
                x = (wall - self.left + 180) % 360 - 180 if self.span < 180 else wall - self.left
                dot, wide = size / 7, (len(text) * 6 - 1) * size / 7
                if x + wide / 2 < -2 or x - wide / 2 > self.span + 2:
                    continue
                left, top = x - wide / 2, y + size / 2
                boxes.append((left - dot * 3, top + dot * 2.2, left + wide + dot * 3, top - size - dot * 2.2, 0, 0, 0, .5))
                for i, char in enumerate(text):
                    for col, bits in enumerate(FONT.get(char, FONT[' '])):
                        for row in range(8):
                            if bits >> row & 1:
                                a, b = left + (i * 6 + col) * dot, top - row * dot
                                boxes.append((a, b, a + dot * 1.03, b - dot * 1.03, *COLOURS[colour][:3], 1))
            if winch:                                            # on the front wall, below the orders
                x = 180 - self.left if self.span >= 180 else (180 - self.left + 180) % 360 - 180
                if -8 < x < self.span + 8:
                    boxes += [(x + a, b - 6, x + c, d - 6, *rgba) for a, b, c, d, *rgba in dial(*winch)]
            v = np.array(boxes, np.float32).reshape(-1, 8)
            corners = v[:, [0, 1, 2, 1, 2, 3, 0, 1, 2, 3, 0, 3]].reshape(-1, 6, 2)
            data = np.concatenate([corners, np.repeat(v[:, None, 4:], 6, 1)], 2).reshape(-1, 6)
            data[:, 0] = data[:, 0] / self.span * 2 - 1
            data[:, 1] = (self.top - data[:, 1]) / self.height * 2 - 1
            self.corners_written = len(data)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, max(24, data.nbytes), data if len(data) else None, gl.GL_DYNAMIC_DRAW)
        if self.corners_written:
            gl.glUseProgram(program)
            gl.glEnable(gl.GL_BLEND)
            gl.glBlendFunc(gl.GL_SRC_ALPHA, gl.GL_ONE_MINUS_SRC_ALPHA)
            for index, size, offset in ((0, 2, 0), (1, 4, 8)):
                gl.glEnableVertexAttribArray(index)
                gl.glVertexAttribPointer(index, size, gl.GL_FLOAT, False, 24, ctypes.c_void_p(offset))
            gl.glDrawArrays(gl.GL_TRIANGLES, 0, self.corners_written)
            gl.glDisableVertexAttribArray(1)
            gl.glDisable(gl.GL_BLEND)

    def close(self):
        gl = self.gl3
        self.lister.close()
        gl.glDeleteTextures(6, [self.shapes, self.stack, self.outer, self.sky, self.atlas, self.relief])
        for target, depth, fbo, _ in self.targets:
            gl.glDeleteTextures(1, [target])
            gl.glDeleteFramebuffers(1, [fbo])
            gl.glDeleteRenderbuffers(1, [depth])
        for buffer, _, _ in self.standing.values():
            gl.glDeleteBuffers(1, [buffer])
        gl.glDeleteBuffers(7, [self.goods, self.fan, self.index, self.dome, self.cores, self.leaves, self.letters[1]])
        for program in (self.letters[0], *(p for p, _ in self.programs.values())):
            gl.glDeleteProgram(program)
