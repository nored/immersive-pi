"""Even out the grey that projectors add up to where their pictures overlap.

A projector showing black still gives off some light over its whole panel, and each one in
its own colour. This adds the missing light everywhere else, so that the sum has no visible
edges. measure.py finds the edges and the amounts with the camera of an iPhone or iPad.

Room file: {"projectors": [[rotvec 3, position 3, focal, cx, cy, k1] x 12],
            "walls": [distance x 4], "geometry": [calibration entry x 12]}
"""
import base64
import zlib

import numpy as np
from scipy.spatial.transform import Rotation

W, H, GAMMA, PEAK = 1280, 800, 2.2, .35
COLS, ROWS = 320, 200
NORMAL = np.array([[0, 0, 1.], [1, 0, 0], [0, 0, -1], [-1, 0, 0]])


class Room:
    def __init__(self, data):
        self.q, self.d = np.array(data['projectors'], float), np.array(data['walls'], float)
        self.geometry = data['geometry']
        self.normal = np.array(data.get('normals', NORMAL), float)
        self.length = [self.d[(w + 1) % 4] + self.d[(w + 3) % 4] for w in range(4)]
        self.rot = Rotation.from_rotvec(self.q[:, :3]).as_matrix()

    def wall_point(self, w, u, y):
        right = self.normal[(w + 1) % 4]
        return self.normal[w] * self.d[w] + right * (np.ravel(u)[:, None] - self.d[(w + 3) % 4]) + np.array([0, 1., 0]) * np.ravel(y)[:, None]

    def pixel(self, n, x):
        y = ((x - self.q[n, 3:6]) * [1, -1, 1]) @ self.rot[n].T
        u = y[:, :2] / np.maximum(y[:, 2:], .05)
        p = u * (1 + self.q[n, 9] * (u ** 2).sum(1, keepdims=True)) * self.q[n, 6] * 1000 + self.q[n, 7:9] * 1000
        # far outside the panel the lens formula folds back into it: that light does not exist
        corner = np.abs(np.array([[0, 0], [W, 0], [0, H], [W, H]]) - self.q[n, 7:9] * 1000).max(0) / (self.q[n, 6] * 1000)
        p[(y[:, 2] <= .05) | (np.abs(u) > 1.6 * corner).any(1)] = -1e6
        return p

    def on_wall(self, n, w, p):
        a = (p - self.q[n, 7:9] * 1000) / (self.q[n, 6] * 1000)
        u = a.copy()
        for _ in range(8):
            u = a / (1 + self.q[n, 9] * (u ** 2).sum(1, keepdims=True))
        ray = np.c_[u, np.ones(len(u))] @ self.rot[n] * [1, -1, 1]
        o = self.q[n, 3:6]
        with np.errstate(divide='ignore', invalid='ignore'):
            k = (self.d[w] - o @ self.normal[w]) / (ray @ self.normal[w])
            x = o + ray * k[:, None]
        x[~(k > 0)] = np.nan
        return x @ self.normal[(w + 1) % 4] + self.d[(w + 3) % 4], x[:, 1]

    def density(self, n, w, u, y):
        """A projector's light at that spot: 100000 pixels per square metre = 1."""
        e, at = .005, lambda a, b: self.pixel(n, self.wall_point(w, a, b))
        du, dy = (at(u + e, y) - at(u - e, y)) / (2 * e), (at(u, y + e) - at(u, y - e)) / (2 * e)
        return np.abs(du[:, 0] * dy[:, 1] - du[:, 1] * dy[:, 0]) / 1e5

    def share(self, n, w, u, y):
        """This projector's part of the light at a wall point, from the soft edges."""
        g, x = self.geometry[n], self.wall_point(w, u, y)
        right, out = self.normal[(w + 1) % 4], self.normal[w]
        cx, cz = (self.d[1] - self.d[3]) / 2, (self.d[0] - self.d[2]) / 2
        v = x - np.array([cx, 0, cz])
        at = (.5 + (np.arctan2(v @ right, v @ out) + w * np.pi / 2) / (2 * np.pi) - g['source_region']['x']) / g['source_region']['w']
        s = np.ones(len(at))
        for name, c in (('left', at), ('right', 1 - at)):
            edge = g['blend'][name]
            if edge['width'] > 0 and edge['gamma'] > 1.5:      # a room corner has no partner to share with
                s *= np.clip(c / edge['width'], 0, 1)
        return s * ((at >= 0) & (at <= 1))


def pack(node, value, toe=0.):
    """value: rows x cols (x 3), encoded 0..1, in finer steps up to PEAK. Rows are stored as the difference to the row above."""
    peak = PEAK if value.max() <= PEAK else 1.0
    data = np.rint(np.clip(value / peak, 0, 1) * 255).astype(np.uint8)
    data = np.diff(data, axis=0, prepend=np.zeros_like(data[:1]))
    return {'node': node, 'black': {'cols': value.shape[1], 'rows': value.shape[0], 'channels': 1 if value.ndim == 2 else 3, 'peak': peak,
                                    'toe': toe, 'filter': 'up', 'data': base64.b64encode(zlib.compress(data.tobytes(), 6)).decode()}}


def unpack(black):
    shape = (black['rows'], black['cols']) + ((3,) if black.get('channels', 1) == 3 else ())
    a = np.frombuffer(zlib.decompress(base64.b64decode(black['data'])), np.uint8).reshape(shape)
    if black.get('filter') == 'up':
        a = np.cumsum(a, axis=0, dtype=np.uint8)
    return a / 255 * black['peak']


def cells(room, n, cols=COLS, rows=ROWS):
    """Wall position of every map cell of a projector, and which of them are on its wall."""
    w = n // 3
    px, py = np.meshgrid((np.arange(cols) + .5) * W / cols, (np.arange(rows) + .5) * H / rows)
    u, y = room.on_wall(n, w, np.c_[px.ravel(), py.ravel()])
    ok = np.isfinite(u) & (u >= -.05) & (u <= room.length[w] + .05)
    return np.clip(u[ok], 0, room.length[w]), y[ok], ok
