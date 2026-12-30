#!/usr/bin/env python3
"""Split an ordinary equirectangular 360 film into one plain crop per projector.

The crops contain no warp and no blending. Each Pi applies the room geometry
live, so a new calibration needs no new film as long as every projector still
looks inside its crop (--margin). The middle of the film is the front wall.
"""
import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import subprocess

RATE = Fraction(521875, 17451)       # half the measured 1280x800 display refresh
# The Pi's decoder refuses streams tagged with the older SMPTE 170M colours.
COLOUR = ('scale=out_color_matrix=bt709:out_range=tv,'
          'setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv')


def probe(path):
    data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=width,height,nb_frames,avg_frame_rate,color_space:format=duration', '-of', 'json', str(path)]))
    return data['streams'][0] | {'duration': float(data['format']['duration'])}


def crop_for(region, width, height, margin):
    """Even pixel crop around a source region; x may run past the film's right edge."""
    x0 = math.floor((region['x'] - margin / 360) * width / 2) * 2
    x1 = math.ceil((region['x'] + region['w'] + margin / 360) * width / 2) * 2
    y0 = max(0, math.floor((region['y'] - margin / 180) * height / 2) * 2)
    y1 = min(height, math.ceil((region['y'] + region['h'] + margin / 180) * height / 2) * 2)
    return x0, y0, x1 - x0, y1 - y0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('film', type=Path)
    p.add_argument('--room-model', type=Path, required=True)
    p.add_argument('--outdir', type=Path, required=True)
    p.add_argument('--name', required=True)
    p.add_argument('--projection', choices=('equirect', 'eac'), default='equirect', help='eac is the YouTube cube layout')
    p.add_argument('--margin', type=float, default=4, help='degrees of extra picture on each side')
    p.add_argument('--crf', type=int, default=19)
    a = p.parse_args()
    info = probe(a.film)
    width, height = info['width'], info['height']
    if width != 2 * height:
        p.error('an equirectangular 360 film has to be twice as wide as high')
    nodes = json.loads(a.room_model.read_text())
    nodes = {n['node']: n['source_region'] for n in (nodes['nodes'] if isinstance(nodes, dict) else nodes)}
    manifest = a.outdir / f'{a.name}.immersive.json'
    if manifest.exists():
        p.error(f'{manifest} already exists')
    a.outdir.mkdir(parents=True, exist_ok=True)
    graph, outputs, assets = [], [], {}
    unwrap = f'v360=eac:e:w={width}:h={height},' if a.projection == 'eac' else ''
    graph.append(f'[0:v]fps={RATE.numerator}/{RATE.denominator},{unwrap}split=2[a][b];[a][b]hstack,split={len(nodes)}'
                 + ''.join(f'[s{i}]' for i in range(len(nodes))))
    for i, (node, region) in enumerate(nodes.items()):
        x, y, w, h = crop_for(region, width, height, a.margin)
        if w > 1920 or h > 1080:
            p.error(f'{node}: crop {w}x{h} is larger than the Pi H.264 decoder accepts')
        turn = x // width
        file = a.outdir / f'{a.name}-{node}.mp4'
        graph.append(f'[s{i}]crop={w}:{h}:{x - turn * width}:{y},{COLOUR},setsar=1[v{i}]')
        outputs += ['-map', f'[v{i}]', '-an', '-c:v', 'libx264', '-preset', 'veryfast',
                    '-crf', str(a.crf), '-maxrate', '12M', '-bufsize', '12M', '-profile:v', 'high', '-bf', '0', '-g', '60', '-pix_fmt', 'yuv420p',
                    '-video_track_timescale', str(RATE.numerator), '-movflags', '+faststart', str(file)]
        assets[node] = {'file': file.name, 'width': w, 'height': h,
                        'region': {'x': x / width, 'y': y / height, 'w': w / width, 'h': h / height}}
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-n', '-i', str(a.film),
                    '-filter_complex', ';'.join(graph), *outputs], check=True)
    frames = None                    # the picture's own length; a sound track may be longer
    for node, asset in assets.items():
        path = a.outdir / asset['file']
        out = probe(path)
        frames = frames or int(out['nb_frames'])
        if (out['width'], out['height'], int(out['nb_frames'])) != (asset['width'], asset['height'], frames):
            raise SystemExit(f'{node}: unexpected output {out}')
        asset['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(json.dumps({'format': 'immersive-tiled-v1', 'fps_num': RATE.numerator,
                                    'fps_den': RATE.denominator, 'frames': frames, 'nodes': assets}, indent=2) + '\n')
    print(manifest, frames, 'frames')


if __name__ == '__main__':
    main()
