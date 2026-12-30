"""The Lüneburg Heath from a helicopter: real terrain and light calculated beforehand, put together 60 times a second.

Ground, trees and sky are baked pictures (tools/heli). A projector sees one part of the full circle; every point is
turned into a direction, so all twelve pictures meet. The ground is a fan of cells around the helicopter, fine at hand
and coarse far away; the trees are pictures from eight sides that turn towards the viewer."""
import ctypes
import json
import math
import os
from pathlib import Path

import numpy as np

from space_scene import WIDTH, HEIGHT, GameScene

TILE, TILES = 800, (4, 5)
WEST, NORTH, WIDE = -7000.0, 10000.0, 16000.0          # the outer country in metres from the corner of the middle
CELL, CELLS = 100, (44, 54)                            # trees are stored by squares of 100 m
TREES_TO = 2600.0
RINGS, SPOKES = 120, 60
HAZE = 7500.0

VIEW = '''#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
uniform vec4 u_view;                                   /* left, span, top, height of this projector in degrees */
uniform vec3 u_eye; uniform float u_heading; uniform mat3 u_tilt;
uniform sampler2D u_heights;
float height(vec2 p){ vec2 q=clamp(vec2(p.x+7000.0,10000.0-p.y)/10.0-0.5,vec2(0.0),vec2(1597.9)); ivec2 i=ivec2(q); vec2 f=q-vec2(i);
 return mix(mix(texelFetch(u_heights,i,0).r,texelFetch(u_heights,i+ivec2(1,0),0).r,f.x),mix(texelFetch(u_heights,i+ivec2(0,1),0).r,texelFetch(u_heights,i+ivec2(1,1),0).r,f.x),f.y); }
vec4 onto_wall(vec3 p){                                /* p: right, up, forward as the crew sees it */
 float middle=u_view.x+u_view.y*0.5, az=180.0+degrees(atan(p.x,p.z)); az=middle+mod(az-middle+180.0,360.0)-180.0;
 float el=degrees(atan(p.y,length(p.xz))), far=max(length(p),0.5);
 vec2 at=vec2((az-u_view.x)/u_view.y*2.0-1.0,(u_view.z-el)/u_view.w*2.0-1.0);                 /* the picture's first row is its top */
 return vec4(at*far,(1.0-2.0*1.5/(far+1.5))*far,far); }
vec3 seen(vec3 world){ vec3 d=world-u_eye; float s=sin(u_heading), c=cos(u_heading); return u_tilt*vec3(d.x*c-d.y*s,d.z,d.x*s+d.y*c); }
'''
GROUND_VERTEX = VIEW + '''in vec3 a_pos; uniform vec3 u_fan; out vec2 v_at; out float v_far; out vec2 v_bearing;
void main(){ float turn=radians(u_fan.x+a_pos.x*u_fan.y-180.0)+u_heading, r=u_fan.z*pow(11000.0/u_fan.z,a_pos.y);
 vec2 way=vec2(sin(turn),cos(turn)); v_at=u_eye.xy+way*r; v_far=r; v_bearing=way; gl_Position=onto_wall(seen(vec3(v_at,height(v_at)))); }'''
AIR = '''#version 300 es
precision highp float; precision highp int; precision mediump sampler2D; precision mediump sampler2DArray;
uniform sampler2D u_sky; out vec4 colour;
vec3 haze(vec2 way){ return textureLod(u_sky,vec2(0.5+atan(way.x,way.y)/6.2831853,0.80),5.0).rgb; }
vec3 air(vec3 c,float far,vec2 way){ return mix(haze(way),c,exp(-far/%.1f)); }
''' % HAZE
GROUND = AIR + '''in vec2 v_at; in float v_far; in vec2 v_bearing; uniform sampler2DArray u_ground; uniform sampler2D u_far;
void main(){ vec2 q=v_at/800.0, dx=dFdx(v_at), dy=dFdy(v_at); vec3 c;
 float inside=min(min(v_at.x,2985.0-v_at.x),min(v_at.y,3995.0-v_at.y));
 if(inside>0.0){ vec2 cell=floor(q), f=q-cell; c=textureGrad(u_ground,vec3(f.x,1.0-f.y,cell.y*4.0+cell.x),vec2(dx.x,-dx.y)/800.0,vec2(dy.x,-dy.y)/800.0).rgb; }
 if(inside<40.0){ vec2 u=vec2(v_at.x+7000.0,10000.0-v_at.y)/16000.0; vec3 o=textureGrad(u_far,u,vec2(dx.x,-dx.y)/16000.0,vec2(dy.x,-dy.y)/16000.0).rgb; c=inside>0.0?mix(o,c,inside/40.0):o; }
 colour=vec4(air(c,v_far,v_bearing),1.0); }'''
TREE_VERTEX = VIEW + '''in vec3 a_pos; in vec4 a_uv; in vec2 a_edge; out vec3 v_uv; out float v_far; out vec2 v_bearing; out float v_shade;
void main(){ vec2 d=a_pos.xy-u_eye.xy; float far=length(d); vec2 way=d/max(far,0.1), side=vec2(way.y,-way.x);
 float corner=a_edge.x, high=a_edge.y, big=a_uv.x*1.08, turn=floor(a_uv.z*0.5), dense=a_uv.z-turn*2.0;
 float view=mod(floor(atan(way.x,way.y)/0.7853982+0.5)+turn+16.0,8.0);
 vec3 p=vec3(a_pos.xy+side*(corner-0.5)*big,a_pos.z+(high-0.5)*big+a_uv.x*0.5);
 v_uv=vec3((view+0.004+corner*0.992)/8.0,0.996-high*0.992,a_uv.y); v_far=far; v_bearing=way; v_shade=mix(1.0,mix(0.42,1.0,smoothstep(0.15,0.8,high)),dense);
 gl_Position=onto_wall(seen(p)); }'''
TREE = AIR + '''in vec3 v_uv; in float v_far; in vec2 v_bearing; in float v_shade; uniform sampler2DArray u_trees;
void main(){ vec4 c=texture(u_trees,v_uv); if(c.a<0.43) discard; colour=vec4(air(c.rgb*v_shade,v_far,v_bearing),1.0); }'''
SKY_VERTEX = '''#version 300 es
in vec3 a_pos; out vec2 v_at; void main(){ v_at=a_pos.xy; gl_Position=vec4(a_pos.x*2.0-1.0,1.0-a_pos.y*2.0,0.99999,1.0); }'''
SKY = AIR + '''in vec2 v_at; uniform vec4 u_view; uniform float u_heading; uniform mat3 u_tilt;
void main(){ float az=radians(u_view.x+v_at.x*u_view.y-180.0), el=radians(u_view.z-(1.0-v_at.y)*u_view.w);
 vec3 p=vec3(sin(az)*cos(el),sin(el),cos(az)*cos(el))*u_tilt; float turn=atan(p.x,p.z)+u_heading;
 colour=vec4(textureLod(u_sky,vec2(fract(0.5+turn/6.2831853),(39.0-degrees(asin(clamp(p.y,-1.0,1.0))))/45.0),0.0).rgb,1.0); }'''


def folder():
    return Path(os.environ.get('IMMERSIVE_HELI_DIR', '/var/lib/immersive/heli'))


def tilt(pitch, roll):
    """Turns a level direction (right, up, forward) into the one the crew sees; columns as the graphics chip wants them."""
    a, b, c, d = math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch)
    lean = np.array([[a, -b, 0], [b, a, 0], [0, 0, 1]])                 # right wing down: the horizon climbs on the right
    nose = np.array([[1, 0, 0], [0, c, -d], [0, d, c]])                 # nose up: the horizon sinks
    return (lean @ nose).astype(np.float32)


class HeliScene(GameScene):
    def __init__(self, stage, region, width=WIDTH, height=HEIGHT):
        from OpenGL import GLES3
        self.stage, self.gl, self.gl3 = stage, stage.gl, GLES3
        self.size = width, height
        self.left, self.span = region['x'] * 360, region['w'] * 360
        self.top, self.height = (.5 - region['y']) * 180, region['h'] * 180
        self.state = self.received = None
        self.home = folder()
        self.world = json.loads((self.home / 'world.json').read_text())
        self.ground_heights = np.fromfile(self.home / 'heights.f32', '<f4').reshape(1600, 1600)
        self.cells = np.fromfile(self.home / 'cells.i32', '<i4')
        gl = GLES3
        self.programs = {}
        for name, vertex, fragment in (('ground', GROUND_VERTEX, GROUND), ('trees', TREE_VERTEX, TREE), ('sky', SKY_VERTEX, SKY)):
            program = stage._link(vertex, fragment)
            self.programs[name] = program, {n: gl.glGetUniformLocation(program, n) for n in
                                            ('u_view', 'u_eye', 'u_heading', 'u_tilt', 'u_heights', 'u_fan', 'u_sky', 'u_ground', 'u_far', 'u_trees')}
        self._textures()
        x, y = np.meshgrid(np.linspace(0, 1, SPOKES + 1), np.linspace(0, 1, RINGS + 1))
        fan = np.stack([x, y, 0 * x], 2).reshape(-1, 3).astype(np.float32)
        i = np.arange(len(fan)).reshape(x.shape)
        faces = np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[:-1, :-1], i[1:, 1:], i[1:, :-1]], 2).astype(np.uint16)
        self.faces = faces.size
        self.fan, self.index, self.square, self.trees = gl.glGenBuffers(4)
        table = np.fromfile(self.home / 'trees.f32', '<f4').reshape(-1, 6)
        for kind, buffer, data in ((gl.GL_ARRAY_BUFFER, self.fan, fan), (gl.GL_ELEMENT_ARRAY_BUFFER, self.index, faces),
                                   (gl.GL_ARRAY_BUFFER, self.square, np.float32([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]])), (gl.GL_ARRAY_BUFFER, self.trees, table)):
            gl.glBindBuffer(kind, buffer)
            gl.glBufferData(kind, data.nbytes, np.ascontiguousarray(data), gl.GL_STATIC_DRAW)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, 0)
        self._init_target(width, height)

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
        gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_R32F, 1600, 1600, 0, gl.GL_RED, gl.GL_FLOAT, self.ground_heights)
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

    def _runs(self, place, heading):
        """Trees of the squares this projector looks at, the nearest first."""
        half = math.radians(self.span / 2 + 3)
        look = math.radians(self.left + self.span / 2 - 180) + heading
        e, n = np.meshgrid((np.arange(CELLS[0]) + .5) * CELL - 700 - place[0], (np.arange(CELLS[1]) + .5) * CELL - 700 - place[1])
        ahead, aside = e * math.sin(look) + n * math.cos(look), np.abs(e * math.cos(look) - n * math.sin(look))
        far, slack = np.hypot(e, n), CELL * .75
        shown = (far < TREES_TO) & (ahead > -slack) & (aside * math.cos(half) - ahead * math.sin(half) < slack)
        which = np.flatnonzero(shown.ravel())
        which = which[np.argsort(far.ravel()[which])]
        first, count = self.cells[which], self.cells[which + 1] - self.cells[which]
        return [(a, b) for a, b in zip(first.tolist(), count.tolist()) if b]

    def draw(self, clock_ns):
        gl, (w, h) = self.gl3, self.size
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glViewport(0, 0, w, h)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
        if self.state is not None:
            self._outside(*self.eye(max(0.0, min(.25, (clock_ns - self.state['t']) / 1e9))))
        self._present()

    def _outside(self, place, heading, pitch, roll):
        gl, lean = self.gl3, tilt(pitch, roll)
        for unit, kind, texture in ((1, gl.GL_TEXTURE_2D_ARRAY, self.stack), (2, gl.GL_TEXTURE_2D, self.outer), (3, gl.GL_TEXTURE_2D, self.sky),
                                    (4, gl.GL_TEXTURE_2D_ARRAY, self.atlas), (5, gl.GL_TEXTURE_2D, self.relief)):
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(kind, texture)
        gl.glEnable(gl.GL_DEPTH_TEST)
        gl.glDepthFunc(gl.GL_LEQUAL)
        at = self._use('trees', place, heading, lean)
        gl.glUniform1i(at['u_trees'], 4)
        self._corners(2, self.square, 2, 12, 0)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.trees)
        for index in (0, 1):
            gl.glEnableVertexAttribArray(index)
            gl.glVertexAttribDivisor(index, 1)
        for first, count in self._runs(place, heading):
            gl.glVertexAttribPointer(0, 3, gl.GL_FLOAT, False, 24, ctypes.c_void_p(first * 24))
            gl.glVertexAttribPointer(1, 3, gl.GL_FLOAT, False, 24, ctypes.c_void_p(first * 24 + 12))
            gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, count)
        for index in (0, 1):
            gl.glVertexAttribDivisor(index, 0)
        gl.glDisableVertexAttribArray(1)
        gl.glDisableVertexAttribArray(2)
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
        self._use('sky', place, heading, lean)
        self._corners(0, self.square, 3, 12, 0)
        gl.glDrawArrays(gl.GL_TRIANGLE_STRIP, 0, 4)
        gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glActiveTexture(gl.GL_TEXTURE0)

    def _corners(self, index, buffer, size, stride, offset):
        gl = self.gl3
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        gl.glEnableVertexAttribArray(index)
        gl.glVertexAttribPointer(index, size, gl.GL_FLOAT, False, stride, ctypes.c_void_p(offset))

    def floor(self, e, n):
        """Height of the ground (or of the treetops outside the middle)."""
        x, y = min(1597.9, max(0, (e - WEST) / 10 - .5)), min(1597.9, max(0, (NORTH - n) / 10 - .5))
        i, j, g = int(y), int(x), self.ground_heights
        u, v = x - j, y - i
        return float((g[i, j] * (1 - u) + g[i, j + 1] * u) * (1 - v) + (g[i + 1, j] * (1 - u) + g[i + 1, j + 1] * u) * v)

    def close(self):
        gl = self.gl3
        gl.glDeleteTextures(6, [self.stack, self.outer, self.sky, self.atlas, self.relief, self.target])
        gl.glDeleteBuffers(4, [self.fan, self.index, self.square, self.trees])
        gl.glDeleteFramebuffers(1, [self.fbo])
        gl.glDeleteRenderbuffers(1, [self.depth])
        for program, _ in self.programs.values():
            gl.glDeleteProgram(program)
