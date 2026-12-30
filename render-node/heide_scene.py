"""Draw the Lüneburg Heath for the kart race: every wall is the view behind one kart.

A wall is a flat picture plane with its own camera. Each projector draws its
part of that plane; the room geometry then puts it onto the wall like a film.
Everything is a pure function of the shared clock and the game state, so
neighbouring projectors draw identical pixels in their overlap.
"""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.heide_track import COURSES, PODIUM_AT, PODIUM_SIDE, PODIUM_UP, RAMP, GAP, SIZE
from heide_themes import THEMES
from space_scene import COLOURS, FONT, HEIGHT, PAD_LINES, WIDTH, GameScene

ZOOM, WIDER, HORIZON = .78, .15, .055                       # size of the picture, height of the horizon on the wall
CAMERA_BACK, CAMERA_UP = 7.0, 2.7
MAP = 2048
SLIVER = .4                                     # degrees of a neighbouring wall that are not worth a picture
KARTS = np.array([[.13, .42, .95], [.98, .42, .08], [.16, .72, .22], [.95, .25, .66]], np.float32)
SUN = np.array([-.45, .78, .43], np.float32)
STRIDE = 40

# Ground and sky are a net from the picture's edge to the horizon: the geometry is worked out at its knots,
# which leaves one division per pixel.
NET = f'''attribute vec3 a_pos; uniform vec4 u_view; uniform float u_wall; uniform vec4 u_camera; uniform vec2 u_up; uniform float u_edge;
varying vec3 v_way;
void main(){{
 float az=u_view.x+(a_pos.x+1.0)*0.5*u_view.y, a=clamp(radians(az-u_wall),-1.4,1.4), x=tan(a);
 float e=mix(radians(u_edge),atan({HORIZON}*cos(a)),a_pos.y), y=(tan(e)/cos(a)-{HORIZON})/u_up.y;
 x/=u_up.y;
 gl_Position=vec4(a_pos.x,(u_view.z-degrees(e))*2.0/u_view.w-1.0,0.9999,1.0);
 WAY }}'''
GROUND_VERTEX = NET.replace('WAY', 'v_way=vec3(u_camera.z+u_camera.w*x, u_camera.w-u_camera.z*x, -y);')
SKY_VERTEX = NET.replace('WAY', 'v_way=vec3((atan(u_camera.z,u_camera.w)+atan(x))/6.28318531+0.5, atan(y,length(vec2(1.0,x)))/0.44, 0.0);')
GROUND = f'''precision highp float; varying vec3 v_way; uniform vec4 u_camera; uniform vec2 u_up; uniform sampler2D u_map; uniform sampler2D u_grain; uniform vec3 u_fog; uniform vec3 u_mist;
void main(){{
 float far=u_up.x/max(v_way.z,0.004); vec2 at=u_camera.xy+v_way.xy*far;
 vec3 land=texture2D(u_map,at*{1 / SIZE:.8f}+0.5).rgb;
 vec4 grain=texture2D(u_grain,at*0.31);
 land*=mix(1.0,0.35+0.65*(grain.r+grain.g),0.75/(1.0+far*0.02));
 gl_FragColor=vec4(mix(land,u_fog,clamp((far-u_mist.x)*u_mist.y,0.0,u_mist.z)),1.0); }}'''
SKY = '''precision highp float; varying vec3 v_way; uniform sampler2D u_sky;
void main(){ gl_FragColor=texture2D(u_sky,vec2(v_way.x,clamp(v_way.y,0.004,0.996))); }'''
THING_VERTEX = f'''attribute vec3 a_pos; attribute vec3 a_uv; attribute vec4 a_edge; varying vec4 v_col;
uniform vec4 u_view; uniform float u_wall; uniform vec4 u_camera; uniform vec2 u_up; uniform vec3 u_fog; uniform vec3 u_mist; uniform vec3 u_light;
void main(){{
 vec2 d=a_pos.xz-u_camera.xy, o=a_uv.xy-u_camera.xy;
 float z=dot(d,u_camera.zw), x=d.x*u_camera.w-d.y*u_camera.z;
 if(dot(o,u_camera.zw)<a_uv.z+0.3){{ gl_Position=vec4(3.0,3.0,3.0,1.0); v_col=vec4(0.0); }}
 else {{
  float a=atan(x*u_up.y/z), e=atan(((a_pos.y-u_up.x)*u_up.y/z+{HORIZON})*cos(a));
  gl_Position=vec4((u_wall+degrees(a)-u_view.x)*2.0/u_view.y-1.0, (u_view.z-degrees(e))*2.0/u_view.w-1.0, min(z/110.0-1.0,0.999), 1.0);
  v_col=vec4(mix(a_edge.rgb*u_light,u_fog,clamp((z-u_mist.x)*u_mist.y,0.0,u_mist.z)),a_edge.a); }} }}'''
# Moving things: one mesh per kind, repeated; the chip turns, leans, lights and places each copy.
COPIES = 24
MOVER_VERTEX = THING_VERTEX.replace('uniform vec4 u_view;', f'uniform vec4 u_at[{COPIES}]; uniform vec4 u_turn[{COPIES}]; uniform vec4 u_tint[{COPIES}]; uniform float u_radius; uniform vec4 u_view;') \
    .replace('vec2 d=a_pos.xz-u_camera.xy, o=a_uv.xy-u_camera.xy;', f'''int n=int(a_edge.a+0.5); vec4 at=u_at[n], turn=u_turn[n], tint=u_tint[n];
 vec3 q=a_pos*vec3(2.0-turn.w,turn.w,2.0-turn.w)*at.w; q.x+=q.y*turn.z;
 vec3 there=vec3(turn.y*q.x+turn.x*q.z,q.y,turn.y*q.z-turn.x*q.x)+at.xyz, up=vec3(turn.y*a_uv.x+turn.x*a_uv.z,a_uv.y,turn.y*a_uv.z-turn.x*a_uv.x);
 vec4 paint=vec4(a_edge.rgb*tint.rgb*(0.56+0.52*max(dot(up,vec3({SUN[0]},{SUN[1]},{SUN[2]})),0.0)+0.1*up.y),tint.a);
 vec2 d=there.xz-u_camera.xy, o=at.xz-u_camera.xy;''') \
    .replace('a_uv.z+0.3', 'u_radius*at.w+0.3').replace('a_pos.y-', 'there.y-').replace('a_edge.rgb*u_light', 'paint.rgb*u_light').replace(',a_edge.a); }', ',paint.a); }')
# Displays: x and y on the flat wall, 1 is the distance from the middle of the room to it.
PLATE_VERTEX = '''attribute vec3 a_pos; attribute vec4 a_edge; varying vec4 v_col; uniform vec4 u_view; uniform float u_wall;
void main(){ float a=atan(a_pos.x), e=atan(a_pos.y*cos(a));
 gl_Position=vec4((u_wall+degrees(a)-u_view.x)*2.0/u_view.y-1.0, (u_view.z-degrees(e))*2.0/u_view.w-1.0, 0.0, 1.0); v_col=a_edge; }'''
PAINT = 'precision mediump float; varying vec4 v_col; void main(){ gl_FragColor=v_col; }'
DEGREE = math.radians(1)


# ---- simple bodies: triangles (n, 3, 3) and one colour each -----------------
def _ico():
    g = (1 + 5 ** .5) / 2
    v = np.array([[-1, g, 0], [1, g, 0], [-1, -g, 0], [1, -g, 0], [0, -1, g], [0, 1, g], [0, -1, -g], [0, 1, -g],
                  [g, 0, -1], [g, 0, 1], [-g, 0, -1], [-g, 0, 1]], np.float32)
    f = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
         [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]]
    return v[np.array(f)] / np.linalg.norm(v[0])


ICO = _ico()


def ball(at, size, colour):
    return ICO * np.float32(size) + np.float32(at), colour


def box(at, size, colour):
    x, y, z = np.float32(size) / 2
    c = np.array([[i, j, k] for i in (-x, x) for j in (-y, y) for k in (-z, z)], np.float32) + np.float32(at)
    f = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    return np.concatenate([c[[[a, b, d], [a, d, e]]] for a, b, d, e in f]), colour


def cone(at, low, high, tall, colour, sides=7, axis='y'):
    """A cone, or a tube when both radii are above zero; closed at the far end."""
    a = np.linspace(0, 2 * math.pi, sides + 1)
    ring = np.stack([np.cos(a), np.zeros_like(a), np.sin(a)], 1)
    b, t = ring * low, ring * high + [0, tall, 0]
    top = np.array([0, tall, 0])
    tri = [[b[i], b[i + 1], t[i + 1]] for i in range(sides)] + [[b[i], t[i + 1], t[i]] for i in range(sides) if high] + \
          [[t[i], t[i + 1], top] for i in range(sides) if high]
    out = np.array(tri, np.float32)
    if axis == 'x':
        out = out[..., [1, 0, 2]]
    elif axis == 'z':
        out = out[..., [0, 2, 1]]
    return out + np.float32(at), colour


def body(*parts):
    """Join bodies into triangles, outward normals and colours."""
    tri = np.concatenate([p for p, _ in parts])
    colour = np.concatenate([np.broadcast_to(np.float32(c), (len(p), 3)) for p, c in parts])
    middle = np.concatenate([np.broadcast_to(p.reshape(-1, 3).mean(0), (len(p), 3)) for p, _ in parts])
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True) + 1e-9
    normal *= np.where(((tri.mean(1) - middle) * normal).sum(1, keepdims=True) < 0, -1, 1)
    return tri, normal, colour


def placed(shape, x, z, heading=0.0, size=1.0, up=0.0, tint=None, radius=1.0):
    """Turn, light and place a body: rows of position, origin with radius, colour."""
    tri, normal, colour = shape
    s, c = math.sin(heading), math.cos(heading)
    turn = np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]], np.float32)
    light = .56 + .52 * np.clip((normal @ turn) @ SUN, 0, 1) + .1 * normal[:, 1]
    out = np.empty((len(tri), 3, 10), np.float32)
    out[..., :3] = tri * size @ turn + np.float32((x, up, z))
    out[..., 3:6] = x, z, radius * size
    out[..., 6:9] = ((colour if tint is None else colour * tint) * light[:, None])[:, None]
    out[..., 9] = 1
    return out.reshape(-1, 10)


def limb(a, b, thick, colour, sides=6):
    """A tube between two points: arms and legs."""
    a, b = np.float32(a), np.float32(b)
    way = (b - a) / np.linalg.norm(b - a)
    side = np.cross(way, (0, 1, 0) if abs(way[1]) < .9 else (1, 0, 0))
    side /= np.linalg.norm(side)
    up = np.cross(side, way)
    t = np.linspace(0, 2 * math.pi, sides + 1)
    ring = (np.cos(t)[:, None] * side + np.sin(t)[:, None] * up) * thick
    p, q = (ring + a).astype(np.float32), (ring * .85 + b).astype(np.float32)
    return np.array([t for i in range(sides) for t in ([p[i], p[i + 1], q[i + 1]], [p[i], q[i + 1], q[i]])], np.float32), colour


def _seated(who):
    """Legs on the pedals and arms on the wheel."""
    leg, boot, sleeve, hand = (((.33, .28, .24), (.24, .16, .10), (.22, .26, .36), (.93, .72, .56)), ((.92, .92, .87), (.30, .26, .20), (.95, .95, .90), (.86, .80, .55)),
                               ((.16, .15, .15), (.07, .06, .06), (.70, .67, .61), (.10, .09, .09)), ((.40, .41, .44), (.26, .26, .29), (.44, .45, .48), (.70, .69, .67)))[who]
    out = []
    for s in (-1, 1):
        out += [limb((s * .16, .60, -.10), (s * .25, .84, .40), .125, leg), ball((s * .25, .84, .40), .125, leg), limb((s * .25, .84, .40), (s * .20, .56, .82), .10, leg), ball((s * .20, .58, .90), (.10, .11, .18), boot),
                limb((s * .32, 1.06, -.12), (s * .40, .92, .16), .085, sleeve), limb((s * .40, .92, .16), (s * .19, .97, .42), .075, sleeve), ball((s * .18, .97, .44), .085, hand)]
    return out


def _driver(who, colour):
    """Shepherd, beekeeper, Heidschnucke or wolf, seen mostly from behind."""
    if who == 0:                                         # wide grey felt hat and a long cape
        felt = (.36, .34, .30)
        return [ball((0, .92, -.14), (.36, .46, .28), (.22, .26, .36)), ball((0, 1.42, -.08), .23, (.93, .72, .56)), cone((0, 1.50, -.08), .52, .48, .05, felt, 11),
                cone((0, 1.54, -.08), .27, .20, .24, felt, 9), cone((0, 1.55, -.08), .28, .28, .06, colour, 9)]
    if who == 1:                                         # straw hat with a net, white suit
        straw = (.93, .80, .42)
        return [ball((0, .92, -.12), (.33, .44, .27), (.95, .95, .90)), cone((0, 1.12, -.08), .30, .36, .42, (.20, .20, .20), 9),
                cone((0, 1.54, -.08), .50, .46, .05, straw, 11), cone((0, 1.58, -.08), .26, .21, .18, straw, 9), cone((0, 1.58, -.08), .275, .275, .06, colour, 9)]
    if who == 2:                                         # grey wool, black head, big curled horns
        wool, black, horn = (.74, .71, .65), (.10, .09, .09), (.62, .54, .40)
        return [ball((0, .95, -.14), (.44, .46, .34), wool), ball((0, 1.45, -.12), (.27, .22, .24), wool), ball((0, 1.42, .08), (.20, .22, .26), black)] + \
               [ball((s * x, y, z), r, horn) for s in (-1, 1) for x, y, z, r in ((.24, 1.56, -.08, .12), (.38, 1.55, -.16, .11), (.46, 1.43, -.14, .10), (.44, 1.31, -.05, .08))] + \
               [box((s * .30, 1.40, .02), (.2, .07, .1), black) for s in (-1, 1)]
    grey, pale = (.44, .45, .48), (.72, .71, .69)        # pointed ears, scarf, bushy tail
    return [ball((0, .92, -.14), (.36, .46, .29), grey), ball((0, 1.43, -.05), (.27, .25, .27), grey), ball((0, 1.36, .24), (.12, .11, .24), pale),
            cone((-.17, 1.56, -.06), .12, 0, .30, grey, 4), cone((.17, 1.56, -.06), .12, 0, .30, grey, 4), cone((0, 1.16, -.1), .27, .25, .10, colour, 9),
            ball((.12, .95, -1.0), (.16, .17, .42), grey), ball((.16, 1.02, -1.35), (.11, .12, .2), pale)]


def _kart(colour, who):
    dark, steel = (.10, .10, .12), (.55, .57, .6)
    light = np.minimum(1, colour * .6 + .45)
    parts = [box((0, .34, -.05), (1.0, .24, 1.9), colour), box((0, .42, .95), (.7, .2, .55), colour), box((0, .33, 1.25), (1.35, .1, .22), light),
             box((0, .62, -.95), (1.2, .1, .3), light), *(box((x, .62, -1.11), (.24, .10, .05), (.42, .05, .05)) for x in (-.42, .42)), box((0, .5, -.75), (.75, .42, .4), dark), box((0, .62, -.38), (.62, .5, .12), dark), *((p - np.float32((0, .10, 0)), c) for p, c in _driver(who, colour)), *_seated(who),
             *(box((x, .60, -.05), (.10, .34, 1.15), colour) for x in (-.50, .50)), *(box((x, .78, -.05), (.12, .05, 1.17), light) for x in (-.50, .50)),
             cone((-.3, .5, -1.0), .08, .08, -.4, steel, 5, 'z'), cone((.3, .5, -1.0), .08, .08, -.4, steel, 5, 'z'),
             box((0, .97, .48), (.44, .07, .06), dark), limb((0, .55, .80), (0, .95, .50), .04, dark)]
    for x in (-.62, .62):
        for z, r in ((.72, .27), (-.72, .32)):
            parts += [cone((x - .14, r, z), r, r, .28, dark, 9, 'x'), cone((x + (.15 if x > 0 else -.15), r, z), r * .5, .001, .01 if x > 0 else -.01, steel, 7, 'x')]
    return body(*parts)


KART = [_kart(c, i) for i, c in enumerate(KARTS)]
_wool, _black = (.66, .63, .57), (.09, .08, .08)
SHEEP = body(ball((0, .72, 0), (.38, .38, .62), _wool), ball((0, .92, .25), (.30, .26, .34), (.72, .69, .63)), ball((0, .98, .72), (.15, .17, .27), _black),
             cone((-.13, 1.08, .62), .07, 0, .26, (.5, .44, .34), 4), cone((.13, 1.08, .62), .07, 0, .26, (.5, .44, .34), 4),
             *(box((x, .2, z), (.09, .42, .09), _black) for x in (-.2, .2) for z in (-.36, .36)))
COIN = body(cone((0, .75, -.05), .46, .46, .1, (1, .78, .12), 10, 'z'), cone((0, .75, .05), .33, .33, .015, (1, .93, .45), 10, 'z'),
            cone((0, .75, -.05), .33, .33, -.015, (1, .93, .45), 10, 'z'))
CRATE = body(box((0, .85, 0), (1.15, 1.15, 1.15), (.74, .50, .24)), box((0, .85, 0), (1.2, .22, 1.2), (.55, .20, .62)), box((0, .85, 0), (.22, 1.2, 1.2), (.62, .24, .70)),
             box((0, .85, 0), (1.2, 1.2, .22), (.62, .24, .70)))
POTATO = body(ball((0, 0, 0), (.36, .36, .52), (.78, .58, .30)), ball((.2, .2, .2), .1, (.55, .38, .18)))
DUNG = body(*(ball(p, r, c) for p, r, c in (((0, .12, 0), .3, (.23, .15, .07)), ((.3, .1, .1), .22, (.18, .11, .05)), ((-.26, .1, .16), .23, (.21, .13, .06)),
                                           ((.05, .1, -.3), .22, (.17, .1, .05)), ((.02, .36, .02), .2, (.27, .18, .09)))))
LAMP = body(*(box((x, .62, -1.13), (.26, .12, .06), (1, .08, .05)) for x in (-.42, .42)))
FLAME = body(cone((-.3, .5, -1.4), .13, 0, -1.0, (1, .62, .1), 5, 'z'), cone((.3, .5, -1.4), .13, 0, -1.0, (1, .62, .1), 5, 'z'))
PUFF = body(ball((0, 0, 0), 1, (1, 1, 1)))
_bark, _leaf = (.93, .92, .88), (.56, .68, .20)
BIRCH = body(cone((0, 0, 0), .16, .07, 5.2, _bark, 6), box((0, 1.1, 0), (.31, .12, .31), (.2, .2, .2)), box((0, 2.3, 0), (.27, .1, .27), (.2, .2, .2)),
             ball((0, 4.9, 0), (1.25, 1.5, 1.25), _leaf), ball((.75, 3.9, .3), (.85, .9, .85), (.48, .62, .17)),
             ball((-.7, 4.1, -.4), (.9, 1.0, .9), (.62, .70, .24)), ball((.1, 6.2, -.1), (.75, .9, .75), (.68, .74, .28)))
JUNIPER = body(ball((0, 1.2, 0), (.72, 1.35, .72), (.13, .27, .17)), ball((.12, 2.3, .05), (.5, 1.1, .5), (.17, .33, .20)), ball((-.3, 1.0, .3), (.5, .9, .5), (.11, .23, .15)))
BOULDER = body(ball((0, .45, 0), (1.05, .75, .85), (.60, .59, .57)), ball((.6, .25, .4), (.5, .42, .5), (.52, .52, .51)))
SKEP = body(box((0, .3, 0), (.9, .1, .9), (.45, .32, .18)), box((0, .13, 0), (.7, .26, .7), (.35, .25, .14)), ball((0, .72, 0), (.42, .5, .42), (.84, .66, .30)), box((0, .5, .4), (.2, .14, .1), _black))


def _heather():
    """A cushion of upright flower stems on green twigs, and which of its triangles are twigs."""
    r, tri, normal, shade, twig = np.random.RandomState(8), [], [], [], []
    def leaf(root, tip, wide, at, tone, green):          # a kite: pointed below and above, widest at `at`
        way = tip - root
        side = np.cross(way, (math.cos(turn), 0, math.sin(turn)))
        side *= wide / np.linalg.norm(side)
        middle = root + way * at
        out = np.float32((way[0] * .8, .75, way[2] * .8))
        for t in ((root, middle + side, middle - side), (tip, middle - side, middle + side)):
            tri.append(t), normal.append(out / np.linalg.norm(out)), shade.append((tone,) * 3), twig.append(green)
    for i in range(20):
        turn, far = i * 2.4, .44 * math.sqrt((i + .5) / 20)  # evenly spread like the seeds of a sunflower
        foot = np.float32((math.cos(turn) * far, 0, math.sin(turn) * far))
        tall = (.66 - .55 * far) * r.uniform(.82, 1.12)
        tip = foot * 1.42 + np.float32((0, tall, 0))
        leaf(foot + (tip - foot) * .22, tip, .085, .5, r.uniform(.82, 1.18), False)
        if i % 2:
            leaf(foot * .8, foot * 1.5 + np.float32((0, tall * .55, 0)), .10, .5, r.uniform(.8, 1.1), True)
    return (np.float32(tri), np.float32(normal), np.float32(shade)), np.array(twig)[:, None]


HEATHER, TWIGS = _heather()
TWIG = (.34, .43, .17)


def _farm():
    brick, beam, thatch = (.68, .27, .19), (.23, .15, .10), (.52, .43, .29)
    parts = [box((0, 1.5, 0), (8, 3, 16), brick)]
    for z in np.linspace(-8, 8, 9):
        parts += [box((x, 1.5, z), (.12, 3, .28), beam) for x in (-4.03, 4.03)]
    parts += [box((x, y, 0), (.12, .24, 16), beam) for x in (-4.03, 4.03) for y in (.2, 1.6, 2.9)]
    parts += [box((x, 1.9, z), (.14, .9, 1.0), (.93, .93, .88)) for x in (-4.05, 4.05) for z in (-5, -1, 3, 7)]
    for z in (-8.03, 8.03):
        parts += [box((x, 1.5, z), (.26, 3, .12), beam) for x in (-3.9, -2, 2, 3.9)] + [box((0, 1.35, z), (2.6, 2.7, .14), (.16, .36, .22))]
    e = np.array([[-5, 2.5, -8.8], [5, 2.5, -8.8], [0, 7.4, -8.2], [-5, 2.5, 8.8], [5, 2.5, 8.8], [0, 7.4, 8.2]], np.float32)
    roof = e[[[0, 3, 5], [0, 5, 2], [1, 2, 5], [1, 5, 4]]]
    gable = e[[[0, 2, 1], [3, 4, 5]]]
    return body(*parts, (roof, thatch), (gable, (.42, .30, .20)),
                *(box((s * .55, 7.7, z), (.16, 1.6, .16), beam) for z in (-8.4, 8.4) for s in (-1, 1)))     # crossed horse heads


def reach(shape):
    """Metres from the middle of a body to its outermost corner on the ground."""
    return float(np.hypot(shape[0][..., 0], shape[0][..., 2]).max())


def _birch(leaf):
    return body(cone((0, 0, 0), .16, .07, 5.2, _bark, 6), box((0, 1.1, 0), (.31, .12, .31), (.2, .2, .2)), box((0, 2.3, 0), (.27, .1, .27), (.2, .2, .2)),
                *(ball(at, size, np.minimum(1, np.float32(leaf) * shine)) for at, size, shine in
                  (((0, 4.9, 0), (1.25, 1.5, 1.25), 1), ((.75, 3.9, .3), (.85, .9, .85), .88), ((-.7, 4.1, -.4), (.9, 1.0, .9), 1.08), ((.1, 6.2, -.1), (.75, .9, .75), 1.18))))


def _pine(green, tip):
    tiers = [cone((0, y, 0), r, 0, t, np.float32(green) * (1 - share) + np.float32(tip) * share, 7) for y, r, t, share in
             ((1.0, 1.55, 2.6, 0), (2.4, 1.25, 2.3, .3), (3.8, .92, 2.0, .6), (5.0, .60, 1.7, 1))]
    return body(cone((0, 0, 0), .20, .14, 1.4, (.45, .31, .20), 5), *tiers)


def _building(kind):
    wood, dark, thatch, stone, white = (.50, .36, .23), (.28, .19, .12), (.58, .48, .32), (.62, .61, .60), (.95, .95, .92)
    if kind == 'fold':                                   # sheepfold: low walls under a big thatched roof
        e = np.array([[-4.4, 1.0, -7], [4.4, 1.0, -7], [0, 5.6, -6], [-4.4, 1.0, 7], [4.4, 1.0, 7], [0, 5.6, 6]], np.float32)
        return body(box((0, .8, 0), (7.4, 1.6, 12.6), wood), box((0, 1.0, 6.35), (2.6, 2.0, .1), dark), box((0, 1.0, -6.35), (2.6, 2.0, .1), dark),
                    (e[[[0, 3, 5], [0, 5, 2], [1, 2, 5], [1, 5, 4]]], thatch), (e[[[0, 2, 1], [3, 4, 5]]], (.44, .34, .22)))
    if kind == 'cabin':                                  # forest hut with a log pile
        e = np.array([[-3.3, 2.4, -3.8], [3.3, 2.4, -3.8], [0, 4.6, -3.8], [-3.3, 2.4, 3.8], [3.3, 2.4, 3.8], [0, 4.6, 3.8]], np.float32)
        logs = [cone((3.2, .3 + .45 * j, -2.6 + .5 * i), .24, .24, .9, (.72, .55, .36), 6, 'x') for j in range(3) for i in range(5 - j)]
        return body(*(box((0, .25 + .5 * i, 0), (5.2 + .12 * (i % 2), .46, 6.4), np.float32(wood) * (1 + .12 * (i % 2))) for i in range(5)), box((0, 1.1, 3.25), (1.1, 2.1, .1), dark),
                    box((-1.7, 1.5, 3.25), (.9, .8, .1), (.98, .86, .45)), (e[[[0, 3, 5], [0, 5, 2], [1, 2, 5], [1, 5, 4]]], (.38, .50, .30)), (e[[[0, 2, 1], [3, 4, 5]]], wood), *logs)
    if kind == 'apiary':                                 # long shelf of skeps under a little roof
        parts = [box((0, 2.75, 0), (2.6, .16, 10.6), thatch), box((0, .55, 0), (1.3, .12, 10), wood), box((0, 1.6, 0), (1.2, .1, 10), wood)]
        parts += [box((x, 1.35, z), (.16, 2.7, .16), dark) for x in (-.8, .8) for z in (-4.9, 0, 4.9)]
        return body(*parts, *(ball((0, y, z), (.44, .46, .44), (.88, .70, .32)) for y in (1.02, 2.06) for z in np.linspace(-4.2, 4.2, 7)))
    if kind == 'mill':                                   # Dutch mill, four sails
        parts = [cone((0, 0, 0), 3.4, 2.1, 7.6, (.78, .42, .30), 9), cone((0, 7.6, 0), 2.3, 0, 1.9, (.30, .26, .24), 9), box((0, 3.6, 2.9), (1.0, 1.4, .4), white), box((0, 1.1, 3.3), (1.3, 2.2, .3), (.20, .40, .28)),
                 cone((0, 8.0, 2.0), .25, .25, .9, dark, 6, 'z')]
        for i in range(4):
            a = i * math.pi / 2 + .5
            s, c = math.sin(a), math.cos(a)
            turn = lambda p: np.stack([p[..., 0] * c + p[..., 1] * s, p[..., 1] * c - p[..., 0] * s, p[..., 2]], -1).astype(np.float32) + np.float32((0, 8.0, 2.8))
            parts += [(turn(box((0, 3.0, 0), (.18, 6.0, .14), dark)[0]), dark), (turn(box((.55, 3.6, 0), (1.0, 4.4, .06), white)[0]), white)]
        return body(*parts)
    if kind == 'tower':                                  # lookout over the moor
        legs = [box((x, 2.6, z), (.26, 5.2, .26), wood) for x in (-1.5, 1.5) for z in (-1.5, 1.5)]
        rails = [box((x, 6.0, 0), (.1, .9, 3.6), dark) for x in (-1.8, 1.8)] + [box((0, 6.0, z), (3.6, .9, .1), dark) for z in (-1.8, 1.8)]
        steps = [box((2.4, .4 + .6 * i, -2.0 + .5 * i), (1.0, .12, .4), (.68, .54, .38)) for i in range(8)]
        return body(*legs, box((0, 5.3, 0), (4.0, .22, 4.0), (.66, .52, .36)), *rails, *(box((x, 7.0, z), (.14, 2.2, .14), dark) for x in (-1.6, 1.6) for z in (-1.6, 1.6)),
                    cone((0, 8.0, 0), 3.0, 0, 1.6, thatch, 4), *steps)
    if kind == 'dolmen':                                 # megalithic grave
        stones = [ball((x, .9, z), (.75, 1.15, .7), np.float32(stone) * k) for x, z, k in ((-1.5, -2.6, 1), (1.5, -2.5, .92), (-1.5, 0, .9), (1.5, .1, 1.05), (-1.4, 2.6, 1.04), (1.5, 2.7, .95))]
        return body(*stones, ball((0, 2.2, -1.6), (2.4, .62, 1.7), (.70, .69, .67)), ball((0, 2.25, 1.6), (2.3, .66, 1.8), (.64, .64, .63)), ball((3.6, .4, 3.2), (.8, .6, .7), stone), ball((-3.4, .4, -3.6), (.9, .7, .8), stone))
    # summit: a stone cairn with the marker of the highest point and warm lanterns
    ring = [ball((2.9 * math.sin(a), .4, 2.9 * math.cos(a)), (.55, .5, .55), np.float32(stone) * (.9 + .05 * (i % 4))) for i, a in enumerate(np.arange(9) * 2 * math.pi / 9)]
    return body(cone((0, 0, 0), 2.6, 1.5, 1.4, stone, 8), cone((0, 1.4, 0), 1.7, .9, 1.3, (.70, .69, .72), 7), cone((0, 2.7, 0), .12, .10, 4.2, wood, 5), box((.95, 6.2, 0), (1.8, 1.1, .08), (.95, .30, .34)),
                box((.95, 6.2, 0), (1.82, .36, .1), white), *ring, *(ball((1.6 * s, 1.75, 1.6 * c), .28, (1.6, 1.25, .6)) for s, c in ((1, 1), (-1, 1), (1, -1), (-1, -1))))


def _snowed(shape, cover=.45):
    """The same body with snow on everything that looks upwards."""
    tri, normal, colour = shape
    return tri, normal, np.where((normal[:, 1] > cover)[:, None], np.float32((.95, .97, 1.0)), colour * .85 + .08)


SHAPES = {'birch': (BIRCH, 1.8), 'juniper': (JUNIPER, 1.0), 'boulder': (BOULDER, 1.3), 'skep': (SKEP, .8)}
for _name, _shape in (
        ('goldbirch', _birch((.93, .66, .14))), ('pine', _pine((.17, .34, .20), (.30, .50, .26))), ('snowpine', _snowed(_pine((.20, .36, .30), (.86, .92, .98)), .2)),
        ('snowball', _snowed(JUNIPER, .05)), ('bale', body(cone((-.7, .85, 0), .85, .85, 1.4, (.88, .74, .36), 10, 'x'), cone((-.72, .85, 0), .55, .55, -.02, (.74, .58, .26), 10, 'x'), cone((.72, .85, 0), .55, .55, .02, (.74, .58, .26), 10, 'x'))),
        ('post', body(box((0, .55, 0), (.18, 1.1, .18), (.62, .48, .34)), box((0, 1.0, 0), (.24, .12, .24), (.95, .95, .92)))),
        ('lantern', body(cone((0, 0, 0), .07, .06, 1.5, (.24, .20, .30), 5), ball((0, 1.75, 0), .30, (1.9, 1.45, .62)), cone((0, 1.98, 0), .30, 0, .25, (.24, .20, .30), 6))),
        ('hive', body(box((0, .2, 0), (.9, .4, .7), (.50, .38, .26)), box((0, .72, 0), (.85, .64, .75), (.36, .62, .86)), box((0, 1.3, 0), (.85, .5, .75), (.96, .80, .30)), box((0, 1.6, 0), (1.0, .1, .9), (.92, .92, .90))))):
    SHAPES[_name] = _shape, reach(_shape)
SHADE = {'birch': 1.7, 'juniper': 1.0, 'boulder': 1.2, 'skep': .6, 'goldbirch': 1.7, 'pine': 1.6, 'snowpine': 1.6, 'bale': 1.1, 'post': .3, 'lantern': .3, 'hive': .7}
YARD = {'farm': (8.5, 13), 'snowfarm': (8.5, 13), 'fold': (7, 10), 'cabin': (6, 7), 'apiary': (4, 8), 'mill': (6.5, 6.5), 'tower': (4, 4)}
LANDMARKS = {kind: (_building(kind),) for kind in ('fold', 'cabin', 'apiary', 'mill', 'tower', 'dolmen', 'summit')}
LANDMARKS = {kind: (shape, reach(shape)) for kind, (shape,) in LANDMARKS.items()}
LANDMARKS['farm'], LANDMARKS['snowfarm'] = (_farm(), 10.3), (_snowed(_farm(), .3), 10.3)
PODIUM = body(*(box((side, up / 2, 0), (2.5, up, 3.4), colour) for side, up, colour in zip(PODIUM_SIDE, PODIUM_UP[:3], ((1, .82, .25), (.80, .84, .90), (.85, .56, .32)))),
              *(box((side, up / 2, 1.72), (.9, up * .7, .06), (.98, .98, .96)) for side, up in zip(PODIUM_SIDE, PODIUM_UP[:3])))
_gold, _shine = (1.0, .76, .16), (1.0, .92, .50)
TROPHY = body(box((0, .1, 0), (.8, .2, .8), (.34, .20, .36)), box((0, .28, 0), (.6, .16, .6), (.46, .28, .48)), cone((0, .36, 0), .22, .08, .35, _gold, 8), cone((0, .7, 0), .14, .62, .75, _gold, 10),
              cone((0, 1.45, 0), .66, .66, .08, _shine, 10), *(box((s * x, y, 0), size, _gold) for s in (-1, 1) for x, y, size in ((.78, 1.32, (.34, .08, .1)), (.92, 1.12, (.08, .42, .1)), (.68, .92, (.5, .08, .1)))),
              ball((0, 1.72, 0), (.24, .30, .24), _shine))


def _ramp(wide, number):
    """One board of a ramp, rising forward."""
    w, d, up = wide * .49, RAMP / 2, 1.0
    p = np.array([[-w, .02, -d], [w, .02, -d], [w, up, d], [-w, up, d], [-w, 0, d], [w, 0, d]], np.float32)
    wood = (.93, .62, .16) if number % 2 else (.96, .94, .90)
    return body((p[[[0, 1, 2], [0, 2, 3]]], wood), (p[[[3, 2, 5], [3, 5, 4], [0, 3, 4], [1, 5, 2]]], (.40, .28, .18)))


def _start():
    """The goal in small pieces, metres right of the middle and body: a wide one would flip over when the camera turns past it."""
    wood = (.45, .30, .17)
    pieces = [(x, body(cone((0, 0, 0), .18, .16, 5.2, wood, 6))) for x in (-7.3, 7.3)]
    for i in range(24):
        white, black = ((.95, .93, .86), (.13, .13, .13)) if i % 2 else ((.13, .13, .13), (.95, .93, .86))
        pieces.append((-6.9 + i * .6, body(box((0, 4.4, 0), (.6, .6, .2), white), box((0, 5.0, 0), (.6, .6, .2), black))))
    return pieces


def _noise(rng, cells, size, wraps=False, strip=False):
    """Smooth random values 0..1 on a square, optionally without a seam; strip gives a function for some rows."""
    grid = rng.uniform(size=(cells + 1, cells + 1)).astype(np.float32)
    if wraps:
        grid[-1], grid[:, -1] = grid[0], grid[:, 0]
    f = np.arange(size, dtype=np.float32) * cells / size
    i = f.astype(int)
    t = (f - i) ** 2 * (3 - 2 * (f - i))
    rows = grid[:, i] * (1 - t) + grid[:, i + 1] * t
    part = lambda k: rows[i[k]] * (1 - t[k])[:, None] + rows[i[k] + 1] * t[k][:, None]
    return part if strip else part(slice(None))


def land(number, size=MAP):
    """The painted ground: plants, grass, the course, shadows. Row 0 is the south edge."""
    course, look = COURSES[number], THEMES[number]
    coarse = 261
    g = np.linspace(-SIZE / 2, SIZE / 2, coarse, dtype=np.float32)
    points = np.array(course.points, np.float32)
    away = np.empty((coarse, coarse), np.float32)
    for i, z in enumerate(g):
        away[i] = np.sqrt(((g[:, None] - points[None, :, 0]) ** 2 + (z - points[None, :, 1]) ** 2).min(1))
    f = (np.arange(size, dtype=np.float32) + .5) / size * (coarse - 1)
    i = np.minimum(f.astype(int), coarse - 2)
    t = f - i
    across = away[:, i] * (1 - t) + away[:, i + 1] * t
    rng = np.random.RandomState(4)
    noises = [_noise(rng, cells, size, strip=True) for cells in (13, 90, 400)]
    rgba = np.full((size, size, 4), 255, np.uint8)
    east = (np.arange(size, dtype=np.float32) + .5) / size * SIZE - SIZE / 2
    north = east[:, None]
    for a in range(0, size, 64):                                                              # strips fit into the processor's cache
        part = slice(a, a + 64)
        d = across[i[part]] * (1 - t[part])[:, None] + across[i[part] + 1] * t[part][:, None]
        big, small, fine = (n(part) for n in noises)
        out = [np.full(d.shape, v, np.float32) for v in look['ground']]
        def blend(colour, share):
            for k in range(3):
                out[k] += (colour[k] - out[k]) * share
        blend(look['bloom'], np.clip(small * 1.6 - .5, 0, 1) * .8)
        blend(look['grass'], np.clip(big * 3.2 - look['much_grass'] + fine * .5, 0, 1))                   # grass between
        blend(look['dark'], np.clip(.55 - fine * 1.3, 0, 1) * .7)
        if 'ridges' in look:                                                                  # potato rows; they turn at field borders
            turned = (np.floor(east / 43 + 9.3) + np.floor(north[part] / 52 + 7.1)) % 2
            wave = np.where(turned, np.sin(east * 3.1), np.sin(north[part] * 3.1))
            blend(look['ridges'], np.clip(wave * 1.4 - .1 + (fine - .5) * .8, 0, 1) * .9)
        if 'pools' in look:
            wet = np.clip((np.minimum(big, 1) * .75 + small * .25 - .56) * 16, 0, 1) * np.clip((d - course.half_width - 2.6) / 1.2, 0, 1)
            blend(look['grass'], np.clip(wet * 2, 0, 1) * .6)
            blend(look['pools'], np.clip(wet * 2 - 1, 0, 1))
            blend((.80, .87, .88), np.clip(wet * 2 - 1, 0, 1) * np.clip(small * 2.2 - 1.25, 0, 1) * .55)      # the sky in the water
        ragged = d + (small - .5) * 1.5 + (fine - .5) * .9
        blend(look['verge'], np.clip((course.half_width + 2.4 - ragged) / .7, 0, 1))        # verge
        sand = np.clip((course.half_width + .25 - d - (fine - .5) * .5) / .3, 0, 1)
        blend(look['road'], sand)
        blend(look['track'], sand * np.clip(1 - np.abs(np.abs(d) - 1.9), 0, 1) * (.45 + .5 * small))   # wheel tracks
        blend(look['pale'], sand * np.clip(small * 2 - 1.2, 0, 1))
        for k in range(3):
            rgba[part, :, k] = np.clip(out[k] * 255, 0, 255)
    def patch(x, z, reach):
        a, b = (int((v / SIZE + .5) * size) for v in (x, z))
        r = int(reach / SIZE * size) + 1
        ys, xs = slice(max(0, b - r), min(size, b + r)), slice(max(0, a - r), min(size, a + r))
        px = (np.arange(size, dtype=np.float32)[xs] + .5) / size * SIZE - SIZE / 2 - x
        pz = (np.arange(size, dtype=np.float32)[ys] + .5) / size * SIZE - SIZE / 2 - z
        return ys, xs, px[None], pz[:, None]
    def along_course(first, last, steps, across):
        """Picture rows and columns of points between two places on the course."""
        at = [course.place(q) for q in np.linspace(first, last, steps)]
        x, z = (np.array([[p[k] + side * f(p[2]) for side in across] for p in at]) for k, f in ((0, math.cos), (1, lambda h: -math.sin(h))))
        return tuple(np.clip(((v / SIZE + .5) * size).astype(int), 0, size - 1) for v in (z, x))
    if look.get('planks'):
        n, across = int(course.length / .75), np.linspace(-course.half_width - .1, course.half_width + .1, int(course.half_width * 2.2 * size / SIZE) + 2)
        gaps = along_course(0, course.length * (1 - 1 / n), n, across)
        rgba[(*gaps, slice(3))] = rgba[(*gaps, slice(3))] * .62
    for s, side, r in course.puddles:
        x, z, _ = course.place(s, side)
        ys, xs, px, pz = patch(x, z, r * 1.4)
        round_ = np.sqrt(px ** 2 + pz ** 2) / r + .10 * np.sin(np.arctan2(pz, px) * 5 + s)
        for reach, colour, share in ((1.18, look['dark'], .55), (1.0, look['puddle'], 1), (.5, (.72, .80, .84), .5)):
            wet = (np.clip((reach - round_) * 7, 0, 1) * share)[..., None]
            rgba[ys, xs, :3] = rgba[ys, xs, :3] * (1 - wet) + np.float32(colour) * 255 * wet
    for s in course.ramps:                                                                    # the water behind a ramp, from verge to verge
        x, z, h = course.place(s + RAMP + GAP / 2)
        wide = course.half_width + 1.2
        ys, xs, px, pz = patch(x, z, wide + GAP)
        across, along = px * math.cos(h) - pz * math.sin(h), px * math.sin(h) + pz * math.cos(h)
        bank = np.minimum(wide - np.abs(across), GAP / 2 - np.abs(along) + .25 * np.sin(across * 2.3 + s))
        for inside, colour in ((.5, look['dark']), (0, (.26, .50, .66)), (-1.3, (.42, .66, .78))):
            wet = np.clip((bank + inside) * 5, 0, 1)[..., None]
            rgba[ys, xs, :3] = rgba[ys, xs, :3] * (1 - wet) + np.float32(colour) * 255 * wet
    for s, side in course.pads:                                                               # boost strips: honey arrows
        x, z, h = course.place(s, side)
        ys, xs, px, pz = patch(x, z, 4)
        across, along = px * math.cos(h) - pz * math.sin(h), px * math.sin(h) + pz * math.cos(h)
        inside = (np.abs(across) < 1.7) & (np.abs(along) < 2.4)
        arrow = np.floor((along + np.abs(across) * .9) / .8) % 2
        paint = np.where(arrow[..., None] > 0, np.float32((255, 176, 20)), np.float32((150, 62, 150)))
        rgba[ys, xs, :3] = np.where(inside[..., None], paint, rgba[ys, xs, :3])
    for kind, x, z, scale in course.scenery:                                                  # shadows away from the sun
        r = SHADE.get(kind, 1.0) * scale
        ys, xs, px, pz = patch(x + r * .6, z - r * .6, r * 1.5)
        dark = 1 - .5 * np.clip((1 - np.sqrt(px ** 2 + pz ** 2) / r) * 3, 0, 1)
        rgba[ys, xs, :3] = rgba[ys, xs, :3] * dark[..., None]
    kind, x, z, h = course.landmark
    ys, xs, px, pz = patch(x, z, 17)
    a, b = np.abs(px * math.cos(h) - pz * math.sin(h)), np.abs(px * math.sin(h) + pz * math.cos(h))
    wide, deep = YARD.get(kind, (0, 0))
    yard = np.clip(np.minimum(wide - a, deep - b) / 2, 0, 1)
    colour = (184, 158, 117) if not number else np.float32(look['track']) * 255
    rgba[ys, xs, :3] = rgba[ys, xs, :3] * (1 - yard[..., None]) + np.float32(colour) * yard[..., None]
    x, z, h = course.place(0)
    ys, xs, px, pz = patch(x, z, 9)
    across, along = px * math.cos(h) - pz * math.sin(h), px * math.sin(h) + pz * math.cos(h)
    line = (np.abs(along) < .9) & (np.abs(across) < course.half_width)
    white = (np.floor(across / .6) + np.floor(along / .6)) % 2
    rgba[ys, xs, :3] = np.where(line[..., None], (30 + 210 * white)[..., None], rgba[ys, xs, :3])
    return rgba


def grain(size=256):
    rng = np.random.RandomState(9)
    fine = .5 * _noise(rng, 64, size, True) + .3 * _noise(rng, 128, size, True) + .2 * rng.uniform(size=(size, size))
    soft = .6 * _noise(rng, 16, size, True) + .4 * _noise(rng, 40, size, True)
    rgba = np.full((size, size, 4), 255, np.uint8)
    rgba[..., 0], rgba[..., 1] = np.clip((fine - .5) * 340 + 128, 0, 255), np.clip((soft - .5) * 300 + 128, 0, 255)
    return rgba


def sky(number, width=2048, height=256):
    """The sky all around, with a distant edge of the forest. Row 0 is the horizon."""
    look = THEMES[number]
    rng = np.random.RandomState(12)
    up = np.linspace(0, 1, height, dtype=np.float32)[:, None]
    out = np.stack([np.broadcast_to(a + (b - a) * up ** .7, (height, width)) for a, b in zip(*look['sky'])], 2).copy()
    if 'stars' in look:
        r = np.random.RandomState(5)
        y, x, shine = r.randint(40, height, look['stars']), r.randint(0, width, look['stars']), r.uniform(.3, 1, look['stars'])
        out[y, x] += (1 - out[y, x]) * shine[:, None]
    if 'sun' in look:                                    # or the moon: direction, height, radius in degrees, colour
        az, high, radius, colour = look['sun']
        x, y = (np.arange(width) / width * 360 - az + 180) % 360 - 180, (up[:, 0] - high) * 25.2
        away = np.hypot(x[None], y[:, None])[..., None]
        out += (np.float32(colour) - out) * np.maximum(np.clip((radius - away) * 4, 0, 1), .5 * np.exp(-np.maximum(away - radius, 0) / 6))
    clouds = sum(_noise(rng, n, width, True)[(np.arange(height) * 3) % width] * s for n, s in ((9, .5), (22, .28), (60, .14), (140, .08)))
    cover = np.clip((clouds - look['clouds']) * 5, 0, 1) * np.clip(up * 5, 0, 1)
    out += (np.array(look['cloud'], np.float32) - out) * (cover * .92)[..., None]
    out -= (np.clip((clouds - look['clouds'] - .10) * 4, 0, 1) * np.clip(up * 5, 0, 1) * .10)[..., None]
    a = np.arange(width) / width * 2 * math.pi
    for tall, tint, seed in ((.085, look['forest'][0], 1), (.052, look['forest'][1], 2)):
        r = np.random.RandomState(seed)
        edge = sum(np.sin(k * a + r.uniform(0, 6.28)) / k ** .55 for k in r.randint(3, 160, 26))
        edge = tall * (1 + .12 * edge)
        forest = np.clip((edge[None] - up) * height, 0, 1)[..., None]
        out += (np.array(tint, np.float32) - out) * forest
    rgba = np.full((height, width, 4), 255, np.uint8)
    rgba[..., :3] = np.clip(out * 255, 0, 255)
    return rgba


FIELD = 26.0


def scenery(number):
    """Everything that never moves: triangles sorted by field, and x, z, reach, first, count of every field."""
    r, course, look = np.random.RandomState(21 + number), COURSES[number], THEMES[number]
    out = [placed(SHAPES[k][0], x, z, course.place(30)[2] - math.pi / 2 if k == 'skep' else r.uniform(0, 6.28), size,
                  tint=None if k in ('skep', 'lantern', 'hive') else r.uniform(.85, 1.12), radius=SHAPES[k][1]) for k, x, z, size in course.scenery]
    kind, x, z, h = course.landmark
    out.append(placed(LANDMARKS[kind][0], x, z, h, radius=LANDMARKS[kind][1]))
    for side, piece in _start():
        x, z, h = course.place(1.5, side * course.half_width / 5.5)
        out.append(placed(piece, x, z, h, radius=.6))
    for s in course.ramps:                               # planks side by side: small pieces never flip over at the camera
        for i in range(9):
            wide = 2 * course.half_width / 9
            x, z, h = course.place(s + RAMP / 2, (i - 4) * wide)
            out.append(placed(_ramp(wide, i), x, z, h, radius=1.8))
    tall, count, many = len(out), 0, look['many']
    points, (_, lx, lz, _) = np.array(course.points), course.landmark
    while count < many:
        s, side = r.uniform(0, course.length, 400), r.choice((-1, 1), 400) * (course.half_width + 1.6 + r.exponential(4, 400))
        at = np.array([course.place(a, b)[:2] for a, b in zip(s, side)])
        room = np.sqrt(((at[:, None] - points[None]) ** 2).sum(2).min(1))
        for x, z in at[(room > course.half_width + 1.4) & (np.hypot(at[:, 0] - lx, at[:, 1] - lz) > 13)][:many - count]:
            out.append(placed(HEATHER, x, z, r.uniform(0, 6.28), r.uniform(.6, 1.5), tint=np.where(TWIGS, TWIG, look['plants'][r.randint(5)]).astype(np.float32) * r.uniform(.85, 1.1), radius=.75))
            count += 1
    fields = {}
    for i, thing in enumerate(out):
        x, z = thing[0, 3:5]
        fields.setdefault((i >= tall, int(x // FIELD), int(z // FIELD)), []).append(thing)
    order, table, first = sorted(fields), [], 0
    for key in order:
        size = sum(len(t) for t in fields[key])
        table.append(((key[1] + .5) * FIELD, (key[2] + .5) * FIELD, 85 if key[0] else 190, first, size))
        first += size
    return np.concatenate([t for key in order for t in fields[key]]), np.array(table, np.float32)




def _disc():
    a = np.linspace(0, 2 * math.pi, 13)
    ring = np.stack([np.cos(a) * .63, np.zeros(13), np.sin(a)], 1)
    return body((np.stack([np.zeros((12, 3)), ring[:-1], ring[1:]], 1).astype(np.float32), (0, 0, 0)))


_red, _tyre, _straw = (.86, .20, .14), (.12, .12, .13), (.90, .76, .38)
TRACTOR = body(box((0, 1.05, .75), (.95, .75, 1.9), _red), box((0, 1.5, -.75), (1.3, .5, 1.2), _red), box((0, 2.75, -.75), (1.5, .12, 1.5), (.95, .93, .88)),
               *(box((x, 2.2, z), (.09, 1.1, .09), _tyre) for x in (-.62, .62) for z in (-1.35, -.15)), cone((.3, 1.4, 1.2), .07, .07, 1.0, _tyre, 5),
               *(cone((x - .2, .95, -.85), .95, .95, .4, _tyre, 11, 'x') for x in (-.95, .95)), *(cone((x + (.21 if x > 0 else -.21), .95, -.85), .5, .001, .01 if x > 0 else -.01, (.95, .80, .25), 8, 'x') for x in (-.95, .95)),
               *(cone((x - .13, .5, 1.25), .5, .5, .26, _tyre, 9, 'x') for x in (-.72, .72)), ball((0, 2.0, -.75), (.28, .42, .26), (.25, .42, .70)), ball((0, 2.45, -.72), .2, (.93, .72, .56)))
ROLLER = body(cone((-.8, 1.05, 0), 1.05, 1.05, 1.6, _straw, 11, 'x'), *(cone((x, 1.05, 0), r, r, way, (.76, .60, .28), 9, 'x') for x, way in ((-.82, -.02), (.82, .02)) for r in (.7,)), box((0, 1.05, 1.03), (1.62, .3, .08), (.70, .54, .24)), box((0, 1.05, -1.03), (1.62, .3, .08), (.70, .54, .24)))
ROCK = body(ball((0, 1.1, 0), (1.15, 1.1, 1.1), (.60, .58, .57)), ball((.35, 1.5, .3), (.75, .65, .7), (.70, .68, .66)), ball((-.4, .8, -.3), (.8, .7, .75), (.52, .50, .50)))
SNOWBALL = body(ball((0, 1.25, 0), 1.3, (.93, .96, 1.0)), ball((.3, 1.55, .25), .95, (1.0, 1.0, 1.0)), ball((-.35, 1.0, -.25), .98, (.84, .90, 1.0)))
LOG = body(cone((0, .55, -2.3), .55, .50, 4.6, (.48, .33, .21), 9, 'z'), cone((0, .55, -2.32), .44, .44, -.02, (.86, .68, .44), 9, 'z'), cone((0, .55, 2.32), .42, .42, .02, (.86, .68, .44), 9, 'z'), cone((.3, .8, .6), .12, .08, .5, (.40, .27, .17), 5))
SWARM = body(*(ball((math.sin(i * 2.4) * (.35 + .07 * i), 1.0 + .16 * (i * 5 % 9), math.cos(i * 2.4) * (.35 + .07 * i)), (.13, .11, .17), (1, .80, .10) if i % 3 else (.12, .10, .08)) for i in range(12)))
WHIRL = body(*(ball((math.sin(i * 1.9) * (.25 + .085 * i), .2 + .26 * i, math.cos(i * 1.9) * (.25 + .085 * i)), (.24, .09, .20), ((.95, .62, .14), (.86, .36, .12), (.98, .80, .26))[i % 3]) for i in range(15)))
HAZARDS = {'tractor': TRACTOR, 'roller': ROLLER, 'rock': ROCK, 'snowball': SNOWBALL, 'log': LOG, 'swarm': SWARM, 'whirl': WHIRL}

# Kind: meshes (several mean: copy n has its own mesh) and the radius that holds one.
MOVERS = {'shadow': ([_disc()], 1.0), 'kart': (KART, 1.8), 'sheep': ([SHEEP], 1.0), 'coin': ([COIN], .6), 'crate': ([CRATE], 1.0),
          'potato': ([POTATO], .7), 'dung': ([DUNG], .8), 'flame': ([FLAME], 2.6), 'lamp': ([LAMP], 1.3), 'spark': ([PUFF], .5), 'dust': ([PUFF], .3),
          'podium': ([PODIUM], reach(PODIUM)), 'trophy': ([TROPHY], 1.0),
          **{kind: ([shape], reach(shape)) for kind, shape in HAZARDS.items()}}
BLENDED = ('shadow', 'dust')


def copies(meshes):
    """All copies of a kind in one list; rows of position, normal, colour with the number of the copy."""
    count = len(meshes) if len(meshes) > 1 else COPIES
    out = []
    for n in range(count):
        tri, normal, colour = meshes[n % len(meshes)]
        rows = np.empty((len(tri), 3, 10), np.float32)
        rows[..., :3], rows[..., 3:6], rows[..., 6:9], rows[..., 9] = tri, normal[:, None], colour[:, None], n
        out.append(rows.reshape(-1, 10))
    return np.concatenate(out), [len(o) for o in out]


class Plates:
    """Flat displays on one wall."""
    def __init__(self):
        self.parts = []

    def quads(self, corners, colour):
        """corners (n, 4, 2) around each quad."""
        corners = np.asarray(corners, np.float32).reshape(-1, 4, 2)
        out = np.zeros((len(corners), 6, 10), np.float32)
        out[..., :2] = corners[:, [0, 1, 2, 0, 2, 3]]
        out[..., 6:] = np.broadcast_to(np.float32(colour), (len(corners), 4))[:, None]
        self.parts.append(out.reshape(-1, 10))

    def bar(self, x, y, wide, high, colour):
        self.quads([[[x, y], [x + wide, y], [x + wide, y + high], [x, y + high]]], colour)

    def disc(self, x, y, rx, ry, colour, sides=14):
        a = np.linspace(0, 2 * math.pi, sides + 1)
        p = np.stack([x + np.cos(a) * rx, y + np.sin(a) * ry], 1)
        self.quads(np.stack([np.broadcast_to([x, y], (sides, 2)), p[:-1], p[1:], p[1:]], 1), colour)

    def panel(self, x, y, wide, high, colour=(.05, .06, .10, .58)):
        e = min(.012, high / 3)
        self.bar(x, y + e, wide, high - 2 * e, colour)
        self.bar(x + e, y, wide - 2 * e, e, colour)
        self.bar(x + e, y + high - e, wide - 2 * e, e, colour)

    def text(self, string, x, y, high, colour, centred=True, back=True):
        dot = high / 7
        wide = (len(string) * 6 - 1) * dot
        left = x - wide / 2 if centred else x
        if back:
            self.panel(left - dot * 3, y - high / 2 - dot * 2.2, wide + dot * 6, high + dot * 4.4)
        quads = []
        for i, char in enumerate(string):
            for col, bits in enumerate(FONT.get(char, FONT[' '])):
                row = 0
                while row < 7:
                    if bits >> row & 1:
                        end = row
                        while end < 7 and bits >> end & 1:
                            end += 1
                        a, b = left + (i * 6 + col) * dot, y + high / 2 - row * dot
                        quads.append([[a, b], [a + dot * 1.02, b], [a + dot * 1.02, b - (end - row) * dot], [a, b - (end - row) * dot]])
                        row = end
                    else:
                        row += 1
        if quads:
            self.quads(quads, (*colour, 1))

    def data(self):
        return np.concatenate(self.parts) if self.parts else np.empty((0, 10), np.float32)


MAP_SIZE, MAP_AT = .135, (-.60, -.155)


def _map_point(x, z):
    return MAP_AT[0] + x / 100 * MAP_SIZE / 1.35, MAP_AT[1] + z / 100 * MAP_SIZE / 1.35


_MADE = {}


def made(what, *how):
    """Things that are the same on every course: make them once, keep them for the next race."""
    if (what, how) not in _MADE:
        _MADE[what, how] = what(*how)
    return _MADE[what, how]


# ---- courses ready to load -------------------------------------------------
def _shelf():
    """The folder for painted courses. Its name changes with the code that paints them, not with the code that moves the karts."""
    if 'shelf' not in _MADE:
        code = b''.join((Path(__file__).resolve().parents[1] / f).read_bytes() for f in ('shared/heide_track.py', 'render-node/heide_themes.py', 'render-node/heide_scene.py'))
        code = code.split(b'\nclass HeideScene(')[0]                     # this file is the last one: drop how a frame is drawn
        name = 'heide-' + hashlib.sha256(code).hexdigest()[:12]
        for base in (os.environ.get('IMMERSIVE_CACHE_DIR'), '/var/cache/immersive', tempfile.gettempdir()):
            try:
                folder = Path(base or '') / name
                if base:
                    folder.mkdir(parents=True, exist_ok=True)
                    if os.access(folder, os.W_OK):
                        _MADE['shelf'] = folder
                        break
            except OSError:
                pass
    return _MADE['shelf']


def ready(number, size=MAP):
    """Ground, sky, bodies and their fields of one course: from the shelf, or made now and put there."""
    path = _shelf() / f'{number}-{size}.npz'
    try:
        with np.load(path) as f:
            return [f[k] for k in ('land', 'sky', 'rows', 'fields')]
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f'[game] {path.name} unreadable, painting it again: {exc}')
    parts = [land(number, size), sky(number), *scenery(number)]
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.part', delete=False) as f:
            np.savez(f, **dict(zip(('land', 'sky', 'rows', 'fields'), parts)))
        os.replace(f.name, path)
    except OSError as exc:
        print(f'[game] course not kept: {exc}')
    return parts


def start_painter():
    """Paint the missing courses on another processor core while the game already runs."""
    if all((_shelf() / f'{c.number}-{MAP}.npz').exists() for c in COURSES) or 'painter' in _MADE and _MADE['painter'].poll() is None:
        return
    _MADE['painter'] = subprocess.Popen([sys.executable, str(Path(__file__).resolve())])


def paint_all():
    os.nice(19)
    for old in _shelf().parent.glob('heide-*'):          # painted by an earlier version
        if old != _shelf():
            for f in old.glob('*.npz'):
                f.unlink()
            if not any(old.iterdir()):
                old.rmdir()
    for course in COURSES:
        if not (_shelf() / f'{course.number}-{MAP}.npz').exists():
            ready(course.number)


class HeideScene(GameScene):
    def __init__(self, stage, region, width=WIDTH, height=HEIGHT, map_size=MAP):
        self.stage, self.gl = stage, stage.gl
        self.size = width, height
        self.left, self.span = region['x'] * 360, region['w'] * 360
        self.top, self.height = (.5 - region['y']) * 180, region['h'] * 180
        self.stills, self.map_size, self.course = {}, map_size, None
        self.helper, self.coming = ThreadPoolExecutor(1), {}
        gl = self.gl
        self.programs = {}
        for name, vertex, fragment in (('ground', GROUND_VERTEX, GROUND), ('sky', SKY_VERTEX, SKY), ('things', THING_VERTEX, PAINT), ('movers', MOVER_VERTEX, PAINT), ('plates', PLATE_VERTEX, PAINT)):
            program = self.stage._link(vertex, fragment)
            self.programs[name] = program, {n: gl.glGetUniformLocation(program, n) for n in
                                            ('u_view', 'u_wall', 'u_camera', 'u_up', 'u_map', 'u_grain', 'u_sky', 'u_at', 'u_turn', 'u_tint', 'u_radius', 'u_edge', 'u_fog', 'u_mist', 'u_light')}
        self.sharp = self._extension('texture_filter_anisotropic')
        self.textures = [None, self._picture(made(grain), True), None]
        self.still, self.moving = gl.glGenBuffers(2)
        self._enter(0)
        self.movers = {}
        for kind, (meshes, radius) in MOVERS.items():
            rows, lengths = copies(meshes)
            buffer = gl.glGenBuffers(1)
            self._load(buffer, rows, gl.GL_STATIC_DRAW)
            self.movers[kind] = buffer, [0, *np.cumsum(lengths).tolist()], radius
        self.square = gl.glGenBuffers(1)
        x, y = np.meshgrid(np.linspace(-1, 1, 41), np.linspace(0, 1, 13))
        knots = np.stack([x, y], 2)
        cells = np.stack([knots[:-1, :-1], knots[:-1, 1:], knots[1:, 1:], knots[:-1, :-1], knots[1:, 1:], knots[1:, :-1]], 2).reshape(-1, 2)
        net = np.zeros((len(cells), 10), np.float32)
        net[:, :2] = cells
        self.knots = len(net)
        self._load(self.square, net, gl.GL_STATIC_DRAW)
        self._init_target(width, height)

    # ---- courses -----------------------------------------------------------
    def _enter(self, number):
        """Put the pictures and bodies of this course onto the graphics chip."""
        gl, coming = self.gl, self.coming.pop(number, None)
        ground, air, rows, self.fields = coming.result() if coming else ready(number, self.map_size)
        old = [self.textures[i] for i in (0, 2) if self.textures[i]]
        if old:
            gl.glDeleteTextures(len(old), old)
        self.textures[0], self.textures[2] = self._picture(ground, False), self._picture(air, None)
        self._load(self.still, rows, gl.GL_STATIC_DRAW)
        self.course, self.look = COURSES[number], THEMES[number]
        self.coin_places = [self.course.place(*c) for c in self.course.coins]
        self.box_places = [self.course.place(*b) for b in self.course.boxes]
        self.stills.clear()

    def _follow(self):
        """Change to the course of the game, and fetch the next one in the background."""
        now, later = self.state.get('course', 0), self.state.get('next')
        if now != self.course.number:
            self._enter(now)
        if later is not None and later != now and later not in self.coming:
            self.coming = {later: self.helper.submit(ready, later, self.map_size)}

    @staticmethod
    def _extension(name):
        # PyOpenGL cuts the string's address short on some 64-bit systems; ask the library itself.
        from ctypes.util import find_library
        ask = ctypes.CDLL(find_library('GLESv2') or 'libGLESv2.so.2').glGetString
        ask.restype, ask.argtypes = ctypes.c_char_p, [ctypes.c_uint]
        return name.encode() in (ask(0x1F03) or b'')

    def _picture(self, rgba, tiled):
        gl, (h, w) = self.gl, rgba.shape[:2]
        texture = self._texture(rgba.tobytes(), w, h)
        if tiled is not None:
            gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_LINEAR)
            if self.sharp:
                gl.glTexParameteri(gl.GL_TEXTURE_2D, 0x84FE, 2)      # keeps the course sharp far ahead
        if tiled is not False:
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_REPEAT)
        if tiled:
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_REPEAT)
        return texture

    def _load(self, buffer, data, use):
        gl = self.gl
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, data.nbytes, data, use)

    # ---- what moves ------------------------------------------------------
    def walls(self):
        """Walls this projector reaches: number in the state, middle in its own directions, half width."""
        middle, out = self.left + self.span / 2, []
        for centre, half in self.state['walls']:
            at = middle + (centre - middle + 180) % 360 - 180
            # A wall that is only touched would cost a whole second picture for a strip nobody sees.
            if abs(at - middle) < self.span / 2 + half - SLIVER:
                out.append((centre, at, half))
        return out

    def cameras(self, ahead):
        """For each wall the kart it follows and the camera behind it."""
        s, out = self.state, {}
        for number, k in enumerate(s['karts']):
            wall, x, z, h, v, rate, cam = k[:7]
            turned = cam + 4.5 * ((h - cam + math.pi) % (2 * math.pi) - math.pi) * ahead
            back, up = CAMERA_BACK, (CAMERA_UP, ZOOM - WIDER * k[19])      # speed widens the view
            if s['phase'] == 'podium':                   # everybody looks at the winner, each wall from its own side
                (x, z, h), v = self.course.place(PODIUM_AT), 0
                turned, back = h + math.pi + math.radians(wall) / 4 + .22 * (s['s'] + ahead), 12.5
                up = 4.3, ZOOM
            elif s['phase'] in ('wait', 'intro', 'result', 'standings', 'name', 'board'):
                turned, back = turned + .22 * (s['s'] + ahead), 8.5
            x, z = x + math.sin(h) * v * ahead, z + math.cos(h) * v * ahead
            out[wall] = number, x - math.sin(turned) * back, z - math.cos(turned) * back, turned, up
        return out

    def _camera_of(self, centre, cameras):
        return min(cameras.items(), key=lambda c: abs((c[0] - centre + 180) % 360 - 180))

    @staticmethod
    def rattle(number, x, z, v, gas, now):
        """Height and roll from the engine and the ground. The bumps lie on the course, so speed makes them quicker; the size never changes."""
        sin, fast = math.sin, min(1, abs(v) / 22)
        motor = (.004 + .004 * gas) * (1 - .6 * fast)
        beat = sin(now * 57 + number * 2) + .6 * sin(now * 83 + number)
        left = sin(x * 1.31 + z * .83) + .7 * sin(z * 1.97 - x * .71 + 1) + .4 * sin(x * 3.1 + z * 2.3)
        right = sin(x * 1.13 - z * .97 + 2) + .7 * sin(z * 1.71 + x * .89) + .4 * sin(x * 2.7 - z * 2.9)
        return motor * (1.6 + beat) + .011 * fast * (4.2 + left + right) / 2, motor * .8 * sin(now * 71 + number) + .011 * fast * (left - right)

    def build(self, ahead, eyes):
        """Copies of every kind near one of the cameras: x, height, z, size, sine, cosine, lean, squash, tint, alpha."""
        s, now = self.state, self.state['s'] + ahead
        sin, cos, out = math.sin, math.cos, {kind: [] for kind in MOVERS}
        looks = [(ex, ez, sin(a), cos(a)) for _, ex, ez, a, _ in eyes]
        def near(x, z, reach=95):
            for ex, ez, a, b in looks:
                if -3 < (x - ex) * a + (z - ez) * b < reach:
                    return True
            return False
        def put(kind, x, z, h=0.0, up=0.0, size=1.0, lean=0.0, squash=1.0, tint=(1, 1, 1), alpha=1.0):
            if len(out[kind]) < COPIES:
                out[kind].append((x, up, z, size, sin(h), cos(h), lean, squash, *tint, alpha))
        stage = s['phase'] == 'podium'
        if stage:
            px, pz, ph = self.course.place(PODIUM_AT)
            put('podium', px, pz, ph)
            put('trophy', px, pz, now * 1.2, 3.25 + .12 * sin(now * 2))
            for i in range(COPIES):                      # confetti
                fall, a = (now * .35 + i * .618) % 1, i * 2.4
                put('spark', px + sin(a) * (1 + i % 5 * .9), pz + cos(a) * (1 + i % 5 * .9), a + now * 5, 5.6 * (1 - fall), .11, tint=KARTS[i % 4] * 1.5 + .2)
        for number, (_, x, z, h, v, rate, _, steer, spin, boost, _, _, _, _, _, _, drift, charge, leap, _, air, high, stunt, gas, brake) in enumerate(s['karts']):
            x, z = x + sin(h) * v * ahead, z + cos(h) * v * ahead
            if not near(x, z):
                out['kart'].append((x, -50, z, 0, 0, 1, 0, 1, 1, 1, 1, 1))       # each copy is one driver: keep the order
                continue
            h += rate * ahead + spin * 4 * math.pi
            if air:
                air = min(1, air + ahead / high)
                h += 2 * math.pi * air * stunt
            shake, roll = (0, 0) if air or stage else self.rattle(number, x, z, v, gas, now)
            roll -= (.10 * steer + .16 * drift) * min(1, abs(v) / 12)
            hop = shake + max(0, .35 * sin(math.pi * spin) + .45 * sin(math.pi * leap)) + 2.3 * high * sin(math.pi * air) * (air > 0)
            if stage:
                hop = PODIUM_UP[s['karts'][number][13]]
            put('shadow', x, z, h, .04 + hop * stage, 1.35, alpha=.38)
            face = h + .10 * steer * min(1, v / 12) + drift * .42
            put('kart', x, z, face, hop, 1, roll, 1 + .16 * sin(2 * math.pi * leap))
            if charge:
                for i in range(6):                       # sparks from the wheels: blue, then orange
                    age, way = (now * 4 + i / 6) % 1, 1 if i % 2 else -1
                    back, side = .8 + age * 1.3, way * (.6 + age * .5)
                    put('spark', x - sin(face) * back + cos(face) * side, z - cos(face) * back - sin(face) * side, i, .15 + 2.2 * age * (1 - age),
                        .13 * (1.3 - age), tint=(.35, .8, 1.6) if charge == 1 else (1.7, .85, .2))
            if boost:
                put('flame', x, z, face, hop, tint=(1.3 + .4 * sin(now * 50),) * 3)
            if brake:                                    # glowing brake lights
                put('lamp', x, z, face, hop, 1, roll, tint=(1.6, 1.6, 1.6))
            elif gas and not boost and near(x, z, 60):   # the exhaust puffs harder with more gas
                for i in range(4):
                    age = (now * 2.2 + i * .23) % 1
                    r, side = 1.35 + age * 1.4, .3 if i % 2 else -.3
                    put('dust', x - sin(face) * r + cos(face) * side, z - cos(face) * r - sin(face) * side, i, hop + .5 + .5 * age,
                        .10 + (.30 * age), tint=(.62, .62, .66), alpha=.5 * (1 - age))
            if abs(v) > 5:
                for i in range(5):
                    turn = now * 1.7 + i / 5
                    age, way = turn % 1, h + math.pi + .25 * sin(i * 2.4 + math.floor(turn) * 1.9)
                    r, side = 1.2 + age * abs(v) * .16, .6 * (-1) ** i
                    put('dust', x + sin(way) * r + cos(h) * side, z + cos(way) * r - sin(h) * side, i, .15 + age * .5, .16 + .5 * age,
                        tint=(1.05, .93, .74), alpha=.20 * (1 - age))
        for i, (x, z, h, walks) in enumerate(self.course.sheep(now)):
            if near(x, z):
                put('shadow', x, z, h, .04, .68, alpha=.38)
                put('sheep', x, z, h, abs(sin(now * 7 + i)) * .1 * walks, 1.05, tint=(.9 + .1 * (i % 3),) * 3)
        for i, (kind, along, side, way) in enumerate(self.course.moving(now)):
            x, z, h = self.course.place(along, side)
            if not near(x, z):
                continue
            put('shadow', x, z, h, .04, {'tractor': 1.7, 'log': 1.5}.get(kind, 1.0), alpha=.38)
            if way:                                      # rolling: tumbles, and rocks from side to side
                turn = 0 if kind in ('log', 'roller') else now * 2.6 * way
                put(kind, x, z, h + turn, .10 * abs(sin(now * 5 + i)), lean=.10 * sin(now * 5 + i))
            elif kind == 'tractor':
                put(kind, x, z, h, .04 * abs(sin(now * 11)), lean=.02 * sin(now * 7))
            else:                                        # bees and leaves whirl around
                put(kind, x, z, now * (9 if kind == 'whirl' else 4) + i, .25 * sin(now * 3 + i), 1 + .08 * sin(now * 6 + i), tint=(1.25,) * 3)
        for i, there in enumerate(s['coins']):
            if there == '1' and near(x := self.coin_places[i][0], z := self.coin_places[i][1], 70):
                put('coin', x, z, now * 3 + i * .4, .08 * sin(now * 3 + i))
        for i, there in enumerate(s['boxes']):
            if there == '1' and near(x := self.box_places[i][0], z := self.box_places[i][1], 110):
                put('shadow', x, z, 0, .04, .9, alpha=.3)
                put('crate', x, z, now * 1.4 + i, .12 * sin(now * 2.2 + i))
        for along, side in s['shots']:
            x, z, h = self.course.place(along + 42 * ahead, side)
            put('shadow', x, z, h, .04, .5, alpha=.38)
            put('potato', x, z, h + now * 9, .6)
        for x, z in s['dung']:
            if near(x, z):
                put('dung', x, z, x, 0, 1.25)
        return {kind: np.array(rows, np.float32) for kind, rows in out.items() if rows}

    # ---- displays ---------------------------------------------------------
    def _still(self, key, draw):
        """Lettering changes rarely: keep its triangles until it does."""
        if key not in self.stills:
            if len(self.stills) > 160:
                self.stills.clear()
            plates = Plates()
            draw(plates)
            self.stills[key] = plates.data()
        return self.stills[key]

    def plates(self, wall, now):
        s, parts = self.state, []
        number = next(i for i, k in enumerate(s['karts']) if k[0] == wall)
        coins, item, rolling, place, lap = s['karts'][number][10:15]
        if s['phase'] in ('race', 'grid'):
            if rolling:
                item = int(now * 12) % 3 + 1
            parts.append(self._still(('dials', s.get('german'), place, lap, coins, item, s['phase']), lambda p: self._dials(p, place, lap, coins, item)))
            if item and not rolling and s['phase'] == 'race':
                bright = int(now * 3) % 2
                parts.append(self._still(('throw', bright), lambda p: p.text('RT', .62, -.135, .046, (.35, 1, .45) if bright else (1, 1, 1))))
            parts.append(self._still(('map',), self._map))
            parts.append(self._pedals(*(s['karts'][number][i] for i in (4, 23, 24))))
            for i in sorted(range(4), key=lambda i: i == number):
                dot = self._still(('dot', i, i == number), lambda p: self._dot(p, i, i == number)).copy()
                dot[:, :2] += _map_point(*s['karts'][i][1:3])
                parts.append(dot)
        if any(abs((w - wall + 180) % 360 - 180) < 1 for w in s.get('pair', ())):
            parts.append(self._still(('pad', s.get('german')), self._pad))
            blink = Plates()
            blink.disc(-1.5 * DEGREE, .9 * DEGREE, .55 * DEGREE, .55 * DEGREE, (1, .8, .15, .55 + .45 * math.sin(now * 7)))
            parts.append(blink.data())
        for text, az, y, high, colour in s['texts']:
            off = (az - wall + 180) % 360 - 180
            if abs(off) < 40:
                tint = KARTS[colour] * .75 + .3 if colour < 4 else np.minimum(1, COLOURS[colour])
                parts.append(self._still((text, off, y, high, colour), lambda p: p.text(text, off * DEGREE, y * DEGREE, high * DEGREE, tint)))
        return np.concatenate(parts) if parts else np.empty((0, 10), np.float32)

    def _dials(self, p, place, lap, coins, item):
        white = (1, 1, 1)
        de = self.state.get('german')
        p.text(f'{place + 1}.' if de else ('1ST', '2ND', '3RD', '4TH')[place], -.62, .068, .058, ((1, .84, .2), (.85, .9, 1), (.95, .65, .35), white)[place])
        p.text(f"{'RUNDE' if de else 'LAP'} {lap}/{self.state['laps']}", .62, .072, .028 if de else .036, white)
        p.panel(-.70, -.018, .16, .038)
        p.disc(-.677, .001, .013, .013, (1, .78, .12, 1))
        p.disc(-.677, .001, .008, .008, (1, .93, .45, 1))
        p.text(f'{coins:>2}/10', -.652, .001, .024, white, False, False)
        x, y = .62, -.045
        p.panel(x - .062, y - .055, .124, .11, (.05, .06, .10, .62))
        if item == 1:                                    # potato
            p.disc(x, y, .042, .030, (.55, .38, .18, 1))
            p.disc(x - .002, y + .002, .037, .025, (.82, .62, .34, 1))
            for a, b in ((-.015, .008), (.012, -.006), (.018, .010)):
                p.disc(x + a, y + b, .004, .003, (.5, .34, .16, 1), 7)
        elif item == 2:                                  # heather honey
            p.bar(x - .028, y - .036, .056, .056, (.93, .60, .08, 1))
            p.bar(x - .028, y - .012, .056, .018, (1, .95, .8, 1))
            p.bar(x - .032, y + .020, .064, .014, (.60, .28, .62, 1))
        elif item == 3:                                  # what sheep leave behind
            for a, b, r in ((-.022, -.018, .018), (.020, -.020, .019), (0, -.012, .021), (.002, .012, .016), (.0, .030, .009)):
                p.disc(x + a, y + b, r, r * .85, (.16, .09, .04, 1))
                p.disc(x + a - .003, y + b + .003, r * .75, r * .6, (.36, .23, .11, 1))

    def _pedals(self, v, gas, brake):
        """Speed, and both pedals lighting up: brake on the left, gas on the right."""
        def frame(p):
            p.panel(.505, -.262, .19, .082)
            for x, name in ((.532, 'B'), (.668, 'A')):
                p.bar(x - .014, -.232, .028, .046, (.16, .18, .24, 1))
                p.text(name, x, -.246, .018, (1, 1, 1), True, False)
            p.text('KM/H', .600, -.243, .014, (.8, .85, .95), True, False)
        live = Plates()
        for x, much, colour in ((.532, brake, (1, .16, .12, 1)), (.668, gas, (.25, .95, .35, 1))):
            if much:
                live.bar(x - .012, -.230, .024, .042, colour)
        speed = int(abs(v) * 3.6 / 3 + .5) * 3
        number = self._still(('speed', speed), lambda p: p.text(str(speed), .600, -.210, .034, (1, 1, 1), True, False))
        return np.concatenate([self._still(('pedals',), frame), live.data(), number])

    def _dot(self, p, number, own):
        size = .0095 if own else .0065
        p.disc(0, 0, size, size, (1, 1, 1, 1), 8)
        p.disc(0, 0, size * .76, size * .76, (*KARTS[number], 1), 8)

    def _map(self, p):
        p.disc(*MAP_AT, .118, .098, (.05, .06, .10, .5), 28)
        line = np.array([_map_point(*q) for q in self.course.points[::6]], np.float32)
        after = np.roll(line, -1, 0)
        way = after - line
        side = np.stack([-way[:, 1], way[:, 0]], 1) / np.linalg.norm(way, axis=1, keepdims=True) * .0035
        p.quads(np.stack([line - side, after - side, after + side, line + side], 1), (.92, .82, .6, .95))

    def _pad(self, p):
        p.panel(-5.4 * DEGREE, -3.5 * DEGREE, 10.8 * DEGREE, 5.6 * DEGREE)
        at = PAD_LINES * DEGREE
        r = .1 * DEGREE
        p.quads(np.stack([at + (-r, -r), at + (r, -r), at + (r, r), at + (-r, r)], 1), (.75, .85, 1, 1))
        p.text('KOPPELN' if self.state.get('german') else 'PAIR', -1.5 * DEGREE, 2.7 * DEGREE, .8 * DEGREE, (1, .8, .15))

    # ---- drawing ---------------------------------------------------------
    def _use(self, name, wall, camera=None):
        gl = self.gl
        program, at = self.programs[name]
        gl.glUseProgram(program)
        gl.glUniform4f(at['u_view'], self.left, self.span, self.top, self.height)
        gl.glUniform1f(at['u_wall'], wall)
        if camera:
            _, x, z, turned, up = camera
            gl.glUniform4f(at['u_camera'], x, z, math.sin(turned), math.cos(turned))
            gl.glUniform2f(at['u_up'], *up)
            start, reach_, most = self.look['mist']
            storm = min(1, abs(self.state.get('gust', 0)) * 1.5)       # flying sand hides what is far away
            start, reach_ = start + (8 - start) * storm, reach_ + (75 - reach_) * storm
            gl.glUniform3f(at['u_fog'], *self.look['fog'])
            gl.glUniform3f(at['u_mist'], start, 1 / reach_, most)
            gl.glUniform3f(at['u_light'], *self.look['light'])
        return at

    def _triangles(self, buffer, first, count):
        gl = self.gl
        if not count:
            return
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer)
        for index, size, offset in ((0, 3, 0), (1, 3, 12), (2, 4, 24)):
            gl.glEnableVertexAttribArray(index)
            gl.glVertexAttribPointer(index, size, gl.GL_FLOAT, gl.GL_FALSE, STRIDE, ctypes.c_void_p(offset))
        gl.glDrawArrays(gl.GL_TRIANGLES, first, count)

    def _seen(self, camera, half):
        """Runs of triangles of the fields inside this view; heather far away is only painted on the ground."""
        _, x, z, turned, (_, zoom) = camera
        s, c, slack = math.sin(turned), math.cos(turned), FIELD * .71 + 2
        dx, dz = self.fields[:, 0] - x, self.fields[:, 1] - z
        ahead, aside = dx * s + dz * c, np.abs(dx * c - dz * s)
        wide = math.tan(math.radians(min(half, 60))) / zoom
        seen = (ahead > -slack) & (ahead < self.fields[:, 2]) & (aside < np.maximum(ahead, 0) * wide + slack * math.hypot(1, wide))
        runs = []
        for first, count in self.fields[seen][:, 3:].astype(int).tolist():
            if runs and sum(runs[-1]) == first:
                runs[-1][1] += count
            else:
                runs.append([first, count])
        return runs

    def _copies(self, at, kind, rows):
        gl, (buffer, ends, radius) = self.gl, self.movers[kind]
        for name, part in (('u_at', rows[:, :4]), ('u_turn', rows[:, 4:8]), ('u_tint', rows[:, 8:])):
            gl.glUniform4fv(at[name], len(rows), np.ascontiguousarray(part))
        gl.glUniform1f(at['u_radius'], radius)
        if kind in BLENDED:
            gl.glEnable(gl.GL_BLEND)
            gl.glDepthMask(gl.GL_FALSE)
        self._triangles(buffer, 0, ends[len(rows)])
        if kind in BLENDED:
            gl.glDepthMask(gl.GL_TRUE)
            gl.glDisable(gl.GL_BLEND)

    def draw(self, clock_ns):
        gl, (w, h) = self.gl, self.size
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glViewport(0, 0, w, h)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
        if self.state is not None:
            self._follow()
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
            self._draw_walls(max(0.0, min(.25, (clock_ns - self.state['t']) / 1e9)))
        self._present()

    def _draw_walls(self, ahead):
        gl, (w, h), now = self.gl, self.size, self.state['s'] + ahead
        cameras = self.cameras(ahead)
        views = [(at, half, *self._camera_of(centre, cameras)) for centre, at, half in self.walls()]
        things = self.build(ahead, [v[3] for v in views])
        plates = [self.plates(v[2], now) for v in views]
        if any(map(len, plates)):
            self._load(self.moving, np.concatenate(plates), gl.GL_STREAM_DRAW)
        gl.glEnable(gl.GL_SCISSOR_TEST)
        gl.glBlendFunc(gl.GL_SRC_ALPHA, gl.GL_ONE_MINUS_SRC_ALPHA)
        first = 0
        for (wall, half, _, camera), plate in zip(views, plates):
            a, b = wall - half - self.left, wall + half - self.left
            a = 0 if a < SLIVER else round(a / self.span * w)
            b = w if b > self.span - SLIVER else round(b / self.span * w)
            if b > a:
                gl.glScissor(a, 0, b - a, h)
                gl.glEnable(gl.GL_DEPTH_TEST)
                gl.glDepthFunc(gl.GL_LEQUAL)
                at = self._use('movers', wall, camera)       # near things first: what they hide is never painted
                for kind in things:
                    if kind not in BLENDED:
                        self._copies(at, kind, things[kind])
                self._use('things', wall, camera)
                for first_one, count in self._seen(camera, half):
                    self._triangles(self.still, first_one, count)
                for unit, texture in enumerate(self.textures):
                    gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
                    gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
                gl.glActiveTexture(gl.GL_TEXTURE0)
                at = self._use('ground', wall, camera)
                gl.glUniform1i(at['u_map'], 0)
                gl.glUniform1i(at['u_grain'], 1)
                gl.glUniform1f(at['u_edge'], self.top - self.height)
                self._triangles(self.square, 0, self.knots)
                at = self._use('sky', wall, camera)
                gl.glUniform1i(at['u_sky'], 2)
                gl.glUniform1f(at['u_edge'], self.top)
                self._triangles(self.square, 0, self.knots)
                at = self._use('movers', wall, camera)
                for kind in BLENDED:
                    if kind in things:
                        self._copies(at, kind, things[kind])
                gl.glDisable(gl.GL_DEPTH_TEST)
                self._use('plates', wall)
                gl.glEnable(gl.GL_BLEND)
                self._triangles(self.moving, first, len(plate))
                gl.glDisable(gl.GL_BLEND)
            first += len(plate)
        gl.glDisable(gl.GL_SCISSOR_TEST)

    def close(self):
        gl = self.gl
        self.helper.shutdown(wait=False, cancel_futures=True)
        gl.glDeleteFramebuffers(1, [self.fbo])
        gl.glDeleteRenderbuffers(1, [self.depth])
        gl.glDeleteTextures(4, [*self.textures, self.target])
        used = [self.still, self.moving, self.square, *(m[0] for m in self.movers.values())]
        gl.glDeleteBuffers(len(used), used)
        for program, _ in self.programs.values():
            gl.glDeleteProgram(program)


if __name__ == '__main__':
    paint_all()
