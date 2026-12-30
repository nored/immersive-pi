"""Make the bleeding edges between projectors invisible, with a camera pointed at them.

  measure.py ROOM.json CONTROL-PI:8080 --state EDGES.json [--port 8765] [--keep folder]

Black is not black: every projector lights its whole surface a little, and where two overlap
it is brighter. The app "Room Scan" shows the camera. Point it at such an edge and tap Start:
the light of each projector is photographed, which gives the true shape of its edge. Then light
is added beside the edge, photographed again and adjusted until the camera sees no jump.
"""
import argparse
import asyncio
import json
import threading
import time
import traceback
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.optimize import least_squares

import black_map as B

WALLS = ['front', 'right', 'back', 'left']
SIZE, QUIET, MARK = .26, .035, .06                       # marker and white rim in metres; light of its white
LOW, HIGH = -1.6, .40                                    # the picture on the wall
FULL, TESTS = 80, (52, 66)                               # picture values: the reference, and two darker greys
BRIGHT, MEETS = 160, 2                                   # picture value for finding the borders; pictures per edge to bring its sides together
CURVE = [(40, 2.2), (26, 2.2)]                           # until measured: stays black up to this value, then this power
ROUNDS, GOOD = 5, 1.5                                    # photos of the correction per tap; percent nobody sees
FADE, WINDOW = 1.0, .20                                  # metres: the added light runs out; measured beside an edge
DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_250)
CODE = 400                                               # steps of the square root of the light in the app's photos
OFFSET = np.arange(-WINDOW, WINDOW + .001, .005)


def straight(p):
    """Middle and normal of the line through points."""
    middle = p.mean(0)
    return middle, np.linalg.svd(p - middle, full_matrices=False)[2][1]


def consensus(p, width):
    """The line most points agree on, None if too little of it is there."""
    best, count = None, 0
    far = np.linalg.norm(p[:, None] - p[None], axis=2)
    pairs = np.argwhere(np.triu(far > .35))
    for i, j in pairs[:: max(len(pairs) // 1500, 1)]:
        d = (p[j] - p[i]) / far[i, j]
        near = np.abs((p - p[i]) @ [-d[1], d[0]]) < width
        if near.sum() > count:
            best, count = near, near.sum()
    if count < 15:
        return None
    for _ in range(3):
        middle, normal = straight(p[best])
        best = np.abs((p - middle) @ normal) < width
    return straight(p[best])


class Edge:
    """The border of one projector's light on one wall, as the distance from a point inside it.

    Outside of it, projector `by` adds light. Everything is kept per point along the border."""
    def __init__(self, room, w, m):
        self.room, self.w, self.m = room, w, m
        length, own = room.length[w], m // 3 == w
        if own:
            u, y = room.on_wall(m, w, np.array([[B.W / 2, B.H / 2]]))
            self.centre = np.array([np.clip(u[0], .5, length - .5), -.6])
        else:
            self.centre = np.array([-.8 if m // 3 == (w + 3) % 4 else length + .8, -.6])
        r = np.arange(0, 7, .01)
        turn = np.linspace(-np.pi / 2, 1.5 * np.pi, 2881)[:-1]   # starts at the floor, where nothing is measured
        u, y = self.centre[0] + np.cos(turn)[:, None] * r, self.centre[1] + np.sin(turn)[:, None] * r
        lit = self.reaches(m, u.ravel(), y.ravel()).reshape(u.shape)
        if not own:
            lit |= u < 0 if self.centre[0] < 0 else u > length
        far = r[np.where(lit.all(1), len(r) - 1, np.argmin(lit, 1))]
        x = np.c_[self.centre[0] + np.cos(turn) * far, self.centre[1] + np.sin(turn) * far]
        # points every 2 cm, over the part that can be on this wall
        along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(x, axis=0), axis=1))]
        at = np.arange(0, along[-1], .02)
        self.turn, self.r = np.interp(at, along, turn), np.interp(at, along, far)
        p = self.points()                                # the real border may be further in than calculated
        self.search = (p[:, 0] > 0) & (p[:, 0] < length) & (p[:, 1] > LOW) & (p[:, 1] < HIGH + .12)
        self.side = np.zeros(len(at), int)               # the straight parts, counted
        self.assign()
        self.shift = np.zeros(len(at))                   # how far the correction has to move to meet the border
        self.level = np.zeros((len(at), 3))              # added light per colour, 1 = that of picture value FULL
        self.known, self.rest = np.zeros(len(at), bool), np.full(len(at), np.nan)
        self.met = np.zeros(len(at), bool)               # the two sides were brought together here

    def assign(self):
        """Which projector lights the outer side of the border, where that is in the picture."""
        w, m, at, p = self.w, self.m, self.r, self.points(.06)
        self.by = np.full(len(at), -1)
        wanted = (p[:, 0] > .02) & (p[:, 0] < self.room.length[w] - .02) & (p[:, 1] > LOW) & (p[:, 1] < HIGH)
        best = np.zeros(len(at))
        for a in range(3 * w, 3 * w + 3):
            if a != m:
                s = np.where(wanted & self.reaches(a, *p.T), .01 + self.room.share(a, w, *p.T), 0)
                self.by, best = np.where(s > best, a, self.by), np.maximum(best, s)
        self.wanted = self.by >= 0

    def reaches(self, n, u, y):
        p = self.room.pixel(n, self.room.wall_point(self.w, u, y))
        return (p[:, 0] >= 0) & (p[:, 0] < B.W) & (p[:, 1] >= 0) & (p[:, 1] < B.H)

    def straighten(self, found, ok, loose):
        """The sides are straight and meet in sharp corners: one line for each, also where a pattern or a chair
        covers it. loose: how far the wall itself, a curtain, lets the border wander off its line."""
        ray, width = np.c_[np.cos(self.turn), np.sin(self.turn)], max(loose, .012)
        real = self.centre + ray * (self.r + np.where(ok, found, 0))[:, None]
        left, reach = np.flatnonzero(ok), []
        while len(left) >= 15 and len(reach) < 4:
            line = consensus(real[left], width)
            if line is None:
                break
            middle, normal = line
            left = left[np.abs((real[left] - middle) @ normal) > 1.5 * width]
            if normal @ (middle - self.centre) < 0:
                normal = -normal
            along = ray @ normal
            reach.append(np.where(along > .02, (normal @ (middle - self.centre)) / np.maximum(along, .02), np.inf))
        if not reach:
            return np.zeros(len(ok), bool)
        limit, rest = np.min(reach, 0), self.r + np.where(ok, found, 0)
        near = ok & (np.abs(rest - limit) < width)
        have, k = np.flatnonzero(near), np.arange(len(ok))
        far = np.abs(k[:, None] - have).min(1) * .02
        value, weight = self.smooth(np.where(near, rest - np.where(near, limit, 0), 0), near, .10 if loose else .25)
        limit = np.where(np.isfinite(limit), limit + np.nan_to_num(value) * np.clip(weight * 2, 0, 1), self.r)
        part = np.clip((1.3 - far) / .3, 0, 1) * (np.abs(limit - self.r) < .8)      # where nothing was seen the old border stays
        part = np.where(self.met, np.clip((.4 - far) / .1, 0, 1), part)             # measured before, from another place
        self.r = self.r + (limit - self.r) * part
        side = np.argmin(reach, 0)
        self.side = side[have[np.abs(k[:, None] - have).argmin(1)]]
        return far <= .30

    def course(self, value, ok, part, loose):
        """How the correction is off along each side: a slight bend at most, and single odd places do not count."""
        result = np.zeros(len(value))
        for a in np.unique(self.side[part]):
            k = np.flatnonzero(part & (self.side == a))
            i = k[ok[k]]
            if len(i) < 8:
                continue
            x = lambda j: (np.clip(j, i.min(), i.max()) - i.mean()) / max(np.ptp(i) / 2, 1)
            base = lambda j: np.c_[np.ones(len(j)), x(j), x(j) ** 2]
            weight = np.ones(len(i))
            for _ in range(15):
                c = np.linalg.lstsq(np.r_[base(i) * weight[:, None], np.diag([0, .1, .2]) * np.sqrt(len(i))], np.r_[value[i] * weight, 0, 0, 0], rcond=None)[0]
                off = np.abs(value[i] - base(i) @ c)
                weight = 1 / np.maximum(off / max(np.median(off), 5e-4), 1)
            result[k] = base(k) @ c
            if loose:
                fine = np.zeros(len(value), bool)
                fine[i] = off < loose
                rest = np.zeros(len(value))
                rest[i] = value[i] - base(i) @ c
                more, much = self.smooth(np.where(fine, rest, 0), fine, .10)
                result[k] += (np.nan_to_num(more) * np.clip(much * 2, 0, 1))[k]
        return result

    def points(self, out=0.):
        """Wall positions of the border, moved outwards."""
        r = self.r
        x = self.centre + np.c_[np.cos(self.turn), np.sin(self.turn)] * r[:, None]
        return x + self.normal() * out

    def normal(self):
        r = self.r
        x = np.c_[np.cos(self.turn), np.sin(self.turn)] * r[:, None]
        t = np.gradient(gaussian_filter1d(x, 3, axis=0, mode='wrap'), axis=0)
        n = np.c_[t[:, 1], -t[:, 0]]
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)

    def smooth(self, value, ok, width):
        """Average along the border over the measured points. width in metres."""
        value = np.asarray(value, float)
        flat = value.reshape(len(value), -1)
        k = ok.astype(float)
        weight = gaussian_filter1d(k, width / .02, mode='wrap')
        total = gaussian_filter1d(np.where(ok[:, None], flat, 0), width / .02, axis=0, mode='wrap')
        with np.errstate(divide='ignore', invalid='ignore'):
            return np.where(weight[:, None] > 1e-3, total / weight[:, None], np.nan).reshape(value.shape), weight

    def spread(self, value):
        """A value for every point: that of the nearest measured one, running out where nothing was measured."""
        have = np.flatnonzero(self.known)
        if not len(have):
            return np.zeros_like(value)
        k, count = np.arange(len(self.r)), len(self.r)
        gap = np.abs(k[:, None] - have)
        gap = np.minimum(gap, count - gap)
        near = gap.argmin(1)
        fade = np.clip(1.5 - gap[k, near] * .02 / .5, 0, 1)
        return value[have[near]] * (fade[:, None] if value.ndim == 2 else fade)

    def outside(self, u, y, corrected=True):
        """Distance to the border (positive outside of it) and the index of the border point."""
        d = np.stack([u - self.centre[0], y - self.centre[1]], -1)
        turn, r = np.arctan2(d[..., 1], d[..., 0]), np.hypot(d[..., 0], d[..., 1])
        border = self.r + (self.shift if corrected else 0)
        ray = np.c_[np.cos(self.turn), np.sin(self.turn)]
        slant = np.clip((ray * self.normal()).sum(1), .2, 1)
        at = np.interp(turn, self.turn, np.arange(len(self.r)), period=2 * np.pi)
        return (r - np.interp(turn, self.turn, border, period=2 * np.pi)) * np.interp(turn, self.turn, slant, period=2 * np.pi), at


class Room:
    """All edges of the room and the light added beside them."""
    def __init__(self, room, state=None):
        self.room, self.state = room, state
        self.curve = {n: [CURVE[n // 3 % 2]] * 3 for n in range(12)}      # for red, green, blue
        self.tint = {}                                       # projector -> light that makes its own black a pure grey
        self.edges = []
        for w in range(4):
            for m in [*range(3 * w, 3 * w + 3), (3 * w - 1) % 12, (3 * w + 3) % 12]:
                e = Edge(room, w, m)
                if e.wanted.sum() > 15:
                    self.edges.append(e)
        self.where = {}
        for n in range(12):                                  # wall position of every projector pixel
            c, r = np.meshgrid((np.arange(0, B.W + 1, 8)), np.arange(0, B.H + 1, 8))
            u, y = room.on_wall(n, n // 3, np.c_[c.ravel(), r.ravel()].astype(float))
            x, z = np.meshgrid((np.arange(B.W) + .5) / 8, (np.arange(B.H) + .5) / 8)
            fine = lambda v: cv2.remap(np.nan_to_num(v, nan=1e3).reshape(c.shape).astype(np.float32), x.astype(np.float32), z.astype(np.float32), cv2.INTER_LINEAR)
            self.where[n] = fine(u), fine(y)
        if state and state.exists():
            saved = json.loads(state.read_text())
            self.curve.update({int(n): v for n, v in saved.pop('curve').items()})
            self.tint = {int(n): np.array(v) for n, v in saved.pop('tint', {}).items()}
            for e in self.edges:
                v = saved.get(f'{WALLS[e.w]}-{e.m + 1}')
                if v and len(v['r']) == len(e.r):
                    e.r, e.shift, e.level = np.array(v['r']), np.array(v['shift']), np.array(v['level'])
                    e.known, e.rest = np.array(v['known'], bool), np.array([np.nan if x is None else x for x in v['rest']])
                    e.met = np.array(v.get('met', v['known']), bool)
                    e.assign()

    def store(self):
        if self.state:
            show = lambda a: [None if x != x else round(float(x), 6) for x in a]
            self.state.write_text(json.dumps({'curve': self.curve, 'tint': {n: v.tolist() for n, v in self.tint.items()}} | {f'{WALLS[e.w]}-{e.m + 1}': dict(r=show(e.r), shift=show(e.shift), level=np.round(e.level, 7).tolist(),
                                                                          known=e.known.tolist(), met=e.met.tolist(), rest=show(e.rest)) for e in self.edges}))

    def light(self, n, probe=None, meet=None):
        """Light projector n adds, per pixel and colour. probe: this light beside the edges instead.
        meet: a light for each edge, running out softly."""
        u, y = self.where[n]
        ok = (u > -.02) & (u < self.room.length[n // 3] + .02)
        total, test = np.zeros((B.H, B.W, 3), np.float32), np.zeros((B.H, B.W), np.float32)
        for e in self.edges:
            mine = e.by == n
            if e.w != n // 3 or not mine.any() or not (e.known.any() or probe or meet) or (meet and id(e) not in meet):
                continue
            far, at = e.outside(u, y)
            # the points beside this projector's part of the border, a little beyond its ends too
            reach = np.interp(at, np.arange(len(mine)), np.minimum(1, gaussian_filter1d(cv2.dilate(mine.astype(np.uint8), np.ones((13, 1), np.uint8)).ravel().astype(float), 3)))
            hard = np.clip(far / .006 + .5, 0, 1) * ok       # as sharp as the border of the light itself
            fade = hard * (.5 + .5 * np.cos(np.pi * np.clip(far / FADE, 0, 1)))
            if meet:
                test = np.maximum(test, hard * (.5 + .5 * np.cos(np.pi * np.clip(far / FADE, 0, 1))) * (reach > .5) * meet[id(e)])
            elif e.known.any() and not probe:
                level = e.spread(np.where(mine[:, None], e.level, 0))
                for c in range(3):
                    total[..., c] += fade * np.interp(at, np.arange(len(mine)), level[:, c])
            if probe:
                test = np.maximum(test, hard * (far < .4) * (reach > .5))
        if probe or meet:
            total += test[..., None] * np.float32(probe or 1)
        else:
            total += np.float32(self.tint.get(n, np.zeros(3)))
        return total

    def part(self, n, value):
        """Light of a picture value, as a part of that of FULL."""
        toe, power = np.float32(self.curve[n]).mean(0)
        return np.maximum((value - toe) / (FULL - toe), 0) ** power

    def code(self, n, light):
        toe, power = np.float32(self.curve[n]).T
        return np.where(light > 1e-4, toe + (FULL - toe) * np.maximum(light, 0) ** (1 / power), 0) / 255


def markers(room, edges):
    """id -> (wall, u, y) of the centre. They keep away from the edges that are measured."""
    found = {}
    for w in range(4):
        borders = np.concatenate([e.points()[e.wanted] for e in edges if e.w == w])
        taken = []
        for y in (.20, -.10, -.40, -.70, -1.0, -1.38):
            for u in np.arange(.25, room.length[w] - .2, .08):
                at = np.array([u, y])
                free = .30 if y > 0 else .13                 # the upper corners are rounder than calculated
                if np.abs(borders - at).max(1).min() > SIZE / 2 + QUIET + free and all(np.linalg.norm(t - at) > .62 for t in taken):
                    taken.append(at)
                    found[len(found)] = (w, float(u), y)
    assert len(found) <= 250
    return found


def marker_light(room, marks, n, cols=640, rows=400):
    """Encoded picture of the markers for one projector."""
    u, y, ok = B.cells(room, n, cols, rows)
    light = np.zeros(len(u))
    for i, (w, mu, my) in marks.items():
        if w != n // 3:
            continue
        near = (np.abs(u - mu) < SIZE / 2 + QUIET) & (np.abs(y - my) < SIZE / 2 + QUIET)
        code = cv2.aruco.generateImageMarker(DICT, i, 6) > 0
        c, r = np.floor((u[near] - mu) / SIZE * 6 + 3).astype(int), np.floor((my - y[near]) / SIZE * 6 + 3).astype(int)
        inside = (c >= 0) & (c < 6) & (r >= 0) & (r < 6)
        light[near] = np.where(inside, code[np.clip(r, 0, 5), np.clip(c, 0, 5)], 1) * MARK
    value = np.zeros(cols * rows)
    value[ok] = (light * room.share(n, n // 3, u, y)) ** (1 / B.GAMMA)
    return value.reshape(rows, cols)


class View:
    """How the camera sees one wall: a flat wall in perspective, then the bend of a wide lens."""
    def __init__(self, wall, count, h, bend, size):
        self.wall, self.count, self.h, self.bend = wall, count, h, bend
        self.centre, self.unit = np.array(size, float) / 2, max(size) / 2

    def pixels(self, u, y):
        q = np.c_[u, y, np.ones(len(u))] @ self.h.T
        behind = q[:, 2] <= 1e-6 * np.sign(self.h[2, 2] or 1)
        flat = (q[:, :2] / np.where(behind, np.nan, q[:, 2])[:, None] - self.centre) / self.unit
        r = (flat ** 2).sum(1, keepdims=True)
        slope = 1 + 3 * self.bend[0] * r + 5 * self.bend[1] * r ** 2
        p = flat * (1 + self.bend[0] * r + self.bend[1] * r ** 2) * self.unit + self.centre
        p[(slope[:, 0] <= .05) | behind] = np.nan           # beyond what the lens formula covers
        return p

    def wall_at(self, p):
        a = (np.atleast_2d(np.asarray(p, float)) - self.centre) / self.unit
        flat = a.copy()
        for _ in range(25):
            r = (flat ** 2).sum(1, keepdims=True)
            flat = a / np.maximum(1 + self.bend[0] * r + self.bend[1] * r ** 2, .3)
        q = np.c_[flat * self.unit + self.centre, np.ones(len(a))] @ np.linalg.inv(self.h).T
        return q[:, :2] / q[:, 2:]


def patterns(image, marks, wall=None):
    """The markers in a grey 8 bit picture, of the wall with the most of them: id -> four corners."""
    image = cv2.GaussianBlur(image, (0, 0), .9)              # dark photos are noisy
    zoom = 2 if max(image.shape) < 1500 else 1               # far markers have few pixels per square
    big = cv2.resize(image, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC) if zoom > 1 else image
    options = cv2.aruco.DetectorParameters()
    options.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    options.adaptiveThreshWinSizeMax = 63
    options.minMarkerPerimeterRate = .015
    corners, ids, _ = cv2.aruco.ArucoDetector(DICT, options).detectMarkers(big)
    seen = {}
    for c, i in zip(corners, [] if ids is None else ids.ravel()):
        if int(i) in marks and wall in (None, marks[int(i)][0]):
            seen.setdefault(marks[int(i)][0], {})[int(i)] = (c[0].astype(float) + .5) / zoom - .5
    return max(seen.values(), key=len) if seen else {}


def fit(seen, marks, size, least=3):
    """How the camera sees the wall, from the corners of its markers."""
    if len(seen) < least:
        return None
    h = SIZE / 2
    w = marks[next(iter(seen))][0]
    square = np.array([(-h, h), (h, h), (h, -h), (-h, -h)])
    seen_at, wall_at = np.array(list(seen.values())), np.array([square + marks[i][1:] for i in seen])
    use = np.ones(len(seen_at), bool)
    for _ in range(3):
        a, b = wall_at[use].reshape(-1, 2), seen_at[use].reshape(-1, 2)
        h, _ = cv2.findHomography(a, b, cv2.RANSAC, max(size) * .02)
        if h is None:
            return None
        h /= h[2, 2]
        many = use.sum() >= 6                                # too few markers cannot show the bend

        def off(v):
            view = View(w, 0, np.append(v[:8], 1).reshape(3, 3), v[8:] if many else (0, 0), size)
            return np.nan_to_num(view.pixels(a[:, 0], a[:, 1]) - b, nan=50.).ravel()
        start = np.r_[h.ravel()[:8], [0, 0] if many else []]
        r = least_squares(off, start, loss='soft_l1', x_scale=np.maximum(np.abs(start), 1e-2))
        view = View(w, int(use.sum()), np.append(r.x[:8], 1).reshape(3, 3), r.x[8:] if many else np.zeros(2), size)
        worst = np.linalg.norm(np.nan_to_num(view.pixels(*wall_at.reshape(-1, 2).T), nan=99.) - seen_at.reshape(-1, 2), axis=1).reshape(-1, 4).max(1)
        good = worst < max(size) * .003
        if good.sum() < least:
            return None
        if (good == use).all():
            break
        use = good
    middle = wall_at[good].mean(1)
    view.sure = middle.min(0) - .35, middle.max(0) + .35     # further away the position is a guess
    return view


def find(image, marks):
    return fit(patterns(image, marks), marks, (image.shape[1], image.shape[0]))


class Moved:
    """The same camera a moment later: the view of the whole series, moved by the hand."""
    def __init__(self, view, h):
        self.view, self.h = view, h

    def pixels(self, u, y):
        q = np.c_[self.view.pixels(u, y), np.ones(len(u))] @ self.h.T
        return q[:, :2] / q[:, 2:]


def motion(base, seen):
    """From the pixels of the series to those of one photo."""
    both = [i for i in seen if i in base]
    if len(both) < 2:
        return None
    a, b = np.concatenate([base[i] for i in both]), np.concatenate([seen[i] for i in both])
    h, _ = cv2.estimateAffine2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.)
    if h is None:
        return None
    h = np.vstack([h, [0, 0, 1]])
    if len(both) >= 4 and np.median(np.linalg.norm(a @ h[:2, :2].T + h[:2, 2] - b, axis=1)) > .7:
        h, _ = cv2.findHomography(a, b, cv2.RANSAC, 2.)     # the hand moved more than a little
    return h


class Series:
    """The photos of one tap. Lens and wall are worked out once from all of them together."""
    def __init__(self, marks, wall):
        self.marks, self.wall, self.base, self.view = marks, wall, None, None

    def start(self, photos):
        seen = [patterns(as_grey8(p), self.marks, self.wall) for p in photos]
        base = max(seen, key=len)
        if len(base) < 3:
            raise ValueError('at least three patterns must be in the picture')
        total = {i: [] for s in seen for i in s}
        for s in seen:
            h = motion(s, base) if s else None               # every photo moved onto the best one
            if h is not None:
                for i, c in s.items():
                    q = np.c_[c, np.ones(4)] @ h.T
                    total[i].append(q[:, :2] / q[:, 2:])
        self.base = {i: np.median(v, 0) for i, v in total.items() if len(v) >= max(2, len(photos) // 3)}
        self.view = fit(self.base, self.marks, (photos[0].shape[1], photos[0].shape[0]))
        if self.view is None:
            raise ValueError('the patterns were not clear enough')
        return self.places(photos, seen)

    def places(self, photos, seen=None):
        """A view for each photo. One whose patterns are not readable takes that of its neighbours."""
        seen = seen or [patterns(as_grey8(p), self.marks, self.wall) for p in photos]
        moves = [motion(self.base, s) if s else None for s in seen]
        known = [i for i, h in enumerate(moves) if h is not None]
        if not known:
            raise Blurred('that was not still enough')
        size = np.array([photos[0].shape[1], photos[0].shape[0], 2]) / 2
        middle = lambda h: (h @ size)[:2] / (h @ size)[2]
        for i, h in enumerate(moves):
            if h is None:
                near = sorted(known, key=lambda k: abs(k - i))[:2]
                if np.linalg.norm(middle(moves[near[0]]) - middle(moves[near[-1]])) > 6:
                    raise Blurred('that was not still enough')
                moves[i] = moves[near[0]]
        return [Moved(self.view, h) for h in moves]


def as_grey8(raw):
    g = raw.astype(np.float32).sum(2)
    return (np.clip(g / max(np.percentile(g, 99.7), 1e-6), 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)


def inner(raw):
    """The photo without the unexposed rim some sensors deliver."""
    columns, rows = np.flatnonzero(raw.std((0, 2)) > 1e-7 + raw[..., 1].std(0).max() * 1e-3), np.flatnonzero(raw[..., 1].std(1) > raw[..., 1].std(1).max() * 1e-3)
    if len(columns) < 200 or len(rows) < 200:
        raise ValueError('the photo is empty')
    return raw[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]


def gradient(value, offset, ok):
    """Straight line through the samples per border point, evaluated at the border. value: points x offsets x colours."""
    k = ok.astype(float)[..., None]
    x = offset[None, :, None]
    n, sx, sxx = k.sum(1), (k * x).sum(1), (k * x * x).sum(1)
    v = np.where(ok[..., None], value, 0)
    sy, sxy = (k * v).sum(1), (k * v * x).sum(1)
    with np.errstate(divide='ignore', invalid='ignore'):
        det = n * sxx - sx ** 2
        # few samples give a wild slope, so it is held back
        slope = (n * sxy - sx * sy) / (det + n * n * 2e-4)
        base = (sy - slope * sx) / n
    good = n[:, 0] >= 5
    return np.where(good[:, None], base, np.nan), np.where(good[:, None], slope, np.nan)


class Blurred(ValueError):
    """The patterns in one photo cannot be read."""


class Tap:
    """One tap on Start: reference photos, then rounds of correct and look."""
    def __init__(self, room, marks, w, seen):
        self.all, self.room, self.marks, self.w = room, room.room, marks, w
        self.edges = [(e, s) for e, s in ((e, seen(e)) for e in room.edges if e.w == w) if s.sum() > 12]
        self.lamps = sorted({e.m for e, _ in self.edges} | {int(a) for e, s in self.edges for a in np.unique(e.by[s]) if a >= 0})
        self.owners = self.lamps
        self.plan = [('bright', self.lamps), ('off', None)] + [(f'edge{n}', [n]) for n in self.lamps] + [(f'meet{e.m}', (e, i)) for i in range(MEETS) for e, _ in self.edges]
        self.plan += [('meter', self.lamps), ('black', None), ('dark', None)] + [(f'white{n}', [n]) for n in self.lamps] + [(f'grey{v}', v) for v in TESTS]
        self.series = Series(marks, w)
        self.apart, self.closest, self.meet_light = {}, {}, {}
        self.first, self.last, self.best, self.rounds, self.gain = None, None, None, 0, .8

    def sample(self, raw, view, e, p=None):
        """Light along the profile across the border: points x offsets x colours."""
        if p is None:
            p = (e.points()[:, None] + e.normal()[:, None] * OFFSET[None, :, None]).reshape(-1, 2)
        q = view.pixels(*p.T)
        ok = np.isfinite(q).all(1) & (q > 4).all(1) & (q[:, 0] < raw.shape[1] - 5) & (q[:, 1] < raw.shape[0] - 5)
        ok &= (p[:, 0] > .015) & (p[:, 0] < self.room.length[e.w] - .015) & (p[:, 1] > LOW - .02) & (p[:, 1] < HIGH + .02)
        for w, mu, my in self.marks.values():
            if w == e.w:
                ok &= (np.abs(p[:, 0] - mu) > SIZE / 2 + QUIET + .02) | (np.abs(p[:, 1] - my) > SIZE / 2 + QUIET + .02)
        q = np.where(ok[:, None], q, 0).astype(np.float32).reshape(len(e.r), -1, 2)
        v = cv2.remap(cv2.GaussianBlur(raw, (0, 0), .7), q[..., 0], q[..., 1], cv2.INTER_LINEAR)
        return v, ok.reshape(len(e.r), -1)

    def one_photo(self, k):
        """Whether picture k needs only the photo before it."""
        return k > len(self.plan) or (0 < k < len(self.plan) and self.plan[k - 1][0].startswith('meet'))

    def photos(self, frames):
        photos = [f[-1] for f in frames]
        at = self.series.places(photos) if self.series.view else self.series.start(photos)
        self.picture = {f[0]: (f[-1].astype(np.float32), v) for f, v in zip(frames, at)}
        self.dark = self.picture.get('dark')                 # without any correction, like the whites and colours

    def shapes(self, frames):
        """The true border of every projector's light, searched on rays from inside it."""
        self.photos(frames)
        self.width, self.loose = (.10, .03) if self.w % 2 else (.04, 0)   # curtains have folds
        reach = np.arange(-.80, .30, .005)
        for e, seen in self.edges:
            ray = np.c_[np.cos(e.turn), np.sin(e.turn)]
            p = (e.points()[:, None] + ray[:, None] * reach[None, :, None]).reshape(-1, 2)
            white, ok = self.sample(*self.picture[f'edge{e.m}'], e, p)
            dark, ok2 = self.sample(*self.picture['off'], e, p)
            ok &= ok2 & self.lit(self.sample(*self.picture['bright'], e, p)[0], ok2) & (e.r[:, None] + reach > .1)
            found = self.border(white - dark, ok, e, reach)
            ok = seen & np.isfinite(found)
            middle = median_filter(np.where(ok, found, np.nan_to_num(np.nanmedian(found[ok]) if ok.any() else 0)), 15, mode='wrap')
            ok &= np.abs(found - middle) < .04
            have = np.flatnonzero(ok)
            if len(have) < 8:
                e.seen = np.zeros(len(ok), bool)      # nothing of it was recognised
                continue
            old = e.r
            near = e.straighten(np.where(ok, found, 0), ok, self.loose)
            if not near.any():
                e.seen = near
                continue
            value = e.r - old
            e.assign()
            e.seen = near & e.wanted
            print(f'  edge of projector {e.m + 1}: {e.seen.sum() * .02:.1f} m in the picture, {np.median(value[e.seen]) * 100 if e.seen.any() else 0:.1f} cm from where it was expected')
        self.owners = sorted({int(a) for e, _ in self.edges for a in np.unique(e.by[e.seen])})
        if not self.owners:
            raise ValueError('no edge was found, come closer')

    @staticmethod
    def lit(dark, ok):
        """The wall is grey everywhere, even without a picture. Whatever stays black is a chair or a sign in front of it."""
        light = dark.sum(2)
        return light > .3 * (np.median(light[ok]) if ok.any() else 0)

    def border(self, value, ok, e, reach):
        """Per ray, the last place where the light falls to half."""
        value = value.sum(2)
        every = np.ones(len(ok), bool)
        part, share = e.smooth(np.where(ok, value, 0), every, .02)[0], e.smooth(ok.astype(float), every, .02)[0]
        with np.errstate(divide='ignore', invalid='ignore'):
            part = np.where(share > .3, part / share, np.nan)
        found = np.full(len(part), np.nan)
        floor = 6 * np.nanmedian(np.abs(np.diff(part, axis=1))) + 1e-9
        for k, v in enumerate(part):
            for i in np.flatnonzero((v[:-1] > 0) & (v[1:] < v[:-1]))[::-1]:
                before, after = v[max(i - 24, 0):max(i - 7, 1)], v[i + 8:i + 25]
                if np.isfinite(before).sum() < 8 or np.isfinite(after).sum() < 6:
                    continue
                high, low = np.nanmedian(before), np.nanmedian(after)
                half = (high + low) / 2
                if high - low > floor and high > 3 * max(low, 0) and v[i] >= half > v[i + 1]:
                    found[k] = reach[i] + (v[i] - half) / (v[i] - v[i + 1]) * .005
                    break
        return found

    def references(self, frames):
        """How much light the darker greys give and where the correction lands."""
        self.photos(frames)
        picture, black = self.picture, self.dark
        self.white = {n: picture[f'white{n}'] for n in self.owners}
        for n in self.white:
            parts = []
            for value in TESTS:
                got = []
                for e, _ in self.edges:
                    use = e.seen & (e.by == n)
                    if use.sum() < 8:
                        continue
                    v, ok = self.sample(*picture[f'grey{value}'], e)
                    d, ok1 = self.sample(*black, e)
                    a, ok2 = self.sample(*self.white[n], e)
                    ok = ok & ok1 & ok2 & use[:, None] & (OFFSET > .06) & (OFFSET < .18) & self.clear(e, .04)
                    if ok.sum() > 50:
                        got.append(np.sum((v - d)[ok], 0) / np.sum((a - d)[ok], 0))
                if not got:
                    raise ValueError('too little of the edge was in the picture')
                parts.append(np.median(got, 0))
            self.all.curve[n] = [self.curve(*[part[c] for part in parts]) for c in range(3)]
            print(f'  projector {n + 1}: values {TESTS} give', *[np.round(v, 3) for v in parts], f'of {FULL}; stays black up to', [round(v[0]) for v in self.all.curve[n]])

    def balance(self):
        """How bright the outer side has to be to look like the inner one, per edge."""
        light, off = {}, self.picture['off']
        for e, _ in self.edges:
            if not e.seen.any():
                continue
            d, ok = self.sample(*off, e)
            a, ok1 = self.sample(*self.picture[f'edge{e.m}'], e)
            ratio = []
            for n in np.unique(e.by[e.seen]):
                b, ok2 = self.sample(*self.picture[f'edge{n}'], e)
                use = ok & ok1 & ok2 & (e.seen & (e.by == n))[:, None] & self.clear(e, .03)
                inside, outside = use & (OFFSET < -.05), use & (OFFSET > .05)
                if inside.sum() > 50 and outside.sum() > 50:
                    ratio.append(np.median((a - d)[inside].sum(1)) / np.median((b - d)[outside].sum(1)))
            if ratio:
                light[id(e)] = float(np.clip(np.median(ratio), .3, 3))
        self.meet_light = light

    def meet(self, frame, e, count):
        """Both sides of one edge in one bright picture, everything else off:
        light missing or doubled between them shows how far they are apart."""
        raw, view = frame[-1].astype(np.float32), self.series.places([frame[-1]])[0]
        off = self.picture['off']
        if id(e) not in self.meet_light:
            return
        v, ok = self.sample(raw, view, e)
        d, ok1 = self.sample(*off, e)
        b, ok2 = self.sample(*self.picture['bright'], e)
        ok &= ok1 & ok2 & self.lit(b, ok2) & self.clear(e, .02) & e.seen[:, None]
        every, width = np.ones(len(ok), bool), .06 if self.loose else .04
        share, _ = e.smooth(ok.astype(float), every, width)
        mean, _ = e.smooth(np.where(ok[..., None], v - d, 0), every, width)
        use = share > .25
        with np.errstate(divide='ignore', invalid='ignore'):
            mean = np.where(use[..., None], mean / share[..., None], 0).sum(2, keepdims=True)
        inner, slope_in = gradient(mean, OFFSET, use & (OFFSET < -.05))
        outer, slope_out = gradient(mean, OFFSET, use & (OFFSET > .05))
        line = np.where(OFFSET[None, :, None] < 0, inner[:, None] + slope_in[:, None] * OFFSET[None, :, None], outer[:, None] + slope_out[:, None] * OFFSET[None, :, None])
        close = np.abs(OFFSET) < .045
        level = (inner + outer)[:, 0] / 2
        with np.errstate(divide='ignore', invalid='ignore'):
            gap = np.where(use[:, close].all(1), (mean - line)[:, close, 0].sum(1) * .005 / level, np.nan)
        good = e.seen & np.isfinite(gap) & (level > 0) & (np.abs(gap) < .045)
        if good.sum() < 8:
            return
        apart = float(np.percentile(np.abs(gap[good]), 80))
        print(f'  projector {e.m + 1}: the sides are {apart * 1000:.1f} mm apart', flush=True)
        if apart > self.apart.get(id(e), 1):                 # no closer than before: back
            e.shift = self.closest[id(e)]
            return
        self.apart[id(e)], self.closest[id(e)] = apart, e.shift.copy()
        value = e.course(np.where(good, gap, 0), good, e.wanted, self.loose)
        k, have, inside = np.arange(len(good)), np.flatnonzero(good), np.flatnonzero(e.wanted)
        value = value[inside[np.abs(k[:, None] - inside).argmin(1)]]        # goes on to the rim of the picture and beyond
        far = np.abs(k[:, None] - have).min(1) * .02
        e.shift = e.shift + value * np.where(e.met & (far > .3), 0, 1)
        e.met |= far <= .3

    def neutral(self):
        """The black of a projector is bluish or greenish. What it needs of the other colours to be a pure grey
        is added over its whole picture, so that beside its border only pure grey is missing."""
        tint = {}
        for e, seen, jump, _ in self.judge(*self.dark):
            for n in self.white:                             # the one behind, where it is alone on the wall
                use = seen & (e.by == n)
                if n not in self.all.tint and n not in tint and use.sum() > 8:
                    v, ok = self.sample(*self.dark, e)
                    a, ok1 = self.sample(*self.white[n], e)
                    ok = ok & ok1 & use[:, None] & (OFFSET > .05) & (OFFSET < .18) & self.clear(e, .04)
                    if ok.sum() > 50:
                        tint[n] = np.median(v[ok], 0) / np.median((a - v)[ok], 0)
        for e, seen, jump, _ in self.judge(*self.dark):
            m = e.m
            if m // 3 != self.w or m in self.all.tint or f'white{m}' not in self.picture or seen.sum() < 15:
                continue
            by = np.bincount(e.by[seen]).argmax()
            use = seen & (e.by == by)
            d, ok = self.sample(*self.dark, e)
            a, ok1 = self.sample(*self.picture[f'white{m}'], e)
            b, ok2 = self.sample(*self.white[by], e)
            ok = ok & ok1 & ok2 & use[:, None] & (OFFSET < -.05) & self.clear(e, .04)
            if ok.sum() > 50:
                tint[m] = np.median(jump[use], 0) * np.median((b - d)[ok], 0) / np.median((a - d)[ok], 0)
        for n, own in tint.items():
            own = np.maximum(own, 0)
            self.all.tint[n] = np.minimum(own.max() - own, .5)
            print(f'  projector {n + 1}: its black is', np.round(own / max(own.mean(), 1e-9), 2), 'and gets', np.round(self.all.tint[n], 3))

    @staticmethod
    def curve(low, high):
        """Up to which value a projector stays black and how the light rises from there, from two greys."""
        toe, power = np.meshgrid(np.arange(4., TESTS[0] - 1, .5), np.arange(1.5, 3.01, .05), indexing='ij')
        root = lambda part: np.maximum(part, 0) ** (1 / 2.2)
        off = 2e-4 * (power - 2.2) ** 2
        for value, part in zip(TESTS, (low, high)):
            off = off + (root(((value - toe) / (FULL - toe)) ** power) - root(part)) ** 2
        i = np.unravel_index(off.argmin(), off.shape)
        return float(toe[i]), float(power[i])

    def clear(self, e, margin):
        """Samples that are on the same side of every other edge as the border point next to them."""
        p = (e.points()[:, None] + e.normal()[:, None] * OFFSET[None, :, None])
        ok = np.ones(p.shape[:2], bool)
        for o in self.all.edges:
            if o is not e and o.w == e.w:
                far, _ = o.outside(p[..., 0], p[..., 1], False)
                side = np.sign(far[:, len(OFFSET) // 2])[:, None]
                ok &= far * side > margin
        return ok

    def judge(self, raw, view):
        """The jump at every border point, as a part of the projector's white."""
        result = []
        for e, _ in self.edges:
            v, ok = self.sample(raw, view, e)
            ok &= self.clear(e, .02)
            q = np.full(v.shape, np.nan)
            for n in self.white:
                use = e.seen & (e.by == n)
                a, ok1 = self.sample(*self.white[n], e)
                d, ok2 = self.sample(*self.dark, e)
                good = ok & ok1 & ok2 & self.lit(d, ok2) & use[:, None] & ((a - d).min(2) > 0)
                q[good] = v[good] / (a - d)[good]
            ok = np.isfinite(q).all(2)
            width = .10 if e.w % 2 else .05
            share, _ = e.smooth(ok.astype(float), np.ones(len(ok), bool), width)
            mean, _ = e.smooth(np.where(ok[..., None], q, 0), np.ones(len(ok), bool), width)
            use = share > .25
            with np.errstate(divide='ignore', invalid='ignore'):
                mean = np.where(use[..., None], mean / share[..., None], 0)
            inner, slope_in = gradient(mean, OFFSET, use & (OFFSET < -.035))
            outer, slope_out = gradient(mean, OFFSET, use & (OFFSET > .035))
            jump, level = inner - outer, (inner + outer) / 2
            seen = e.seen & np.isfinite(jump).all(1) & (level.min(1) > 0)
            percent = np.where(seen, jump.sum(1) / np.where(seen, level.sum(1), 1) * 100, np.nan)
            # another tint on the other side is as visible as another brightness
            if seen.any():
                tone, _ = e.smooth(np.where(seen[:, None], jump - jump.mean(1, keepdims=True), 0), seen, .40)
                percent = np.sign(percent) * np.hypot(percent, np.abs(np.nan_to_num(tone)).sum(1) / np.where(seen, level.sum(1), 1) * 100)
            result.append((e, seen, jump, np.abs(percent)))       # lines between the sides are up to meet()
        return result

    def keep_good(self):
        """Points that are fine already stay as they are, wherever the camera stands now."""
        judged = self.judge(*self.picture['black'])
        for e, seen, _, percent in judged:
            fine = (seen & e.known & (np.nan_to_num(percent, nan=99) < 4)).astype(float)
            fixed = np.zeros(len(fine), bool)                # an edge has one grey, so it is fine as a whole or not
            for n in np.unique(e.by[seen]):
                part = seen & (e.by == n)
                if fine[part].mean() > .8:
                    fixed |= e.by == n
            e.free = ~fixed

    def correct(self, judged):
        """One grey for each edge: the light of a projector showing black is even, and so is what is missing beside it.
        It may only get steadily weaker towards one end, like the light of a projector with the distance."""
        for e, seen, jump, percent in judged:
            for n in self.white:
                part = e.wanted & (e.by == n)
                use = seen & part & e.free
                if use.sum() < 10:
                    continue
                k, i = np.flatnonzero(part), np.flatnonzero(use)
                x = (np.arange(len(part)) - k.mean()) / max(np.ptp(k) / 2, 1)
                now = np.where(part, e.level.sum(1), 0)
                want, weight = now[i] + jump[i].sum(1) * self.gain, np.ones(len(i))
                for _ in range(10):                          # a straight line that single odd places cannot bend
                    a = np.r_[np.c_[np.ones(len(i)), x[i]] * weight[:, None], [[0, .15 * np.sqrt(len(i))]]]
                    base, tilt = np.linalg.lstsq(a, np.r_[want * weight, 0], rcond=None)[0]
                    off = np.abs(want - base - tilt * x[i])
                    weight = 1 / np.sqrt(np.maximum(off / max(np.median(off), 1e-9), 1))
                base = max(base, 0)
                tilt = np.clip(tilt, -.5 * base, .5 * base)
                level = np.minimum((base + tilt * x[part])[:, None] / 3, 1.2).repeat(3, 1)     # pure grey, nothing else
                if e.m in self.all.tint and self.rounds > 1:  # the tint that is left belongs to the projector of the border
                    left = np.median(jump[i], 0)
                    new = self.all.tint[e.m] + (left.mean() - left) * self.gain
                    self.all.tint[e.m] = np.clip(new - new.min(), 0, .5)
                e.level[part], e.known[part] = level, True

    def score(self, judged):
        v = np.concatenate([p[s] for _, s, _, p in judged] or [np.zeros(0)])
        return float(np.percentile(v, 90)) if len(v) > 12 else None

    def remember(self, judged, score):
        self.judged, self.tint = judged, dict(self.all.tint)
        self.best = score, [(e, e.shift.copy(), e.level.copy(), e.known.copy(), np.where(s, p, e.rest)) for e, s, _, p in judged]

    def restore(self):
        self.all.tint = dict(self.tint)
        for e, shift, level, known, rest in self.best[1]:
            e.shift, e.level, e.known, e.rest = shift.copy(), level.copy(), known.copy(), rest.copy()


class Walls(threading.Thread):
    """Keeps the connection to the control Pi."""
    def __init__(self, address):
        super().__init__(daemon=True)
        self.address, self.loop, self.ready, self.error = address, asyncio.new_event_loop(), threading.Event(), None
        self.shown, self.asked, self.heard, self.answer = {}, 0, 0, threading.Condition()
        self.breaks, self.patience = 0, 180                  # lost connections; seconds until an answer counts as missing
        self.start()
        if not self.ready.wait(8):
            raise SystemExit(f'control Pi {address} does not answer')

    def run(self):
        self.loop.run_until_complete(self._run())

    async def _run(self):
        import websockets
        while True:                                          # the control Pi drops slow clients, so it connects again
            try:
                await self.listen(websockets)
            except (OSError, websockets.WebSocketException) as exc:
                print('  lost the control Pi, connecting again:', exc, flush=True)
            with self.answer:
                self.ready.clear()
                self.shown.clear()
                self.breaks += 1
                self.answer.notify_all()
            await asyncio.sleep(.3)

    async def listen(self, websockets):
        async with websockets.connect(f'ws://{self.address}/ws', max_size=None, compression=None) as self.ws:
            await self.ws.send(json.dumps({'role': 'web', 'hello': 'web'}))
            self.ready.set()
            async for text in self.ws:
                if '"request_id": "seen-' in text[-60:]:
                    with self.answer:
                        self.heard = int(json.loads(text)['request_id'][5:])
                        self.answer.notify_all()
                    continue
                if '"error"' in text[:40]:
                    self.error = json.loads(text).get('message')
                    print('room:', self.error, flush=True)

    def send(self, *messages):
        """Sends what is not on the wall yet and returns once the control Pi has passed it on. It works through
        everything in order, so its answer to the question at the end means that all before it is done."""
        if not self.ready.wait(min(self.patience, 10)):
            raise ValueError('no connection to the control Pi')
        new, breaks = [], self.breaks
        for m in messages:
            text = json.dumps(m)
            if m['cmd'] == 'stop':
                self.shown.clear()
            if m['cmd'] in ('set_black', 'testpattern'):
                key = m['cmd'], m['node']
                if self.shown.get(key) == text:
                    continue
                self.shown[key] = text
            new.append(text)
        if not new:
            return

        async def go():                                      # an empty command comes back to us alone, with its number
            for text in [*new, json.dumps({'cmd': 'set_black', 'request_id': f'seen-{self.asked}'})]:
                await self.ws.send(text)
        self.asked += 1
        start = time.time()
        asyncio.run_coroutine_threadsafe(go(), self.loop).result(self.patience)
        with self.answer:
            self.answer.wait_for(lambda: self.heard >= self.asked or self.breaks > breaks, self.patience)
            if self.heard < self.asked:
                self.shown.clear()
                raise ValueError('the control Pi did not answer')
        if time.time() - start > 2:
            print(f'  slow network: the picture took {time.time() - start:.1f} s to reach the wall', flush=True)


def unpack_photo(body, width, height):
    """The app sends the square root of the light in steps finer than the noise, as differences along
    the rows, low bytes before high bytes, deflated."""
    b = np.frombuffer(zlib.decompress(body, -15), np.uint8).reshape(2, height, width, 3).astype(np.uint16)
    code = np.cumsum(b[0] | b[1] << 8, axis=1, dtype=np.uint16)
    return (code.astype(np.float32) / CODE) ** 2 - .03


class Waiting(Exception):
    """A photo has not arrived yet."""


class Session:
    def __init__(self, room, walls, state=None, keep=None, settle=.45):
        self.room, self.walls, self.keep, self.settle = Room(room, state), walls, keep, settle
        self.marks = markers(room, self.room.edges)
        self.names = [g['node'] for g in room.geometry]
        self.marker = [marker_light(room, self.marks, n, B.W, B.H) for n in range(12)]
        self.strong = False                                  # patterns that can be read beside bright pictures
        self.lock, self.frames, self.arrived = threading.Lock(), {}, threading.Condition()
        self.tap, self.hidden, self.view, self.said = None, False, None, ''
        self.pieces, self.retakes = {}, 0
        self.number, self.replies, self.ended = 0, {}, None  # requests are repeated when the Wi-Fi drops one
        self.patience = 4                                    # seconds until the app hears that a photo is still missing
        self.owner, self.heard = None, 0                     # the device that is measuring right now
        self.walls.send({'cmd': 'stop'})
        self.show(range(12))
        time.sleep(1)
        self.picture({})

    def busy(self, device, path):
        """iPad and iPhone may take turns, but not measure at the same time."""
        if self.owner not in (None, device) and time.time() - self.heard < 15:
            return True
        if path in ('/start', '/step'):
            self.owner, self.heard = device, time.time()
        elif self.owner == device:
            self.owner = None
        return False

    def show(self, projectors, probe=None, correction=True, meet=None):
        """The correction on the walls, with the markers unless they are hidden."""
        messages = []
        for n in projectors:
            marker = np.zeros((B.H, B.W)) if self.hidden else self.marker[n]
            if self.strong:                                  # patterns that can be read beside bright pictures
                light = 3 * self.room.part(n, marker * 255)[..., None] * self.room.part(n, BRIGHT) + (self.room.light(n, meet=meet) * self.room.part(n, BRIGHT) if meet else 0)
                value = np.minimum(self.room.code(n, np.broadcast_to(light, (B.H, B.W, 3))), 1)
            else:
                if probe:
                    value = self.room.light(n, 1) * probe / 255
                else:
                    value = self.room.code(n, self.room.light(n)) if correction else np.zeros((B.H, B.W, 3))
                value = np.maximum(value, marker[..., None])
            messages.append({'cmd': 'set_black', 'node': self.names[n], 'black': B.pack(self.names[n], value, min(v[0] for v in self.room.curve[n]) / 255)['black']})
        self.walls.send(*messages)

    def picture(self, lit):
        self.walls.send(*[{'cmd': 'testpattern', 'node': name, 'kind': 'color', 'on': True, 'panel': True,
                           'color': [lit.get(n, 0) / 255] * 3} for n, name in enumerate(self.names)])

    def done(self, w):
        need, have = 0, 0
        for e in self.room.edges:
            if e.w == w:
                need, have = need + e.wanted.sum(), have + (e.wanted & (np.nan_to_num(e.rest, nan=99) < 5)).sum()
        return bool(have > .85 * need)

    def answer(self, action, title, detail=''):
        return {'action': action, 'title': title, 'detail': detail, 'walls': [self.done(w) for w in range(4)], 'phase': 'edges', 'hidden': self.hidden}

    def visible(self, e, view, size):
        """Border points with enough wall on both sides in the picture."""
        x, (low, high), rim = e.points(), view.sure, .015 * max(size)
        ok = e.search & (x[:, 0] > low[0]) & (x[:, 0] < high[0]) & (x[:, 1] > low[1] - .3) & (x[:, 1] < high[1] + .3)
        for out in (-WINDOW, 0, WINDOW):
            x = e.points(out)
            x[:, 0] = np.clip(x[:, 0], 0, self.room.room.length[e.w])
            p = np.nan_to_num(view.pixels(*x.T), nan=-1.)
            ok &= (p[:, 0] > rim) & (p[:, 0] < size[0] - rim) & (p[:, 1] > rim) & (p[:, 1] < size[1] - rim)
        return ok

    def preview(self, jpeg):
        if self.tap:
            print('  the series was broken off', flush=True)
            self.finish()
        if self.hidden:
            return self.answer('preview', 'This is the result', 'Tap "Go on" to bring the patterns back.')
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        view = find(image, self.marks) if image is not None else None
        self.view = None
        if view is None:
            return self.answer('preview', 'Point at an edge', 'At least three square patterns must be in the picture.')
        size = image.shape[1], image.shape[0]
        seen = [(e, self.visible(e, view, size)) for e in self.room.edges if e.w == view.wall]
        seen = [(e, s & e.wanted) for e, s in seen]
        new = sum((s & ~(np.nan_to_num(e.rest, nan=99) < 5)).sum() for e, s in seen) * .02
        total = sum(s.sum() for _, s in seen) * .02
        name = WALLS[view.wall].capitalize() + ' wall'
        if total < .4:
            return self.answer('preview', 'No edge in the picture', f'{name}. Move along the wall.')
        self.view = view, size
        if new < .15:
            return self.answer('ready', self.said or 'These edges are good', f'{name}. Move on, or tap Start to improve them again.')
        return self.answer('ready', 'Tap Start', f'{name}: {new:.1f} m of edge in the picture still to do.')

    def start(self):
        if self.view is None:
            return self.answer('preview', 'Point at an edge', 'At least three square patterns must be in the picture.')
        view, size = self.view
        self.tap = Tap(self.room, self.marks, view.wall, lambda e: self.visible(e, view, size))
        if not self.tap.edges:
            return self.answer('preview', 'No edge in the picture', 'Move along the wall.')
        self.number += 1
        self.pieces, self.retakes = {}, 0
        self.tint = dict(self.room.tint)
        self.frames, self.replies, self.ended, self.said, self.kept = {}, {}, None, '', [(e, e.r.copy(), e.shift.copy(), e.level.copy(), e.known.copy(), e.rest.copy(), e.met.copy()) for e, _ in self.tap.edges]
        print(f'{WALLS[view.wall]}: start, edges of projectors {[e.m + 1 for e, _ in self.tap.edges]}', flush=True)
        return self.answer('measure', 'Hold still', WALLS[view.wall].capitalize() + ' wall')

    def wait_for(self, count):
        with self.arrived:
            if not self.arrived.wait_for(lambda: all(k in self.frames for k in range(count)), self.patience):
                raise Waiting(next(k for k in range(count) if k not in self.frames))

    def step(self, k):
        """Shows picture k. Asked again for the same one, it repeats its answer."""
        if self.tap is None:
            raise ValueError('the series was broken off')
        if k not in self.replies:
            try:
                self.replies[k] = {**self.next(k), 'tap': self.number}
            except Waiting as missing:                       # the Wi-Fi is slow; nothing is lost, the app asks again
                return {'action': 'wait', 'title': 'Slow Wi-Fi, please wait', 'detail': f'Photo {missing.args[0] + 1} is still on its way.', 'tap': self.number}
            except Blurred:
                self.retakes += 1
                if self.retakes > 8 or not self.tap.one_photo(k):
                    raise
                print(f'  photo {k} is taken again', flush=True)
                with self.arrived:                           # the wall still shows that picture
                    self.frames.pop(k - 1, None)
                    self.pieces = {i: p for i, p in self.pieces.items() if i[1] != k - 1}
                return {'action': 'again', 'photo': k - 1, 'title': 'Hold still', 'detail': 'That photo was blurred, taking it again.', 'tap': self.number}
        return self.replies[k]

    def next(self, k):
        t = self.tap
        known = len(t.plan)
        said = ''
        if k < known:
            name, what = t.plan[k]
            if name == 'bright':
                self.strong = True
                self.show(range(12), correction=False)
                self.picture({n: BRIGHT for n in what})
                time.sleep(.5)
            elif name == 'off' or name.startswith('edge'):
                self.picture({n: BRIGHT for n in what or []})
            elif name.startswith('meet') or name == 'meter':
                self.wait_for(k)
                before = t.plan[k - 1]
                if before[0].startswith('meet'):
                    t.meet(self.frames[k - 1], *before[1])
                else:
                    t.shapes([self.frames[i] for i in range(k)])
                    t.balance()
                if name == 'meter':
                    self.strong = False
                    self.show(range(12))
                    self.picture({n: FULL for n in what})
                else:
                    e = what[0]
                    light = {id(e): t.meet_light.get(id(e), 1.0)}
                    self.picture({e.m: BRIGHT})
                    self.show(t.owners, meet=light)
                time.sleep(.5)
            elif name.startswith('grey'):
                self.picture({})
                self.show(t.owners, what)
                time.sleep(.5)
            else:
                if name == 'dark':
                    self.show(range(12), correction=False)
                    time.sleep(.5)
                self.picture({n: FULL for n in what or []})
            detail = f'Looking at the light of the projectors, photo {k + 1} of {known}'
        else:
            self.wait_for(k)
            if k == known:
                t.references([self.frames[i] for i in range(k)])
                t.keep_good()
                t.neutral()
                raw, view = t.picture['black']
            else:
                raw = self.frames[k - 1][-1].astype(np.float32)
                view = t.series.places([self.frames[k - 1][-1]])[0]
            finished = self.improve(raw, view)
            said = f'{t.first:.0f}% \u2192 {t.last:.0f}%' if k > known else f'{t.first:.0f}%'
            if finished:
                return {'action': 'end', 'count': k, 'title': said, 'detail': ''}
            self.show(sorted({*t.owners, *(e.m for e, _ in t.edges)}) if k > known else range(12))
            time.sleep(.5)
            detail = f'Correcting, round {k - known + 1}'
        time.sleep(self.settle)
        first = t.plan[k][0] if k < known else ''
        return {'meter': first in ('bright', 'meter'), 'boost': 1.0 if first == 'bright' else 6.0, 'count': known + ROUNDS + 1, 'title': f'Hold still   {said}', 'detail': detail}

    def improve(self, raw, view):
        """Judge the last photo and correct. True when nothing is left to gain."""
        t = self.tap
        judged = t.judge(raw, view)
        score = t.score(judged)
        if score is None:
            raise ValueError('too little of the edge was in the picture')
        t.first, t.last = score if t.first is None else t.first, score
        print(f'  jump {score:.1f} %', flush=True)
        if t.best is None or score < t.best[0]:
            t.remember(judged, score)
        else:                                                # went too far: back, and a smaller step from there
            t.restore()
            t.gain /= 2
            judged = t.judged
        t.rounds += 1
        if score <= GOOD or t.rounds > ROUNDS:
            return True
        t.correct(judged)
        return False

    def piece(self, k, i, count, body, width, height, number):
        """A photo comes in small pieces, so that a dropped connection only costs one of them."""
        with self.arrived:
            if self.tap is None or number != self.number or k in self.frames:
                return {'action': 'next'}
            have = self.pieces.setdefault((number, k), {})
            have[i] = body
            if len(have) < count:
                return {'action': 'next'}
            body = b''.join(have[j] for j in range(count))
        return self.frame(k, unpack_photo(body, width, height), number)

    def frame(self, k, raw, number=None):
        """Photos arrive while the next picture is already up, so in any order."""
        if self.tap is None or number not in (None, self.number) or k in self.frames:
            return {'action': 'next'}
        raw = inner(raw)
        name = self.tap.plan[k][0] if k < len(self.tap.plan) else f'round{k}'
        with self.arrived:
            self.frames[k] = (name, None, raw)
            self.arrived.notify_all()
        if self.keep:
            np.savez(self.keep / f'{int(time.time() * 1000)}-{WALLS[self.tap.w]}-{k:02d}-{name}.npz', raw=raw.astype(np.float16))
        return {'action': 'next'}

    def finish(self):
        """After the last photo, or after something went wrong."""
        t, self.owner = self.tap, None
        if t is None and self.ended:
            return self.ended
        self.ended = self.conclude(t)
        return self.ended

    def conclude(self, t):
        self.strong = False
        self.picture({})
        self.tap = None
        if t is None or t.best is None:
            if t:
                self.room.tint = self.tint
                for e, r, shift, level, known, rest, met in self.kept:
                    e.r, e.shift, e.level, e.known, e.rest, e.met = r, shift, level, known, rest, met
                    e.assign()
                self.show(range(12))
            return self.answer('preview', 'Once more, please', 'Hold the camera still until the bar is full.')
        t.restore()
        t.last = t.best[0]
        if t.last > .6 * t.first and t.last > GOOD:           # no real gain: better nothing than something odd
            self.room.tint = self.tint
            for e, _, _, level, known, rest, _ in self.kept:     # the lines stay where the bright pictures showed them
                e.level, e.known, e.rest = level, known, rest
            self.room.store()
            self.show(range(12))
            print(f'{WALLS[t.w]}: {t.first:.1f} % before, only {t.last:.1f} % reached, light as before', flush=True)
            return self.answer('preview', 'Only the lines were adjusted', f'The light only got from {t.first:.0f}% to {t.last:.0f}%, so it stays as it was.')
        self.room.store()
        self.show(range(12))
        self.said = f'Edge {t.first:.0f}% \u2192 {t.last:.0f}%'
        print(f'{WALLS[t.w]}: {t.first:.1f} % before, {t.last:.1f} % after', flush=True)
        good = t.last < 5
        return self.answer('preview', self.said, 'Good. Move on to the next edge.' if good else 'Better, but tap Start once more.')

    def look(self):
        """Hide the patterns to see the result, and keep it; or bring them back."""
        self.hidden = not self.hidden
        self.show(range(12))
        if self.hidden:
            self.walls.send({'cmd': 'save', 'message': 'black level'})
        return self.preview(b'') if self.hidden else self.answer('preview', 'Point at an edge', '')


def serve(session, port):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def do_POST(self):
            url = urlparse(self.path)
            ask = {k: v[0] for k, v in parse_qs(url.query).items()}
            size = int(self.headers.get('Content-Length', 0))
            if size > 64 << 20:
                self.send_error(413)
                return
            body = self.rfile.read(size)
            if len(body) < size:                             # the connection broke; the app sends it again
                print(f'  {url.path} {url.query}: broke off after {len(body)} of {size} bytes, waiting for it again', flush=True)
                self.close_connection = True
                return
            try:
                if url.path == '/log':
                    print('  app:', body.decode(errors='replace')[:600], flush=True)
                    return self.reply({'action': 'next'})
                if url.path == '/frame':
                    return self.reply(session.piece(*(int(ask[x]) for x in ('n', 'i', 'of')), body, *(int(ask[x]) for x in ('w', 'h', 't'))))
                with session.lock:
                    if session.busy(self.client_address[0], url.path):
                        reply = session.answer('preview', 'The other device is measuring', 'Wait until it is done.')
                    elif url.path == '/preview':
                        reply = session.preview(body)
                    elif url.path == '/start':
                        reply = session.start()
                    elif url.path == '/look':
                        reply = session.look()
                    elif url.path == '/step':
                        reply = session.step(int(ask['n']))
                    elif url.path == '/finish':
                        reply = session.finish()
                    else:
                        self.send_error(404)
                        return
            except Exception as exc:
                traceback.print_exc()
                reply = {'action': 'failed', 'title': 'Once more, please', 'detail': str(exc).capitalize() + '.'}
            self.reply(reply)

        def reply(self, reply):
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('room'), a.add_argument('control', nargs='?', help='host:port, default: the control Pi in site.json'), a.add_argument('--port', type=int, default=8765), a.add_argument('--keep', type=Path)
    a.add_argument('--state', type=Path, help='file that keeps the corrections found so far')
    a = a.parse_args()
    if not a.control:
        import sys
        sys.path.append(str(Path(__file__).resolve().parents[2]))
        from shared import site_config
        a.control = f'{site_config.load().control_address}:8080'
    if a.keep:
        a.keep.mkdir(parents=True, exist_ok=True)
    session = Session(B.Room(json.load(open(a.room))), Walls(a.control), a.state, a.keep)
    print('ready, open Room Scan', flush=True)
    serve(session, a.port)
