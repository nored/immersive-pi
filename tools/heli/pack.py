"""Baked pictures of the heath -> files a projector Pi loads in a moment.  pack.py <work folder> <out folder> [tiles | trees]"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

work, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
etc = Path(tempfile.gettempdir()) / 'heli-etc1'
subprocess.run(['clang', '-O3', '-o', etc, Path(__file__).with_name('etc1.c')], check=True)


def compress(bgr, path):
    h, w = bgr.shape[:2]
    raw = path.with_suffix('.rgb')
    bgr[..., ::-1].tofile(raw)
    subprocess.run([etc, str(w), str(h), raw, path], check=True)
    raw.unlink()


def seen_from_the_side(bgr):
    """From above you look between the flowers onto the stems; a pilot looks across them."""
    f = bgr.astype(np.float32) / 255
    v = f.max(-1, keepdims=True)
    f = f * (np.clip(v, .02, 1) ** -.34)
    pink = np.clip((np.minimum(f[..., 0], f[..., 2]) - f[..., 1]) * 6, 0, 1)[..., None]
    f = f * (1 + pink * np.float32((.10, .12, .16)))
    grey = f.mean(-1, keepdims=True)
    return np.clip((grey + (f - grey) * (1 - .34 * pink)) * 255, 0, 255).astype(np.uint8)


def ground(tile):
    path = work / f'baked/ground-{tile:02d}.png'
    if path.exists():
        compress(seen_from_the_side(cv2.imread(str(path))), out / f'ground-{tile:02d}.etc')
        return tile


only = sys.argv[3] if len(sys.argv) > 3 else ''
tiles = [] if only == 'trees' else [int(t) for t in only.split(',')] if only else range(20)
with ThreadPoolExecutor(3) as pool:
    print('ground', [t for t in pool.map(ground, tiles) if t is not None])

# The country around: the same colours as the baked middle, compared where both exist.
if only != 'trees':
    far = cv2.resize(cv2.imread(str(work / 'wide3.jpg')), (4096, 4096), interpolation=cv2.INTER_AREA).astype(np.float32)
    pairs = []
    for path in sorted((work / 'baked').glob('ground-*.png')):
        c, r = int(path.stem[-2:]) % 4, int(path.stem[-2:]) // 4
        x, y, n = (7000 + c * 800) * .256, (16000 - 6000 - (r + 1) * 800) * .256, 800 * .256
        if c < 3 and r < 4:
            a = cv2.resize(far[int(y):int(y + n), int(x):int(x + n)], (64, 64), interpolation=cv2.INTER_AREA)
            b = cv2.resize(seen_from_the_side(cv2.imread(str(path))), (64, 64), interpolation=cv2.INTER_AREA)
            pairs.append((a.reshape(-1, 3), b.astype(np.float32).reshape(-1, 3)))
    a, b = (np.concatenate(p) for p in zip(*pairs))
    far = np.clip((far - a.mean(0)) * np.clip(b.std(0) / a.std(0), .7, 1.3) + b.mean(0), 0, 255).astype(np.uint8)
    compress(far, out / 'far.etc')

# Heights every ten metres: bare ground in the middle, treetops outside.
w = np.load(work / 'wide.npz')
heights = np.where(np.isfinite(w['dom']), np.maximum(w['dom'], w['dgm']), w['dgm']).astype(np.float32)
heights = cv2.GaussianBlur(heights, (0, 0), .6)
heights[600:1000, 700:1000] = w['dgm'][600:1000, 700:1000]
heights.astype('<f4').tofile(out / 'heights.f32')


def height(e, n):
    x, y = np.clip((e + 7000) / 10 - .5, 0, 1598), np.clip((10000 - n) / 10 - .5, 0, 1598)
    i, j = y.astype(int), x.astype(int)
    u, v = x - j, y - i
    return (heights[i, j] * (1 - u) + heights[i, j + 1] * u) * (1 - v) + (heights[i + 1, j] * (1 - u) + heights[i + 1, j + 1] * u) * v


# Trees: pictures from eight sides, and where each one stands.
models = sorted({int(p.stem.split('-')[1]) for p in (work / 'baked').glob('tree-*-7.png')})
atlas = np.zeros((len(models) * 256, 2048, 4), np.uint8)
for row, model in enumerate(models):
    for view in range(8):
        atlas[row * 256:row * 256 + 256, view * 256:view * 256 + 256] = cv2.imread(str(work / f'baked/tree-{model:03d}-{view}.png'), cv2.IMREAD_UNCHANGED)
colour, alpha = atlas[..., :3].astype(np.float32), atlas[..., 3:].astype(np.float32) / 255
spread = cv2.GaussianBlur(colour * alpha, (0, 0), 6) / (cv2.GaussianBlur(alpha, (0, 0), 6)[..., None] + 1e-3)    # no dark rims
leaves = np.clip(np.where(alpha > .9, colour, spread), 0, 255) / 255


def closed_crown(solid):
    return cv2.morphologyEx(np.pad(solid, 16), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))[16:-16, 16:-16]


def fill_gaps(picture, solid):
    """Where a crown lets light through, more leaves of the same tree lie behind, in the shade."""
    rng, missing = np.random.default_rng(1), solid == 0
    for reach in (10, 16, 24, 36, 56, 90):
        for dy, dx in rng.integers(-reach, reach + 1, (14, 2)):
            shift = np.float32([[1, 0, dx], [0, 1, dy]])
            take = missing & (cv2.warpAffine(solid, shift, (256, 256)) > 0)
            picture[take] = cv2.warpAffine(picture, shift, (256, 256), flags=cv2.INTER_NEAREST)[take] * .68
            missing &= ~take
    return picture


for y in range(0, len(atlas), 256):
    for x in range(0, 2048, 256):
        solid = (alpha[y:y + 256, x:x + 256, 0] > .9).astype(np.uint8)
        gaps = closed_crown((alpha[y:y + 256, x:x + 256, 0] > .43).astype(np.uint8)) > 0
        full = fill_gaps(leaves[y:y + 256, x:x + 256].copy(), solid)
        leaves[y:y + 256, x:x + 256][gaps] = full[gaps]
atlas[..., :3] = np.clip(leaves ** .74 * 1.08 * 255, 0, 255)                      # as bright as the trees in the full calculation
levels = [atlas[..., [2, 1, 0, 3]]]
while levels[-1].shape[0] > 4 * len(models):
    small = cv2.resize(levels[-1], None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    keep = (levels[0][..., 3] > 110).mean()
    a = small[..., 3].astype(np.float32)
    gain = min((g for g in np.arange(1, 3.2, .1)), key=lambda g: abs((a * g > 110).mean() - keep))            # far trees stay as dense
    small[..., 3] = np.clip(a * gain, 0, 255)
    levels.append(small)
with open(out / 'trees.rgba', 'wb') as f:
    for level in levels:
        f.write(level.tobytes())


def outlines(alpha):
    """Two shapes for one tree picture, as x, y from the lower left: a solid core that hides what is behind it
    (its middle and 8 corners) and a tight frame of 8 corners around every leaf."""
    solid = (alpha > 110).astype(np.uint8)
    ys, xs = np.nonzero(solid)
    if not len(xs):
        return np.zeros((17, 2), np.float32)
    ways = np.arange(8) * np.pi / 4 + np.pi / 8
    normal = np.stack([np.cos(ways), np.sin(ways)], 1)
    points = np.stack([xs + .5, ys + .5], 1)
    reach = (points @ normal.T).max(0) + 1.5
    frame = [np.linalg.solve(np.stack([normal[i], normal[(i + 1) % 8]]), [reach[i], reach[(i + 1) % 8]]) for i in range(8)]
    closed = closed_crown(solid)
    room = cv2.distanceTransform(np.pad(closed, 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
    cy, cx = np.unravel_index(room.argmax(), room.shape)
    steps, rays = np.arange(0, 256, .5), []
    for way in np.arange(8) * np.pi / 4:
        x, y = cx + .5 + np.cos(way) * steps, cy + .5 + np.sin(way) * steps
        inside = (x >= 0) & (x < 256) & (y >= 0) & (y < 256)
        inside[inside] = closed[y[inside].astype(int), x[inside].astype(int)] > 0
        rays.append(steps[np.argmin(inside)] if not inside.all() else steps[-1])
    rays = np.array(rays) * .94
    while True:                                                       # no corner may cut through open air
        core = [(cx + .5 + np.cos(a) * r, cy + .5 + np.sin(a) * r) for a, r in zip(np.arange(8) * np.pi / 4, rays)]
        drawn = cv2.fillPoly(np.zeros_like(closed), [np.round(np.array(core) - .5).astype(np.int32)], 1)
        if closed[drawn > 0].mean() > .985 or rays.max() < 3:
            break
        for k in range(8):                                            # shorten the side that sticks out most
            side = cv2.fillPoly(np.zeros_like(closed), [np.round(np.array([(cx + .5, cy + .5), core[k], core[(k + 1) % 8]]) - .5).astype(np.int32)], 1)
            if closed[side > 0].mean() < .985:
                rays[[k, (k + 1) % 8]] *= .95
    core = [(cx + .5, cy + .5)] + core
    shape = np.clip(np.float32(core + frame) / 256, 0, 1)
    shape[:, 1] = 1 - shape[:, 1]
    return shape


shapes = np.stack([outlines(levels[0][row * 256:row * 256 + 256, view * 256:view * 256 + 256, 3]) for row in range(len(models)) for view in range(8)])
shapes.astype('<f4').tofile(out / 'shapes.f32')                                   # one row for each model and side
kinds = json.loads((work / 'models.json').read_text())
by_kind = {k: [models.index(m) for m in kinds[str(k)] if m in models] for k in range(6)}
t = np.load(work / 'trees2.npy')
near = (t[:, 0] > -700) & (t[:, 0] < 3700) & (t[:, 1] > -700) & (t[:, 1] < 4700)
t = t[near]
rng = np.random.default_rng(5)
row = np.zeros(len(t), np.float32)
for k, choices in by_kind.items():
    here = t[:, 4] == k
    row[here] = rng.choice(choices or by_kind[0], here.sum())
up = height(t[:, 0], t[:, 1])
inside = (t[:, 0] > 0) & (t[:, 0] < 3000) & (t[:, 1] > 0) & (t[:, 1] < 4000)
up = np.where(inside, up, t[:, 2]) - .15
count, _, _ = np.histogram2d(t[:, 0], t[:, 1], bins=(110, 135), range=((-700, 3700), (-700, 4700)))
dense = np.clip(count[((t[:, 0] + 700) / 40).astype(int), ((t[:, 1] + 700) / 40).astype(int)] / 12, 0, 1)
cell = ((t[:, 1] + 700) // 100).astype(int) * 44 + ((t[:, 0] + 700) // 100).astype(int)
order = np.lexsort((rng.random(len(t)), cell))
table = np.stack([t[:, 0], t[:, 1], up, t[:, 3], row, dense * .999 + 2 * rng.integers(0, 8, len(t))], 1).astype('<f4')[order]
table.tofile(out / 'trees.f32')
first = np.searchsorted(cell[order], np.arange(44 * 54 + 1))
first.astype('<i4').tofile(out / 'cells.i32')
if only != 'trees':
    compress(cv2.imread(str(work / 'baked/sky.png')), out / 'sky.etc')
(out / 'world.json').write_text(json.dumps({'models': len(models), 'levels': len(levels), 'trees': len(t)}))
print('models', models, 'trees', len(t), 'atlas', atlas.shape, 'size MB', sum(f.stat().st_size for f in out.iterdir()) >> 20)
