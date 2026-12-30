"""The heath around the Wilseder Berg as numbers: heights and trees, for the flight and for the pictures."""
import math
import os
from pathlib import Path

import numpy as np

WEST, NORTH = -7000.0, 10000.0                         # the outer country in metres from the corner of the middle
CELL, CELLS = 100, (44, 54)                            # trees are stored by squares of 100 m
MIDDLE = 3000.0, 4000.0                                # the part with bare ground, single trees and fine pictures


def folder():
    return Path(os.environ.get('IMMERSIVE_HELI_DIR', '/var/lib/immersive/heli'))


class Land:
    def __init__(self, home=None):
        home = Path(home or folder())
        self.heights = np.fromfile(home / 'heights.f32', '<f4').reshape(1600, 1600)

    def floor(self, e, n):
        """Height of the ground (or of the treetops outside the middle)."""
        x, y = min(1597.9, max(0, (e - WEST) / 10 - .5)), min(1597.9, max(0, (NORTH - n) / 10 - .5))
        i, j, g = int(y), int(x), self.heights
        u, v = x - j, y - i
        return float((g[i, j] * (1 - u) + g[i, j + 1] * u) * (1 - v) + (g[i + 1, j] * (1 - u) + g[i + 1, j + 1] * u) * v)


class Treetops:
    """Highest treetop in every square of 5 m of the middle, as metres above the sea."""
    STEP = 5

    def __init__(self, home=None):
        trees = np.fromfile(Path(home or folder()) / 'trees.f32', '<f4').reshape(-1, 6)
        shape = int(MIDDLE[1] / self.STEP), int(MIDDLE[0] / self.STEP)
        self.top = np.full(shape, -1e3, np.float32)
        reach = trees[:, 3] * .22
        for de, dn in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            i, j = ((trees[:, 1] + dn * reach) // self.STEP).astype(int), ((trees[:, 0] + de * reach) // self.STEP).astype(int)
            ok = (i >= 0) & (i < shape[0]) & (j >= 0) & (j < shape[1])
            np.maximum.at(self.top, (i[ok], j[ok]), (trees[:, 2] + trees[:, 3])[ok])

    def __call__(self, e, n):
        i, j = int(n // self.STEP), int(e // self.STEP)
        return float(self.top[i, j]) if 0 <= i < self.top.shape[0] and 0 <= j < self.top.shape[1] else -1e3
