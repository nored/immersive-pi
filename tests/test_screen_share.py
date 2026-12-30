import asyncio
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'control-node'), str(ROOT / 'render-node')]
from live_game import GAMES
from h264_label import clean
from screen_share import BEHIND, DELIMITER, SCREENS, Channel, Relay, ScreenRoom, has_keyframe
from test_graphics import egl_context  # noqa: F401

FULL, PART = DELIMITER + b'\xf0\x00\x00\x01\x65full', DELIMITER + b'\xf0\x00\x00\x01\x41part'


def shared(laptops=1):
    room = ScreenRoom()
    for slot in range(laptops):
        room.hang(slot)
    return room


def place(room, slot=0):
    return next(s[1:4] for s in room.state()['screens'] if s[0] == slot)


def go(room, seconds, **stick):
    for _ in range(round(seconds * 60)):
        room.control('a', **stick)
        room.step(1 / 60)


def test_the_screen_moves_grows_and_comes_home():
    room = GAMES['game:screen'](None)
    assert isinstance(room, ScreenRoom) and room.state()['screens'] == []
    go(room, .2, x=1)                                                 # nobody shares: nothing to move
    room.hang(0)
    go(room, .2)
    go(room, 2, x=1)
    az, el, wide = place(room)
    assert az > 250 and el == pytest.approx(-4.9) and wide == pytest.approx(40)
    go(room, 6, x=1)
    assert 0 <= place(room)[0] < 360                       # all the way round
    go(room, 5, y2=1, y=1)
    assert place(room)[1] <= 6 and place(room)[2] <= 84
    go(room, 1)
    go(room, 2, join=True)
    assert place(room) == pytest.approx([180, -4.9, 40], abs=.1)
    go(room, .1)
    go(room, 2, swap=True)
    assert place(room)[0] == pytest.approx(270, abs=.1)    # the next wall


def test_a_small_wobble_of_the_stick_moves_nothing():
    room = shared()
    go(room, 3, x=.1, y=-.1, x2=.05)
    assert place(room) == [180, -4.9, 40]


def test_late_and_slow_projectors_start_with_a_full_picture():
    relay = Channel()
    late, slow = asyncio.Queue(), asyncio.Queue()
    late.waiting = slow.waiting = True
    relay.shows = {'late': late}
    relay.take(PART)
    assert late.empty()
    relay.take(FULL), relay.take(PART)
    assert [late.get_nowait(), late.get_nowait()] == [FULL, PART] and has_keyframe(FULL) and not has_keyframe(PART)
    relay.shows = {'slow': slow}
    relay.take(FULL)
    for _ in range(BEHIND + 5):
        relay.take(PART)
    assert slow.empty() and slow.waiting
    relay.take(FULL)
    assert slow.get_nowait() == FULL


def test_only_the_rooms_own_pis_get_the_picture():
    async def run(ours):
        relay = Relay(lambda address: ours)
        await relay.open('127.0.0.1', 0)
        r, w = await asyncio.open_connection('127.0.0.1', relay.server.sockets[0].getsockname()[1])
        w.write(b'SHOW 2\n')
        await asyncio.sleep(.1)
        relay.channels[1].take(PART), relay.channels[2].take(FULL)
        try:
            return await asyncio.wait_for(r.read(4 + len(FULL)), 1)
        except ConnectionResetError:
            return b''
        finally:
            await relay.close()
    assert asyncio.run(run(True)) == len(FULL).to_bytes(4, 'big') + FULL
    assert asyncio.run(run(False)) == b''


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
def test_a_real_stream_reaches_the_wall(egl_context, tmp_path):
    from gl_pipeline import GLStage
    from roommodel import default_node_entry
    from screen_scene import Feed, ScreenScene
    from test_space_game import pixels
    stream = tmp_path / 'red.h264'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=0xE02020:size=640x360:rate=30:duration=4', '-vf', 'scale=out_color_matrix=bt709:out_range=tv', '-c:v', 'libx264', '-g', '15', '-bf', '0', '-pix_fmt', 'yuv420p',
                    '-colorspace', 'bt709', '-bsf:v', 'h264_metadata=aud=insert', '-f', 'h264', str(stream)], check=True)

    async def run():
        relay = Relay()
        await relay.open('127.0.0.1', 0)
        port = relay.server.sockets[0].getsockname()[1]
        feed = Feed('127.0.0.1', port, 'avdec_h264', slot=1)
        while not relay.channels[1].shows:
            await asyncio.sleep(.02)
        for unit in stream.read_bytes().split(DELIMITER)[1:]:
            relay.channels[1].take(clean(DELIMITER + unit))
            await asyncio.sleep(.01)
        limit = time.monotonic() + 15
        while not feed.count and time.monotonic() < limit:
            await asyncio.sleep(.05)
        await relay.close()
        return feed
    feed = asyncio.run(run())
    assert feed.count, feed.error
    stage = GLStage(64, 32); stage.init_gl(); stage.set_entry(default_node_entry('t'))
    scene = ScreenScene(stage, {'x': .4, 'y': .43, 'w': .2, 'h': .14}, width=640, height=224, feeds=lambda slot: feed)
    scene.update({'t': 0, 'screens': [[1, 180, 0, 30, 1, 0, 0]]})
    scene.draw(0); time.sleep(.6); scene.draw(0)
    picture = pixels(scene).astype(int)
    middle, corner = picture[112, 320, :3], picture[20, 20, :3]
    assert abs(middle - (224, 32, 32)).max() < 14, middle
    assert abs(corner - middle).max() > 60
    red = (picture[112, :, 0] - picture[112, :, 1] > 120).sum() / 640 * 72
    assert red == pytest.approx(30, abs=1)                            # as wide as asked for, in degrees
    bright = corner.sum()
    scene.update({'t': 0, 'screens': []})
    scene.draw(0); time.sleep(.6)
    assert abs(pixels(scene).astype(int)[112, 320, :3] - middle).max() > 60
    scene.update({'t': 0, 'screens': [], 'sign': ['10.0.0.7', '4821', 180, 0, 30], 'german': True})
    scene.draw(0); time.sleep(.6); scene.draw(0)
    time.sleep(1); scene.draw(0); scene.draw(0)
    assert pixels(scene).astype(int)[20, 20, :3].sum() > bright * 1.2      # the landscape is dark only while somebody shares
    row = pixels(scene).astype(int)[:, 200:440, 0]
    assert (row > 190).sum() > 300                                     # address and code
    scene.close(); feed.thread.join(5)
    assert not feed.thread.is_alive()



@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
@pytest.mark.parametrize('extra', [[], ['-tune', 'zerolatency'], ['-profile:v', 'baseline'], ['-color_range', 'pc', '-colorspace', 'smpte170m'], ['-s', '1918x1078']])
def test_every_stream_gets_a_complete_label_and_the_same_picture(tmp_path, extra):
    raw, new = tmp_path / 'a.h264', tmp_path / 'b.h264'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=30:duration=1', '-c:v', 'libx264', '-bf', '0', '-g', '10', '-pix_fmt', 'yuv420p',
                    *extra, '-bsf:v', 'h264_metadata=aud=insert', '-f', 'h264', str(raw)], check=True)
    new.write_bytes(b''.join(clean(DELIMITER + u) for u in raw.read_bytes().split(DELIMITER)[1:]))
    show = lambda f, *what: subprocess.run(what + (str(f),), check=True, capture_output=True, text=True).stdout
    label = show(new, 'ffprobe', '-v', 'error', '-show_entries', 'stream=color_space,color_transfer,color_primaries,color_range,has_b_frames', '-of', 'csv=p=0')
    assert label.count('bt709') == 3 and 'tv' in label and ',0' in label or label.startswith('0')
    pictures = [subprocess.run(['ffmpeg', '-v', 'error', '-i', str(f), '-f', 'rawvideo', '-pix_fmt', 'yuv420p' if 'pc' not in extra else 'gray', '-'], check=True, capture_output=True).stdout for f in (raw, new)]
    if 'pc' not in extra:
        assert pictures[0] == pictures[1] and pictures[0]
    else:
        assert len(pictures[0]) == len(pictures[1])


@pytest.mark.parametrize('first', [0x67, 0x27, 0x47])
def test_the_header_is_found_whatever_its_priority(first):
    from screen_scene import header
    unit = DELIMITER + b'\xf0\x00\x00\x01' + bytes([first]) + b'abc\x00\x00\x01\x68d\x00\x00\x01\x65e'
    assert header(unit) == b'\x00\x00\x01' + bytes([first]) + b'abc' and header(PART) is None


def test_a_whole_screen_fits_on_the_wall_at_the_start():
    _, middle, wide = ScreenRoom.HOME
    half = np.degrees(np.arctan(np.tan(np.radians(wide / 2)) * 9 / 16))
    assert middle + half < 7.8 and middle - half > -17.6


def test_the_page_moves_the_screen_the_short_way_round():
    room = shared()
    room.steer(0, {'wall': 270}); go(room, 2)
    assert place(room)[0] == pytest.approx(270, abs=.1)
    room.steer(0, {'wall': 0}); go(room, .3)
    assert 270 < place(room)[0] < 360                      # onwards, not back past the front
    room.steer(0, {'home': True}); go(room, 2)
    assert place(room) == pytest.approx([180, -4.9, 40], abs=.1)
    room.steer(0, {'move': [-1, 0, 1]}); go(room, 1)
    az, _, wide = place(room)
    assert az < 160 and wide > 45
    room.steer(0, {'move': [0, 0, 0]}); go(room, 1)
    resting = place(room)
    go(room, 1)
    assert place(room) == pytest.approx(resting, abs=.1)


def test_every_laptop_gets_its_own_wall():
    room = shared(SCREENS)
    go(room, 1)
    assert [place(room, n)[0] for n in range(4)] == [180, 270, 90, 0] and room.state()['sign'] == []
    room.steer(1, {'wall': 180}); go(room, 1)
    assert place(room, 1)[0] == 270                                   # the front is taken
    room.take_down(0)
    assert room.free_wall() == 180 and room.taken(1) == [90, 0]
    room.steer(1, {'wall': 180}); room.steer(2, {'move': [1, 0, 0]}); go(room, .5)
    assert place(room, 2)[0] > 91 and place(room, 3)[0] == 0          # everybody moves only their own
    room.hang(0); go(room, 1)
    assert place(room, 0)[0] == 270
    room.steer(3, {'home': True}); room.steer(1, {'home': True}); go(room, 1)
    assert room.hung[1].goal[0] % 90 == 0 and abs(place(room, 1)[0] - 270) > 60   # somebody sits on its first wall


class Still:
    """A feed with one finished picture in one brightness."""
    def __init__(self, level):
        self.latest = 1, 320, 180, [np.full((180, 320), level, np.uint8), np.full((90, 320), 128, np.uint8)]
        self.closed = False

    def close(self):
        self.closed = True


def test_a_projector_shows_two_screens_and_fetches_only_the_near_ones(egl_context):
    from gl_pipeline import GLStage
    from roommodel import default_node_entry
    from screen_scene import ScreenScene
    from test_space_game import pixels
    stage = GLStage(64, 32); stage.init_gl(); stage.set_entry(default_node_entry('t'))
    made = {}
    def feeds(slot):
        made.setdefault(slot, []).append(Still(235 if slot == 0 else 126))
        return made[slot][-1]
    scene = ScreenScene(stage, {'x': .4, 'y': .43, 'w': .2, 'h': .14}, width=720, height=252, feeds=feeds)      # 144 to 216 degrees
    def show(*screens):
        scene.update({'t': 0, 'screens': [[n, az, 0, 20, 1, 0, 0] for n, az in screens]})
        scene.draw(0); time.sleep(.65); scene.draw(0); time.sleep(.65); scene.draw(0)
        return pixels(scene).astype(int)[126, :, :3]
    row = show((0, 165), (1, 195), (2, 0))
    assert abs(row[210] - 255).max() < 6 and abs(row[510] - 127).max() < 8, (row[210], row[510])
    assert sorted(made) == [0, 1] and row[360].max() < 200            # number 2 hangs behind this projector
    row = show((0, 176), (1, 184))                                    # one on top of the other
    assert abs(row[250] - 255).max() < 25 and abs(row[420] - 127).max() < 8
    show((0, 176), (1, 280))
    limit = time.monotonic() + 3
    while not made[1][0].closed and time.monotonic() < limit:
        time.sleep(.02)
    assert made[1][0].closed and not made[0][0].closed
    row = show((0, 176), (1, 195))
    assert len(made[1]) == 2 and abs(row[510] - 127).max() < 8        # fetched again
    scene.close()


def test_a_projector_that_joins_gets_a_full_picture_at_once():
    async def run():
        sent = []
        class Laptop:
            async def send(self, text):
                sent.append(text)
        relay = Relay()
        relay.channels[3].sender = Laptop()
        await relay.open('127.0.0.1', 0)
        lines = [await asyncio.open_connection('127.0.0.1', relay.server.sockets[0].getsockname()[1]) for _ in range(3)]
        for _, w in lines:
            w.write(b'SHOW 3\n')
        await asyncio.sleep(.4)
        for _, w in lines:
            w.close()
        await relay.close()
        return sent
    assert asyncio.run(run()) == ['{"key": true}']
