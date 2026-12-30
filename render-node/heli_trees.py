"""Works out which trees a projector sees. Its own process: the pictures go on at an even pace meanwhile.

Asked on stdin with place, direction and half the angle; answers with four counts and two tables."""
import math
from pathlib import Path
import struct
import subprocess
import sys
import threading

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.heli_land import CELL, CELLS               # noqa: E402

TREES_TO, FULL_TO, NEAR_TO = 2600.0, 700.0, 320.0      # metres: last tree, last with every neighbour, last with a fine shape
REACH = 60.0                                           # how far the list reaches past the picture
ASK, ANSWER = struct.Struct('<4d'), struct.Struct('<4i')


class Trees:
    def __init__(self, home):
        self.table = np.fromfile(Path(home) / 'trees.f32', '<f4').reshape(-1, 6)
        self.cells = np.fromfile(Path(home) / 'cells.i32', '<i4')
        self.chance = np.random.default_rng(3).random(len(self.table), np.float32)

    def seen(self, east, north, look, half):
        """Cores nearest first, leaves farthest first, and how many of each are near."""
        e, n = np.meshgrid((np.arange(CELLS[0]) + .5) * CELL - 700 - east, (np.arange(CELLS[1]) + .5) * CELL - 700 - north)
        ahead, aside = e * math.sin(look) + n * math.cos(look), np.abs(e * math.cos(look) - n * math.sin(look))
        shown = (np.hypot(e, n) < TREES_TO) & (ahead > -CELL) & (aside * math.cos(half) - ahead * math.sin(half) < CELL * .75 + REACH)
        parts = [np.arange(self.cells[c], self.cells[c + 1]) for c in np.flatnonzero(shown.ravel())]
        rows = np.concatenate(parts) if parts else np.zeros(0, int)
        e, n = self.table[rows, 0] - east, self.table[rows, 1] - north
        far = np.hypot(e, n)
        ahead, aside = e * math.sin(look) + n * math.cos(look), np.abs(e * math.cos(look) - n * math.sin(look))
        share = np.clip(FULL_TO / np.maximum(far, 1), .22, 1)              # far away fewer but wider trees
        keep = (aside * math.cos(half) - ahead * math.sin(half) < REACH) & (self.chance[rows] < share)
        rows, far, share = rows[keep], far[keep], share[keep]
        order = np.argsort(far)
        cores, far = self.table[rows[order]], far[order]
        cores[:, 3] *= share[order] ** -.25
        near = int(np.searchsorted(far, NEAR_TO))
        lone = cores[:, 5] % 2 < .5
        leafy = np.interp(near, (400, 900), (FULL_TO, NEAR_TO * .7))      # in a far wood, or behind a near one, the cores alone are enough
        fringe = np.flatnonzero((far < leafy) | lone & (far < FULL_TO * 1.6))[::-1]
        return cores, cores[fringe], near, int((fringe < near).sum())


class Lister:
    """The drawing side: ask() for a place, take() the answer when it is there."""
    def __init__(self, home):
        self.process = subprocess.Popen(['nice', '-n', '5', sys.executable, __file__, str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.answer, self.busy, self.there = None, False, threading.Event()

    def ask(self, *question):
        self.busy = True
        self.there.clear()
        self.process.stdin.write(ASK.pack(*question))
        self.process.stdin.flush()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        head = self.process.stdout.read(ANSWER.size)
        if len(head) == ANSWER.size:
            cores, near, leaves, near_leaves = ANSWER.unpack(head)
            self.answer = self.process.stdout.read(cores * 24), self.process.stdout.read(leaves * 24), cores, near, leaves, near_leaves
        self.there.set()

    def take(self, wait=False):
        if not self.busy or not (self.there.wait(10) if wait else self.there.is_set()):
            return None
        answer, self.answer, self.busy = self.answer, None, False
        if answer is None:
            raise RuntimeError('the list of trees has stopped')
        return answer

    def close(self):
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()


if __name__ == '__main__':
    trees = Trees(sys.argv[1])
    while True:
        question = sys.stdin.buffer.read(ASK.size)
        if len(question) < ASK.size:
            break
        cores, leaves, near, near_leaves = trees.seen(*ASK.unpack(question))
        sys.stdout.buffer.write(ANSWER.pack(len(cores), near, len(leaves), near_leaves) + cores.tobytes() + leaves.tobytes())
        sys.stdout.buffer.flush()
