"""The crew game: rules, controller input and the picture on neighbouring walls."""
import asyncio
import ctypes
import json
import math
import struct
import types

import numpy as np
import pytest

from test_graphics import egl_context  # noqa: F401
from space_game import SHIP_R, SpaceGame, direction


def fly(game, seconds, **pads):
    for _ in range(int(seconds * 60)):
        for key, pad in pads.items():
            game.control(key, **pad)
        game.step(1 / 60)


def rock(game, x, y, z, size=1, **v):
    body = {'id': game._id(), 'size': size, 'x': x, 'y': y, 'z': z, 'vx': 0., 'vy': 0., 'vz': 0., **v}
    game.rocks.append(body)
    return body


def quiet(game):
    game.rocks.clear()
    game._route = lambda: None
    game.spawn_in = 1e9


def test_first_player_flies_and_the_next_ones_shoot():
    game = SpaceGame(1)
    assert game.phase == 'wait' and game.state()['texts']
    for key in 'abcde':
        game.control(key, fire=True)
    assert [p['role'] for p in game.crew_list().values()] == ['pilot', 'gunner', 'gunner', 'gunner']
    assert len({p['colour'] for p in game.crew_list().values()}) == 4 and game.phase == 'fly'


def test_pilot_dodges_a_rock_on_collision_course():
    for steer, hull in ((0, 92), (1, 100)):
        game = SpaceGame(1)
        game.control('pilot', join=True); game.control('gunner', join=True)
        quiet(game); r = rock(game, 0, 0, 80)
        assert game.danger(r) is not None
        fly(game, 4, pilot={'x': steer})
        assert game.hull == hull


def test_gunner_aims_all_around_and_big_rocks_break():
    game = SpaceGame(1)
    game.control('pilot', join=True); game.control('gunner', join=True)
    quiet(game); r = rock(game, -60, 0, -60, size=3)
    az, el, _ = direction(r['x'], r['y'], r['z'])
    assert az == pytest.approx(45)                       # behind on the left
    game.crew['gunner']['aim'] = [az, el]
    fly(game, 1 / 60, gunner={'fire': True})
    assert game.score == 10 and [x['size'] for x in game.rocks] == [2, 2]
    assert game.state()['beams'][0][5] == 1


def test_pilot_alone_gets_an_automatic_gun_and_can_hand_over_the_helm():
    game = SpaceGame(1)
    game.control('a', join=True)
    quiet(game); rock(game, 0, 0, 120)
    fly(game, 2, a={'fire': True})
    assert game.score == 40 and game.hull == 100
    game.control('b', join=True)
    game.control('a'); game.control('a', swap=True); game.control('a', swap=True)
    assert game.crew_list()['b']['role'] == 'pilot' and game.crew_list()['a']['role'] == 'gunner'


def test_alone_left_stick_flies_and_right_stick_aims():
    game = SpaceGame(1)
    game.control('a', join=True)
    quiet(game)
    fly(game, 1, a={'x': 1, 'y2': .0, 'x2': .8})
    assert game.speed[0] > 25 and 200 < game.crew['a']['aim'][0] < 300
    aim = game.crew['a']['aim'][0]
    fly(game, 1, a={'x': -1})
    assert game.speed[0] < -20 and game.crew['a']['aim'][0] == aim       # steering never moves the cross
    fly(game, 4, a={})
    assert game.crew['a']['aim'][0] == pytest.approx(180)                # the gun takes over again
    game.control('b', join=True)
    aim = game.crew['b']['aim'][0]
    fly(game, .5, b={'x': 1})
    assert game.crew['b']['aim'][0] > aim


def steer_to(game, gate):
    """What the display tells the pilot: put the wings on the ring."""
    want = [gate[k] / max(gate['z'], 1) * game.speed[2] for k in 'xy']
    return {'x': max(-1, min(1, (want[0] - game.speed[0]) / 12 + want[0] / 32)),
            'y': max(-1, min(1, (want[1] - game.speed[1]) / 8 + want[1] / 16))}


def test_wings_on_the_ring_flies_through_and_leads_to_the_next_sector():
    for seed in range(5):
        game = SpaceGame(seed)
        game.control('a', join=True)
        game.spawn_in = 1e9
        fought = False
        for _ in range(60 * 90):
            game.rocks.clear()
            fought |= game.boss is not None
            ahead = [g for g in game.gates if g['z'] > 0]
            game.control('a', **(steer_to(game, ahead[0]) if ahead else {}))
            game.step(1 / 60)
        assert fought and game.sector >= 2 and game.streak >= 5  # every ring can be reached, its cannon beats the monster


def test_flying_straight_misses_rings_and_stays_in_the_first_sector():
    game = SpaceGame(2)
    game.control('a', join=True)
    game.spawn_in = 1e9
    for _ in range(60 * 30):
        game.rocks.clear(); game.control('a', join=True); game.step(1 / 60)
    assert game.sector == 1 and any(g['z'] > 0 for g in game.gates)


def test_dodge_advice_avoids_the_rock_and_its_neighbour():
    for other, bad in ((14, (1, 0)), (-14, (-1, 0))):
        game = SpaceGame(1)
        game.control('a', join=True)
        quiet(game)
        assert game._advice() is None
        rock(game, 0, 0, 70, size=2); rock(game, other, 0, 60, size=3); rock(game, other * 2.4, 0, 60, size=3)
        way = game._advice()
        assert way is not None and way != bad
        fly(game, 3, a={'x': way[0], 'y': way[1]})
        assert game.hull == 100


@pytest.mark.parametrize('sector', [1, 2, 3, 6])
def test_gunner_beats_the_monster_wherever_it_goes(sector):
    game = SpaceGame(4)
    game.control('pilot', join=True); game.control('gunner', join=True)
    quiet(game)
    game.sector = sector
    game._monster()
    kind, spat, walls = game.boss['kind'], 0, set()
    for _ in range(60 * 90):
        if game.boss is None:
            break
        spat = max(spat, sum(r['size'] == 4 for r in game.rocks))
        walls.add(int(game.boss['az'] // 90))
        aim = game.crew['gunner']['aim']
        dx, dy = (game.boss['az'] - aim[0] + 180) % 360 - 180, game.boss['el'] - aim[1]
        game.control('gunner', x=max(-1, min(1, dx / 8)), y=max(-1, min(1, dy / 8)), fire=True)
        game.control('pilot', join=True)
        game.hull = 100
        game.step(1 / 60)
    assert game.boss is None and game.sector == sector + 1 and game.score >= 500 * sector and spat
    assert kind == (sector - 1) % 3 and (sector < 6 or len(walls) == 4)
    assert not any(r['size'] == 4 for r in game.rocks)


def test_monster_fight_starts_at_the_monster_again_after_a_loss():
    game = SpaceGame(1, monster_first=True)
    assert game.phase == 'wait' and game.boss is None
    game.control('a', join=True)
    assert game.boss
    game.hull, game.phase, game.phase_at, game.boss = 0, 'lost', game.time, None
    fly(game, 9, a={}); fly(game, .1, a={'fire': True})
    assert game.phase == 'fly' and game.boss


def test_monster_spit_can_be_dodged_and_hurts_otherwise():
    hulls = []
    for steer in (0, 1):
        game = SpaceGame(1)
        game.control('a', join=True); game.control('b', join=True)
        quiet(game)
        game._monster()
        fly(game, 3.05)
        game.boss['spit'] = 0
        fly(game, 1 / 60)
        game.boss['spit'] = 1e9
        fly(game, 4, a={'x': steer})
        hulls.append(game.hull)
    assert hulls == [91, 100]


def demo_round(seed, minutes=6):
    """Monsters beaten, and whether the ship was lost, while nobody plays."""
    game = SpaceGame(seed)
    fly(game, 20.1)
    assert game.demo and game.phase == 'fly' and len(game.crew) == 3
    for _ in range(int(minutes * 3600)):
        game.step(1 / 60)
        assert game.demo                                     # never stops on its own
        if game.phase == 'lost':
            beaten = game.sector - 1
            fly(game, 7.1)
            assert game.phase == 'wait' and not game.crew    # the invitation, then the next demo
            fly(game, 20.1)
            assert game.demo and game.sector == 1
            return beaten, True
    return game.sector - 1, False


def test_computer_crew_plays_on_mostly_wins_and_sometimes_loses():
    rounds = [demo_round(seed) for seed in range(12)]
    beaten, lost = sum(r[0] for r in rounds), sum(r[1] for r in rounds)
    assert lost >= 1 and beaten > 5 * lost, rounds
    assert any(not r[1] for r in rounds), rounds


def test_a_person_takes_over_from_the_computer_at_once():
    game = SpaceGame(1)
    fly(game, 40, idle={})
    assert game.demo and (any('CONTROLLER' in t[0] for t in game.state()['texts']) or game.time % 6 >= 4.5)
    game.control('guest', join=True)
    assert not game.demo and list(game.crew) == ['guest'] and game.score == 0 and game.phase == 'fly' and game.hull == 100


def test_lost_ship_starts_again_and_an_empty_room_returns_to_the_invitation():
    game = SpaceGame(1)
    game.control('a', join=True)
    game.hull = 5
    quiet(game); rock(game, 0, 0, 10)
    fly(game, 1)
    assert game.phase == 'lost'
    fly(game, 7)
    assert game.phase == 'board'                             # nothing scored: straight to the list
    fly(game, 2, a={}); fly(game, .1, a={'fire': True})
    assert game.phase == 'fly' and game.hull == 100 and not game.demo
    game.leave('a'); fly(game, .1)
    assert game.phase == 'wait'


def lose(game, points):
    game.score, game.hull, game.boss = points, 0, None
    game._crashes()
    fly(game, 7.2, a={})


def spell(game, word):
    """What a player does: turn the letter, press A."""
    from space_game import WHEEL
    for letter in word:
        for _ in range(60 * 20):
            if WHEEL[game.entry['at']] == letter:
                break
            game.control('a', y=-1); game.step(1 / 60)
        assert WHEEL[game.entry['at']] == letter
        fly(game, .1, a={}); fly(game, .05, a={'fire': True}); fly(game, .1, a={})


def test_name_is_written_with_the_stick_and_stays_on_the_list_for_good(tmp_path):
    from leaderboard import Leaderboard
    day = ['2026-12-28']
    path = tmp_path / 'state' / 'board.json'
    board = Leaderboard(path, lambda: day[0])
    board.add('OLDCREW', 5000, 4, 2)
    day[0] = '2026-12-29'
    game = SpaceGame(1, board=board)
    game.control('a', join=True); game.control('b', join=True)
    lose(game, 1230)
    assert game.phase == 'name' and any('PLACE 2 OF ALL TIME' in t[0] for t in game.state()['texts'])
    fly(game, 1, a={})
    spell(game, 'ZX')
    fly(game, .4, a={'x': -1}); fly(game, .1, a={})               # left takes the X back
    assert game.entry['name'] == 'Z'
    spell(game, 'OE')
    fly(game, .1, a={'join': True})
    assert game.phase == 'board'
    assert [e['name'] for e in board.best()] == ['OLDCREW', 'ZOE'] and board.changed
    board.save()
    assert [e['name'] for e in Leaderboard(path, lambda: day[0]).best()] == ['OLDCREW', 'ZOE']
    texts = game.state()['texts']
    assert ['2 ZOE        1230', 180, 3.7 - 1.75, 1.2, 6] in texts and not any('TODAY' in t[0] for t in texts)
    fly(game, 16, a={})
    assert game.phase == 'wait' and any('ZOE' in t[0] for t in game.state()['texts'])


def test_name_entry_never_blocks_the_room():
    game = SpaceGame(1)
    game.control('a', join=True)
    lose(game, 300)
    assert game.phase == 'name'
    fly(game, 46, a={})
    assert game.phase == 'board' and game.board.best()[0]['name'] == 'CREW'
    game.control('a', fire=True)


def test_list_never_forgets_and_shows_the_best_eight(tmp_path):
    from leaderboard import Leaderboard
    path = tmp_path / 'board.json'
    board = Leaderboard(path, today=lambda: 'd')
    for score in range(10, 2010, 10):
        board.add('X', score, 1, 1)
    board.save()
    again = Leaderboard(path)
    assert len(again.entries) == 200 and [e['score'] for e in again.best()] == list(range(2000, 1920, -10))
    assert again.rank(100) == 192 and again.rank(0) is None and again.rank(9999) == 1
    mine = again.add('LATE', 55, 1, 1)                 # not among the best, but shown to the one who just played
    rows = again.rows(mine=[mine])
    assert len(rows) == 8 and rows[-1] == (196, mine) and rows[6][0] == 7
    assert [place for place, _ in again.rows()] == list(range(1, 9))


def test_damaged_list_comes_back_from_its_copy_and_old_files_still_work(tmp_path):
    from leaderboard import Leaderboard
    path = tmp_path / 'board.json'
    path.write_text('[{"name": "DANTE", "score": 9431, "sector": 3, "crew": 2, "day": "2026-12-28"}]')
    board = Leaderboard(path)
    board.add('ZOE', 10, 1, 1); board.save()
    path.write_text('{broken')
    again = Leaderboard(path)
    assert [e['name'] for e in again.best()] == ['DANTE', 'ZOE'] and list(tmp_path.glob('board.json.damaged-*'))
    again.save()
    assert len(Leaderboard(path).entries) == 2


def test_points_belong_to_the_player_who_earned_them_and_the_demo_never_scores():
    game = SpaceGame(1)
    game.control('a', join=True); game.control('b', join=True)
    quiet(game); r = rock(game, 0, 0, 90)
    game.crew['b']['aim'] = [180, 0]
    fly(game, 1 / 60, b={'fire': True})
    assert game.crew['b']['points'] == 40 and game.crew['a']['points'] == 0 and game.score == 40
    assert any(t[0] == '+40' for t in game.state()['texts'])
    demo = SpaceGame(1); fly(demo, 60)
    demo.hull = 0; demo._crashes(); fly(demo, 8)
    assert demo.phase == 'wait' and demo.board.entries == []


def test_long_run_stays_bounded_and_fits_one_message():
    game = SpaceGame(3)
    pads = {k: {'x': math.cos(i), 'y': math.sin(i), 'fire': True} for i, k in enumerate('abcd')}
    for _ in range(12):
        fly(game, 15, **pads)
        assert len(game.rocks) <= 60 and all(math.isfinite(r['x']) for r in game.rocks)
        assert len(json.dumps(game.state())) < 16000


def test_gamepad_events_become_stick_and_buttons():
    from gamepad import Pad
    pad = Pad.__new__(Pad)
    pad.left_trigger = 2
    pad.axes, pad.keys, pad.keymap, pad.trigger, pad.right, pad.ranges = {}, set(), None, 5, (3, 4), {0: (-32768, 32767), 1: (-32768, 32767), 5: (0, 1023)}
    assert pad.state() == {'x': 0, 'y': 0, 'x2': 0, 'y2': 0, 'fire': False, 'throw': False, 'drift': False, 'gas': False, 'brake': False, 'join': False, 'swap': False, 'menu': False, 'language': False}
    for event in ((3, 0, 32767), (3, 1, -32768), (3, 5, 1000), (1, 308, 1)):
        pad.event(*event)
    state = pad.state()
    assert state['x'] == pytest.approx(1) and state['y'] == pytest.approx(1) and state['fire'] and state['swap']
    assert state['throw'] and not state['gas'] and not state['drift']         # the right trigger throws, A is gas, B brakes
    pad.event(1, 311, 1); assert pad.state()['drift']; pad.event(1, 311, 0)
    pad.event(3, 5, 0); pad.event(1, 307, 1)
    assert pad.state()['language']                              # X also switches the language while nobody drives
    assert not pad.state()['throw'] and not pad.state()['drift'] and not pad.state()['fire']
    pad.event(1, 304, 1); pad.event(1, 305, 1)
    assert pad.state()['gas'] and pad.state()['brake'] and not pad.state()['join']


def test_bluetooth_right_stick_is_not_the_trigger():
    from gamepad import ABS_GAS, OLD_KEYS, Pad
    pad = Pad.__new__(Pad)
    pad.axes, pad.keys, pad.keymap, pad.trigger, pad.right = {}, set(), None, ABS_GAS, (2, 5)
    pad.left_trigger = 10
    pad.ranges = {0: (0, 65535), 1: (0, 65535), 5: (0, 65535), 9: (0, 1023)}
    for event in ((3, 0, 32768), (3, 1, 32768), (3, 5, 65535)):
        pad.event(*event)
    assert not pad.state()['fire'] and abs(pad.state()['x']) < .01 and pad.state()['y2'] == -1
    pad.event(3, 9, 900)
    assert pad.state()['fire']
    pad.keymap = OLD_KEYS
    pad.event(1, 307, 1)
    assert pad.state()['swap']


def test_controller_that_is_not_a_gamepad_is_ignored(tmp_path):
    from gamepad import Gamepads
    (tmp_path / 'event0').write_bytes(struct.pack('llHHi', 0, 0, 1, 304, 1))
    pads = Gamepads(tmp_path)
    pads.scan()
    assert pads.read() == ({}, [])


@pytest.fixture
def master(tmp_path):
    import controller as module
    from roommodel import RoomModel
    room = RoomModel(tmp_path / 'room.json')
    for i in range(2):
        room.ensure_node(f'node-{i}')
        room.update_field(f'node-{i}', 'source_region', {'x': .4 + i * .5, 'y': .4, 'w': .5, 'h': .2})
    c = module.Controller(room, 0, 0, 0, media_dir=tmp_path)
    c.game.clock_ns = lambda: 1

    class Node:
        def __init__(self, name):
            self.name, self.got = name, []

        async def send(self, data):
            message = json.loads(data)
            self.got.append(message)
            if message['cmd'] == 'game_start':
                asyncio.get_running_loop().create_task(c._on_node_msg(self.name, json.dumps({'type': 'game_ready'})))
    c.fakes = [Node(n) for n in room.nodes()]
    for node in c.fakes:
        c.nodes[node.name] = node
        c.node_info[node.name] = {'protocol': 2, 'capabilities': ['live_game_v1']}
    return c


def test_game_starts_like_a_film_reaches_every_node_and_stops(master):
    async def run():
        assert master.playlist()['games'] == ['game:heli', 'game:kart', 'game:screen', 'game:space', 'game:space-monster']
        await master.cmd_play_media('game:space')
        assert master.room_status()['state'] == 'playing'
        await master._on_web_msg(json.dumps({'cmd': 'pad', 'pad': 'x', 'fire': True}), origin='browser')
        await asyncio.sleep(.4)
        for node in master.fakes:
            states = [m for m in node.got if m['cmd'] == 'game_state']
            assert len(states) > 12 and states[-1]['phase'] == 'fly'
            assert any(m['cmd'] == 'game_start' for m in node.got)
        await master.cmd_stop()
        count = len(master.fakes[0].got)
        await asyncio.sleep(.1)
        assert len(master.fakes[0].got) == count and not master.game.active
        assert master.room_status()['state'] != 'playing'
    asyncio.run(run())


def test_walls_show_how_to_pair_while_nobody_plays_and_on_the_view_button(master, monkeypatch):
    import live_game
    sticks = {}

    class Pads:
        scan = close = lambda self: None

        def read(self):
            return {k: dict(v) for k, v in sticks.items()}, []
    monkeypatch.setattr(live_game, 'Gamepads', Pads)
    idle = {'x': 0, 'y': 0, 'fire': False, 'throw': False, 'drift': False, 'join': False, 'swap': False, 'menu': False, 'language': False}

    def wall():
        state = json.loads(master.game._latest)
        return state['pair'], ' / '.join(t[0] for t in state['texts'][:20])

    async def run():
        radio = master.bluetooth
        await master.cmd_play_media('game:space')
        await asyncio.sleep(.1)
        assert radio.status()['pairing'] and wall()[0]
        assert 'KNOPF OBEN GEDRÜCKT HALTEN' in wall()[1] and 'SUCHE CONTROLLER' in wall()[1]
        radio.busy = True; await asyncio.sleep(.05); assert 'VERBINDE' in wall()[1]
        radio.busy = False; sticks['a'] = dict(idle)             # switching it on is enough to play
        await asyncio.sleep(.1)
        assert not wall()[0] and not radio.status()['pairing'] and 'VIEW' in wall()[1]
        sticks['a']['menu'] = True
        await asyncio.sleep(.1)
        assert wall()[0] == [0] and radio.status()['pairing']    # behind the crew, never in front of it
        sticks['a']['menu'] = False
        await asyncio.sleep(.05); sticks['b'] = dict(idle)       # the new controller closes the menu
        await asyncio.sleep(.1); assert not wall()[0] and len(master.game.game.crew) == 2
        await master.cmd_stop()
        await master.cmd_play_media('game:space')                # already on before the game: no surprise start
        await asyncio.sleep(.1); assert '2 CONTROLLER BEREIT   A DRÜCKEN' in wall()[1]
        sticks['a'].update(language=True, throw=True)            # X: English for these guests, without starting
        await asyncio.sleep(.1); assert '2 CONTROLLERS READY   PRESS A' in wall()[1] and not master.game.game.crew
        await master.cmd_stop()
    asyncio.run(run())


def test_rebooted_pi_drops_back_into_the_running_game(master):
    async def run():
        await master.cmd_play_media('game:space')
        node = master.fakes[1]
        master.nodes.pop(node.name); master.game.node_gone(node.name)
        await asyncio.sleep(.05); node.got.clear()
        master.nodes[node.name] = node
        await master.game.join_node(node.name)
        await asyncio.sleep(.2)
        assert master.show['playing'] and any(m['cmd'] == 'game_state' for m in node.got)
        await master.cmd_stop()
    asyncio.run(run())


def test_broken_game_restarts_itself(master, monkeypatch):
    import controller as module
    monkeypatch.setattr(module, 'RESUME_DELAY_S', .01)

    async def run():
        await master.cmd_play_media('game:space')
        master.game.game.step = lambda dt: 1 / 0
        for _ in range(100):
            await asyncio.sleep(.02)
            if master._resumes and master.show['playing']:
                break
        assert master.game.active and master.show['playing']
        await master.cmd_stop()
    asyncio.run(run())


def busy_state():
    game = SpaceGame(5)
    for key in 'abc':
        game.control(key, fire=True)
    fly(game, 9, b={'x': .4, 'fire': True}, c={'x': -.7, 'y': .2, 'fire': True})
    return {'t': 0, **game.state()}


def pixels(scene, clock=0):
    gl = scene.gl
    scene.draw(clock)
    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, scene.fbo)
    raw = (ctypes.c_ubyte * (scene.size[0] * scene.size[1] * 4))()
    gl.glReadPixels(0, 0, *scene.size, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, raw)
    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, 0)
    return np.frombuffer(raw, np.uint8).reshape(scene.size[1], scene.size[0], 4)[..., :3].astype(int)


@pytest.mark.parametrize('kind', [None, 0, 1, 2])
def test_neighbours_draw_the_same_picture_in_their_overlap(egl_context, kind):
    from gl_pipeline import GLStage
    from roommodel import default_node_entry
    from space_scene import SpaceScene
    stage = GLStage(64, 32)
    stage.init_gl()
    stage.set_entry(default_node_entry('test'))
    state = {**busy_state(), 'pair': [0, 180]}
    if kind is not None:
        state['boss'] = [200, -3, 90, kind, 1, .6, -9, -9]
    state['texts'] += [['SEARCHING', 190, -11, 1.5, 0]]
    pictures = []
    for x in (.45, .50, 1.45):                           # the third looks past the film's seam at the same place
        scene = SpaceScene(stage, {'x': x, 'y': .45, 'w': .1, 'h': .15}, width=800, height=600)
        scene.update(state)
        pictures.append(pixels(scene))
        scene.close()
    left, right, again = pictures
    assert left.max() > 200 and left.std() > 5
    assert np.abs(left[:, 400:] - right[:, :400]).mean() < 1.5
    assert np.abs(left - again).mean() < 1.0


def test_texture_row_zero_is_the_top_like_a_film(egl_context):
    from gl_pipeline import GLStage
    from roommodel import default_node_entry
    from space_scene import SpaceScene
    stage = GLStage(64, 32)
    stage.init_gl()
    stage.set_entry(default_node_entry('test'))
    scene = SpaceScene(stage, {'x': .45, 'y': .45, 'w': .1, 'h': .15}, width=400, height=300)
    state = {**busy_state(), 'rocks': [], 'booms': [], 'beams': [], 'aims': [], 'texts': [], 'phase': 'wait', 'hit': -9}
    scene.update(state)
    empty = pixels(scene)
    scene.update({**state, 'aims': [[180, 5, 0, 0, 0, 0]]})
    rows = np.abs(pixels(scene) - empty).sum((1, 2))
    expected = (9 - 5) / 27 * 300                        # 5 degrees up in a picture from +9 to -18
    assert (rows * np.arange(300)).sum() / rows.sum() == pytest.approx(expected, abs=4)
