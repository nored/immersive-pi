"""Baked pictures of the heath -> files a projector Pi loads in a moment.  pack.py <work folder> <out folder> [tiles]"""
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


tiles = [int(t) for t in sys.argv[3].split(',')] if len(sys.argv) > 3 else range(20)
with ThreadPoolExecutor(3) as pool:
    print('ground', [t for t in pool.map(ground, tiles) if t is not None])

# The country around: the same colours as the baked middle, compared where both exist.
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
sky = cv2.imread(str(work / 'baked/sky.png'))
compress(sky, out / 'sky.etc')
(out / 'world.json').write_text(json.dumps({'models': len(models), 'levels': len(levels), 'trees': len(t)}))
print('models', models, 'trees', len(t), 'atlas', atlas.shape, 'size MB', sum(f.stat().st_size for f in out.iterdir()) >> 20)
