import json
import math
from pathlib import Path
import sys

from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'control-node'), str(ROOT / 'render-node')]
import kart_game as K
from kart_game import KartGame
from leaderboard import Leaderboard
from shared.heide_track import COURSES, CUPS, GAP, RAMP, wrap
from test_space_game import egl_context, master, pixels  # noqa: F401

STEP = 1 / 60
course = COURSES[0]


def go(game, seconds, **pads):
    for _ in range(round(seconds * 60)):
        for key, pad in pads.items():
            game.control(key, **pad)
        game.step(STEP)


def racing(seed=1, people='a', board=None):
    game = KartGame(seed, board)
    for key in people:
        game.control(key, join=True)
    while game.phase != 'race':
        go(game, STEP, **{key: {} for key in people})
    return game


def autopilot(game, key):
    kart = game._kart(game.crew[key]['wall'])
    x, y, throw, drift = game._bot(kart, STEP)
    game.control(key, x=x, y=y, throw=throw, drift=drift)


def alone(game, wall=180):
    """Only this kart is near; the others wait elsewhere."""
    kart = game._kart(wall)
    for i, other in enumerate(k for k in game.karts if k is not kart):
        other['x'], other['z'], other['h'] = course.place(300 + 40 * i)
        other['far'] = 300 + 40 * i
    return kart


@pytest.mark.parametrize('course', COURSES, ids=lambda c: c.name)
def test_course_is_closed_smooth_and_known_by_position(course):
    for s in range(0, int(course.length), 13):
        x, z, h = course.place(s, 2.5)
        at, side = course.locate(x, z)
        assert abs((at - s + 300) % course.length - 300) < .9 and abs(side - 2.5) < .1
        ahead = course.place(s + 1)
        assert abs(wrap(math.atan2(ahead[0] - course.place(s)[0], ahead[1] - course.place(s)[1]) - h)) < .12
    assert all(abs(course.locate(x, z)[1]) > course.half_width + r for x, z, r in course.solid)
    crossing = [abs(course.locate(x, z)[1]) for t in range(0, 25) for x, z, _, walks in course.sheep(t) if walks]
    assert min(crossing) < 1.5 and max(crossing) > course.half_width
    # Parts of the course keep apart, so nobody can drive onto another part by mistake.
    for i in range(0, course.count, 9):
        for k in range(i + 45, min(course.count, i + course.count - 45), 9):
            assert math.dist(course.points[i], course.points[k]) > 2 * course.half_width + 8


def test_courses_differ_and_every_one_is_in_a_cup():
    assert len(COURSES) == 11 and [c.number for c in COURSES] == list(range(11)) and len({c.name for c in COURSES}) == 11
    assert len({c.trick for c in COURSES}) == 11 and all(c.trick for c in COURSES)
    assert set(CUPS[-1][1]) == set(range(11)) and set().union(*(c for _, c in CUPS[:-1])) == set(range(11))
    for c in COURSES:
        assert c.laps * c.length > 2000                        # a race takes well over a minute and a half
        for s in c.ramps:                                      # nothing stands in the way of a jump
            assert all(not -2 < c.ahead(b, s) < RAMP + GAP for b, _ in c.boxes + c.pads) and all(abs(c.ahead(q, s + 6)) > 5 for q, _, _ in c.puddles)


@pytest.mark.parametrize('number', range(11))
def test_computer_races_to_the_end_and_stays_on_the_course(number):
    game = KartGame(number)
    game.demo = True
    game._to_race(number)
    go(game, K.INTRO_S + K.GRID_S + .1)
    beside = steps = 0
    while game.phase == 'race' and steps < 60 * 220:
        go(game, STEP); steps += 1
        beside += sum(abs(k['side']) > game.course.half_width + 1 for k in game.karts)
    assert game.phase == 'result' and all(k['home'] for k in game.karts) and beside < steps * 4 * .12
    assert 90 < min(k['home'] for k in game.karts) < 160
    assert sorted(k['place'] for k in game.karts) == [0, 1, 2, 3]
    assert game.demo and game.board.entries == []
    go(game, K.RESULT_S + .1)
    assert game.phase == 'intro' and game.demo and game.course.number == (number + 1) % 11    # the demo shows the next course


def test_first_press_takes_the_front_wall_and_ends_the_demo():
    game = racing(people='')
    assert game.demo
    game.control('a', fire=True)
    assert game.phase == 'lobby' and not game.demo and game.crew['a']['wall'] == 180
    game.control('b', join=True)
    assert game.crew['b']['wall'] == 0
    go(game, .1, a={}, b={})
    game.control('b', swap=True)
    assert game.crew['b']['wall'] == 90                        # a free wall, never somebody else's
    for key in 'cde':
        game.control(key, join=True)
    assert len(game.crew) == 4 and len({p['wall'] for p in game.crew.values()}) == 4


def test_joining_a_running_race_takes_over_that_walls_kart():
    game = racing()
    go(game, 3, a={})
    kart = game._kart(0)
    at = kart['far']
    game.control('b', join=True)
    assert game.phase == 'race' and kart['far'] == at and game._driver(kart) is game.crew['b']
    game.leave('b')
    go(game, 3, a={})
    assert kart['far'] > at + 20                               # the computer drives on


def test_drift_earns_a_boost_and_a_short_one_does_not():
    game = racing()
    kart = alone(game)
    kart['x'], kart['z'], kart['h'] = course.place(100); kart['far'] = 100; kart['v'] = 20
    go(game, STEP, a={'x': .5, 'drift': True})
    assert kart['drift'] == 1
    kart['charge'] = .5
    go(game, STEP, a={})
    assert kart['drift'] == 0 and kart['boost'] < game.time
    go(game, STEP, a={'x': -.5, 'drift': True})
    assert kart['drift'] == -1
    kart['charge'] = 1.8
    go(game, STEP, a={})
    assert kart['boost'] - game.time > 1.2
    go(game, .5, a={})
    assert kart['v'] > K.TOP + 3


def test_hints_are_short_and_stop_once_it_worked():
    game = racing()
    kart = alone(game)
    said = lambda wall=180: [t[0] for t in game.state()['texts'] if t[1] == wall]
    pick = lambda: kart.update(item=1, item_at=game.time)
    go(game, 3.2, a={})
    assert 'DRIVE THROUGH A BOX TO GET A WEAPON' in said()
    pick(); go(game, 1, a={})
    assert 'PRESS RT   THROW THE POTATO' in said()
    go(game, 5, a={})
    assert kart['item'] and not any('RT' in t for t in said())           # nobody has to read it all race long
    go(game, STEP, a={'throw': True}); go(game, STEP, a={})
    pick(); go(game, 1, a={})
    assert not any('RT' in t or 'BOX' in t for t in said())


def test_free_walls_invite_only_now_and_then():
    game = racing()
    alone(game)
    shown = 0
    for _ in range(80):
        go(game, .5, a={})
        texts = game.state()['texts']
        shown += any(t[0] == 'PRESS A TO DRIVE' and t[1] == 0 for t in texts)
        assert not any(t[0] == 'PRESS A TO DRIVE' and t[1] == 180 for t in texts)
    assert 4 <= shown <= 14


def test_triggers_never_throw_the_item():
    game = racing()
    kart = alone(game); kart['item'], kart['item_at'] = 3, -9
    go(game, .2, a={'fire': True, 'throw': False, 'drift': True})
    assert kart['item'] == 3
    go(game, STEP, a={'throw': True})
    assert kart['item'] == 0 and len(game.dung) == 1


def test_potato_and_dung_spin_a_kart_and_count_for_the_thrower():
    game = racing()
    kart, victim = game._kart(180), game._kart(0)
    for k, s in ((kart, 100), (victim, 115)):
        k['x'], k['z'], k['h'] = course.place(s); k['far'], k['side'], k['v'] = s, 0, 0
    victim['coins'], kart['item'], kart['item_at'] = 5, 1, -9
    go(game, .6, a={'throw': True})
    assert victim['coins'] == 2 and game.time - victim['spin'] < .6 and kart['hits'] == 1
    assert any('YOU HIT BEEKEEPER' == t[0] and t[1] == 180 for t in game.state()['texts'])
    game.dung = [{'s': victim['far'], 'side': 0, 'x': victim['x'], 'z': victim['z'], 'wall': 180, 'at': 0}]
    game._things()
    assert len(game.dung) == 1                                 # safe for a moment after a hit
    victim['safe'] = -9
    game._things()
    assert game.dung == [] and kart['hits'] == 2


def test_lost_kart_returns_and_wrong_way_is_shown():
    game = racing()
    kart = alone(game)
    x, z, h = course.place(200, 25)
    kart.update(x=x, z=z, far=200.0)
    go(game, STEP, a={})
    assert abs(course.locate(kart['x'], kart['z'])[1]) < 1
    kart['h'] = wrap(course.place(kart['far'])[2] + math.pi); kart['v'] = 15
    before = kart['far']
    go(game, 1.3, a={'x': 0})
    assert kart['far'] < before and any(t[0] == 'WRONG WAY' for t in game.state()['texts'])


def test_whole_race_with_name_and_permanent_lap_list(tmp_path):
    path = tmp_path / 'kart.json'
    board = Leaderboard(path)
    board.add('SLOW', 100, 4, 1, 'HEATHER CUP', {'HEATHER FARM': 99.0})
    game = racing(3, 'ab', board)
    while game.phase == 'race':
        autopilot(game, 'a'); autopilot(game, 'b'); game.step(STEP)
    a = game._kart(180)
    assert a['laps'] == 4 and 20 < a['best'] < 50
    game.cup['race'] = 3                                       # as if it had been the last race of the cup
    go(game, K.RESULT_S + .1, a={}, b={})
    assert game.phase == 'podium'
    go(game, K.PODIUM_S + 1.1, a={}, b={})
    assert game.phase == 'name'
    texts = [t for t in game.state()['texts'] if t[1] == 180]
    mine = game.cup['laps'][180]['HEATHER FARM']
    assert mine == pytest.approx(a['best']) and any('PLACE ' in t[0] and 'EVER' in t[0] for t in texts)
    go(game, .1, a={'throw': True}, b={}); go(game, .1, a={}, b={})
    assert a['entry']['name'] == 'A' and game._kart(0)['entry']['name'] == ''       # everyone writes alone
    go(game, .1, a={'join': True}, b={}); go(game, .1, a={}, b={'join': True})
    assert game.phase == 'board'
    lists = {t[1]: t[0] for t in game.state()['texts'] if 'EVER' in t[0]}
    assert lists == {180: 'FASTEST LAPS EVER', 0: 'FASTEST LAPS EVER', 90: 'MOST POINTS EVER', 270: 'MOST POINTS EVER'}
    pages = set()
    for _ in range(int(K.PAGE_S * 4)):
        pages |= {t[0] for t in game.state()['texts'] if t[1] == 180 and t[0] in {c.name for c in COURSES}}
        game.crew['a']['seen'] = game.crew['b']['seen'] = game.time
        game.step(STEP); game.time += 1
        if game.phase != 'board':
            break
    assert pages == {'HEATHER FARM', 'SHEEP MEADOW', 'PIETZMOOR', 'GOLDEN BIRCHES'}
    game._to('board')
    board.save()
    again = Leaderboard(path)
    assert len(again.entries) == 3 and again.best(('lap', 'HEATHER FARM'))[-1]['name'] == 'SLOW'
    assert again.best(('lap', 'HEATHER FARM'))[0]['laps']['HEATHER FARM'] == pytest.approx(min(a['best'], game._kart(0)['best']), abs=.001)
    assert len(again.best(('cup', 'HEATHER CUP'))) == 3 and again.best(('cup', 'FULL CUP')) == [] and again.best(('lap', 'PIETZMOOR')) == []
    go(game, 1.6, a={}, b={})
    game.control('a', throw=True, fire=True); game.step(STEP)
    assert game.phase == 'lobby' and len(game.crew) == 2


def test_empty_room_always_returns_to_the_invitation():
    game = racing()
    for _ in range(int(K.IDLE_S + 1) * 60):
        go(game, STEP)
        if game.phase == 'wait':
            break
    assert game.phase == 'wait' and not game.crew
    game = racing()
    game.phase = 'name'; game.phase_at = game.time
    game.leave('a'); go(game, .1)
    assert game.phase == 'wait'


def test_message_stays_small():
    game = racing(2)
    size = 0
    for _ in range(60 * 60):
        autopilot(game, 'a'); game.step(STEP)
        size = max(size, len(json.dumps(game.state())))
    assert size < 4000


def test_kart_game_runs_in_the_room_and_every_node_hears_the_walls(master):
    import asyncio
    async def run():
        news = []
        async def web(message): news.append(message)
        master._broadcast_web = web
        await master.cmd_play_media('game:kart')
        await asyncio.sleep(.7)
        for node in master.fakes:
            assert next(m for m in node.got if m['cmd'] == 'game_start')['game'] == 'game:kart'
            assert next(m for m in node.got if m['cmd'] == 'game_start')['turn'] == 0
            state = [m for m in node.got if m['cmd'] == 'game_state'][-1]
            assert len(state['karts']) == 4 and state['walls'] == [[w, 45.0] for w in (180, 270, 0, 90)]
        assert any(m.get('type') == 'game' and m.get('kart') for m in news)
        await master.cmd_stop()
    asyncio.run(run())


def test_every_wall_ends_in_its_corner():
    from live_game import LiveGame, TURN
    regions = [(140.5, 170.6), (158.9, 199.6), (187.8, 219.5), (219.5, 252.4), (248.3, 293), (289, 320.5),
               (320.5, 350.6), (338.9, 379.4), (367.5, 399.5), (399.5, 431), (427, 470.4), (466.2, 500.5)]
    class Room:
        def entry_for(self, n): return {'source_region': {'x': regions[n][0] / 360, 'w': (regions[n][1] - regions[n][0]) / 360}}
    class Controller: room = Room()
    game = LiveGame.__new__(LiveGame); game.controller = Controller()
    names = sorted(range(12), key=lambda n: str(n + 1))          # the room lists its Pis as 1, 10, 11, 12, 2
    walls = game._corners(names)
    assert names[1] == 9 and walls == [[180, 39.5], [270, 50.5], [0, 39.5], [90, 50.5]]
    for n, (left, right) in enumerate(regions):                  # no projector reaches into another wall
        middle, half = walls[n // 3]
        centre = (left + right) / 2 - TURN
        assert abs((centre - middle + 180) % 360 - 180) + (right - left) / 2 <= half + .01


def test_games_start_on_the_front_wall_of_the_real_room():
    """The saved room: projector 2 looks at the middle of the front, then 5 right, 8 back, 11 left."""
    import json
    from live_game import LiveGame, TURN
    regions = {n['node'].rsplit('-', 1)[1]: n['source_region'] for n in json.loads((ROOT / 'room/room-model.json').read_text())['nodes']}
    for number, direction in (('2', 180), ('5', 270), ('8', 0), ('11', 90)):
        middle = (regions[number]['x'] + regions[number]['w'] / 2) * 360 - TURN
        assert abs((middle - direction + 180) % 360 - 180) < 3
    class Room:
        def entry_for(self, n): return {'source_region': regions[n]}
    class Controller: room = Room()
    game = LiveGame.__new__(LiveGame); game.controller = Controller()
    walls = game._corners(list(regions))
    assert [round(m / 90) * 90 % 360 for m, _ in walls] == [180, 270, 0, 90]
    assert min(walls[1][1], walls[3][1]) > max(walls[0][1], walls[2][1]) + 5          # right and left are the long ones


def race_at(pace, seed=5):
    """One person drives cleanly but never faster than this part of the top speed."""
    game = racing(seed)
    me, gaps, leads = game._kart(180), [], 0
    while game.phase == 'race' and me['home'] is None:
        x, y, throw, drift = game._bot(me, STEP)
        game.control('a', x=x, y=-1 if me['v'] > K.TOP * pace else 0, throw=throw, drift=drift and pace == 1)
        game.step(STEP)
        others = [k['far'] for k in game.karts if k is not me and k['home'] is None]
        if others and game.time - game.phase_at > 15:
            gaps.append(min(abs(me['far'] - f) for f in others)); leads += me['far'] > max(others)
    return me, sorted(gaps), leads / len(gaps)


@pytest.mark.parametrize('pace', (.9, 1.0))
def test_decent_and_perfect_drivers_race_inside_the_pack(pace):
    _, gaps, leads = race_at(pace)
    assert gaps[len(gaps) // 2] < 16 and gaps[int(len(gaps) * .95)] < 45 and (.02 if pace < 1 else .2) < leads < .95


def test_the_band_does_not_save_a_really_bad_driver():
    me, gaps, leads = race_at(.65)
    assert me['place'] == 3 and gaps[-1] > 60 and leads < .1


def test_a_person_far_behind_gets_faster_but_the_leader_never_slower():
    game = racing(1, 'ab')
    first, last = game._kart(180), game._kart(0)
    first['far'], last['far'] = 300, 200
    assert game._pace(first) == 1 and 1.05 < game._pace(last) <= 1.10


def test_neighbours_draw_the_same_race_in_their_overlap(egl_context):
    import numpy as np
    from gl_pipeline import GLStage
    from heide_scene import HeideScene
    from roommodel import default_node_entry
    stage = GLStage(64, 32); stage.init_gl(); stage.set_entry(default_node_entry('t'))
    game = racing(4)
    for _ in range(60 * 12):
        autopilot(game, 'a'); game.step(STEP)
    state = {'t': 0, 'walls': [[180, 39.5], [270, 50.5], [0, 39.5], [90, 50.5]], 'pair': [180], **game.state()}
    pictures = []
    for x in (.46, .51):
        scene = HeideScene(stage, {'x': x, 'y': .46, 'w': .1, 'h': .13}, width=800, height=520, map_size=1024)
        scene.update(state); pictures.append(pixels(scene, 20_000_000).astype(int)); scene.close()
    left, right = pictures[0][:, 400:], pictures[1][:, :400]
    assert left.std() > 25 and (np.abs(left - right).max(2) > 24).mean() < .01
    corner = HeideScene(stage, {'x': .56, 'y': .46, 'w': .1, 'h': .13}, width=800, height=520, map_size=1024)
    corner.update(state)
    assert len(corner.walls()) == 2 and pixels(corner).std() > 25   # two views meet in a room corner
    corner.close()


def test_projector_that_only_touches_the_next_wall_draws_one_race(egl_context):
    from gl_pipeline import GLStage
    from heide_scene import HeideScene
    from roommodel import default_node_entry
    stage = GLStage(64, 32); stage.init_gl(); stage.set_entry(default_node_entry('t'))
    state = {'t': 0, 'walls': [[180, 39.5], [270, 50.5], [0, 39.5], [90, 50.5]], 'pair': [], **racing().state()}
    for left, right, wall in ((219.4, 252.4, 270), (289, 320.6, 270), (399.45, 431, 90), (466.2, 500.6, 90), (140.4, 170.6, 180)):
        scene = HeideScene(stage, {'x': left / 360, 'y': .46, 'w': (right - left) / 360, 'h': .13}, width=640, height=400, map_size=1024)
        scene.update(state)
        assert [w[0] for w in scene.walls()] == [wall]
        picture = pixels(scene)
        assert picture[:, 0].std() > 3 and picture[:, -1].std() > 3              # no black strip at the corner
        scene.close()


@pytest.mark.parametrize('name', ('game:kart', 'game:space'))
def test_front_of_the_games_is_the_curtain_with_projector_five(name, monkeypatch):
    """Projector 5 covers 248 to 293 degrees of the room; the game's front (180) must be in its middle."""
    import heide_scene, space_scene
    from agent import RenderNode
    class Scene:
        state = None
        def __init__(self, stage, region): self.region = region
        def close(self): pass
    monkeypatch.setattr(heide_scene, 'HeideScene', Scene); monkeypatch.setattr(space_scene, 'SpaceScene', Scene)
    class Stage:
        width = height = 1
        def set_video_region(self, region): self.region = region
        def upload_raw(self, *_): pass
    class Display:
        def settle(self): pass
    node = RenderNode.__new__(RenderNode)
    node.stage, node.display, node._game, node._game_turn = Stage(), Display(), None, 90
    region = {'x': 248.3 / 360, 'y': .45, 'w': 44.7 / 360, 'h': .17}
    node._entry = {'source_region': region}
    node._open_game(name)
    seen = node._game.region
    assert seen['x'] * 360 < 180 < (seen['x'] + seen['w']) * 360 and node.stage.region == region
    node._open_game()                                      # changed geometry keeps the direction
    assert node._game.region == seen


def test_nothing_reaches_behind_the_camera():
    """Every body vanishes as a whole before any corner of it passes the camera; otherwise it flips across the wall."""
    import numpy as np
    import heide_scene as H
    for number in range(11):
        rows, _ = H.scenery(number)
        reach = np.hypot(rows[:, 0] - rows[:, 3], rows[:, 2] - rows[:, 4]) - rows[:, 5]
        worst = int(reach.argmax())
        assert reach.max() < .29, (number, rows[worst, :6], reach.max())
    for kind, (meshes, radius) in H.MOVERS.items():
        far = max(float(np.hypot(tri[..., 0], tri[..., 2]).max()) for tri, _, _ in meshes)
        assert far <= radius + .29 or kind in ('spark', 'dust'), (kind, far, radius)


# ---- cups ---------------------------------------------------------------------
def finish(game, order):
    """End the running race with the karts of these walls in this order."""
    for i, wall in enumerate(order):
        game._kart(wall).update(home=100.0 + i, far=game.course.laps * game.course.length + 1)
    for p in game.crew.values():
        p['seen'] = game.time
    game._race_over()
    assert game.phase == 'result'


def until(game, phase, key='a', seconds=40):
    for _ in range(seconds * 60):
        if game.phase == phase:
            return
        go(game, STEP, **{key: {}})
        for p in game.crew.values():
            p['seen'] = game.time
    raise AssertionError(f'{phase} never came, still {game.phase}')


def test_a_whole_cup_adds_up_and_ends_on_the_podium():
    game = KartGame(1)
    game.control('a', join=True)
    until(game, 'race')
    driven = []
    for race, order in enumerate(([180, 0, 90, 270], [0, 180, 90, 270], [0, 90, 180, 270], [180, 90, 0, 270])):
        driven.append(game.course.number)
        assert f'RACE {race + 1} OF 4' in game.cup['name'] + f"RACE {game.cup['race'] + 1} OF 4"
        finish(game, order)
        if race < 3:
            assert game._next() == CUPS[0][1][race + 1]        # every projector gets the next course ready in time
            until(game, 'standings')
            assert any('NEXT' in t[0] and COURSES[CUPS[0][1][race + 1]].name in t[0] for t in game.state()['texts'])
            until(game, 'race')
    assert driven == [0, 1, 2, 3]
    assert game.cup['points'] == {180: 10 + 6 + 3 + 10, 0: 6 + 10 + 10 + 3, 90: 3 + 3 + 6 + 6, 270: 4}
    assert game.cup['order'] == [180, 0, 90, 270]              # equal points: the last race decides
    until(game, 'podium')
    assert [game._kart(w)['place'] for w in (180, 0, 90, 270)] == [0, 1, 2, 3]
    assert all(t[0] == 'SHEPHERD WINS THE HEATHER CUP' for t in game.state()['texts'] if 'WINS' in t[0])
    until(game, 'name')
    go(game, 1, a={}); go(game, STEP, a={'join': True})
    entry = game.board.entries[-1]
    assert entry['cup'] == 'HEATHER CUP' and entry['score'] == game.cup['score'][180] and entry['sector'] == 1


def test_stick_picks_the_cup_and_the_full_cup_has_all_courses():
    game = KartGame(1)
    game.control('a', join=True)
    go(game, .5, a={})
    names = []
    for _ in range(4):
        names.append(game.cup['name'])
        go(game, .3, a={'x': 1.0}); go(game, .1, a={})         # one step per push, however long it is held
    assert names == ['HEATHER CUP', 'SHEPHERD CUP', 'SUMMIT CUP', 'FULL CUP'] and game.cup['name'] == 'HEATHER CUP'
    go(game, .1, a={'x': -1.0}); go(game, .1, a={})
    assert game.cup['name'] == 'FULL CUP' and len(game.cup['courses']) == 11
    go(game, 1.1, a={}); go(game, STEP, a={'throw': True})
    assert game.phase == 'intro'


def test_laps_only_count_for_the_person_who_drove_all_of_them():
    game = racing(1, 'b')
    go(game, 2, b={})
    wall = game.crew['b']['wall']
    game.crew = {}
    kart = game._kart(180)
    assert wall == 180
    go(game, 3, a={'join': True})                              # took over in the middle of the lap
    kart['far'] = course.length + 1
    game._race_over()
    assert kart['laps'] == 1 and game.cup['laps'][180] == {}
    game.time += 30
    game.crew['a']['seen'] = game.time
    kart['far'] = 2 * course.length + 1
    game._race_over()
    assert game.cup['laps'][180]['HEATHER FARM'] == pytest.approx(30)


def test_old_list_of_the_single_course_is_kept(tmp_path):
    path = tmp_path / 'kart.json'
    path.write_text(json.dumps([{'name': 'OLD', 'score': 900, 'sector': 1, 'crew': 1, 'day': '2026-12-29', 'lap': 31.5}]))
    board = Leaderboard(path)
    assert board.best(('lap', 'HEATHER FARM'))[0]['name'] == 'OLD' and board.rank(30, ('lap', 'HEATHER FARM')) == 1
    board.add('NEW', 10, 1, 1, 'FULL CUP', {'PIETZMOOR': 40.12345}); board.save()
    assert Leaderboard(path).entries == board.entries and len(board.entries) == 2


# ---- tricks -------------------------------------------------------------------
def on(number, s, speed=20.0, seed=1):
    game = racing(seed)
    game.course = COURSES[number]
    game._line_up()
    game.phase_at = game.time
    kart = alone(game)
    x, z, h = game.course.place(s)
    kart.update(x=x, z=z, h=h, cam=h, far=float(s), side=0.0, v=speed, mark=float(s), free=float(s))
    return game, kart


def test_jump_clears_the_water_and_a_stunt_pays_off():
    ramp = COURSES[2].ramps[0]
    game, kart = on(2, ramp - 3)
    go(game, .25, a={})
    assert game._flying(kart)
    go(game, STEP, a={'drift': True})
    assert kart['stunt']
    while game._flying(kart):
        go(game, STEP, a={})
    assert COURSES[2].ahead(kart['far'], ramp) > RAMP + GAP    # landed behind the water
    go(game, STEP, a={})
    assert kart['boost'] > game.time and not kart['stunt'] and not any(p['text'] == 'SPLASH' for p in kart['pops'])


def test_too_slow_for_the_jump_means_a_bath():
    ramp = COURSES[2].ramps[0]
    game, kart = on(2, ramp - 1, 6.0)
    kart['far'] = ramp + RAMP + 2.0
    kart['x'], kart['z'], kart['h'] = COURSES[2].place(kart['far'])
    kart['v'] = 20.0
    go(game, .4, a={})
    assert any(p['text'] == 'SPLASH' for p in kart['pops']) and kart['v'] < 16


@pytest.mark.parametrize('kind,number', (('tractor', 5), ('roller', 5), ('rock', 4), ('log', 7), ('snowball', 9)))
def test_rolling_things_spin_a_kart_but_not_one_in_the_air(kind, number):
    game, kart = on(number, 100)
    kart['coins'] = 5
    game.moving = [(kind, kart['far'] + .5, kart['side'], 1)]
    kart['air'] = (game.time, .9)
    game._things()
    assert kart['coins'] == 5
    kart['air'] = (-9.0, 0.0)
    game._things()
    assert kart['coins'] == 2 and kart['spin'] == game.time


def test_bees_whirlwind_storm_and_ice():
    game, kart = on(6, 100)
    game.moving = [('swarm', kart['far'], kart['side'], 0)]
    game._things()
    assert kart['dizzy'] > game.time and kart['spin'] < 0
    game.moving = [('whirl', kart['far'], kart['side'], 0)]
    game._things()
    assert game._flying(kart)
    storm = COURSES[8]
    assert max(storm.gust(t / 10) for t in range(300)) > .9 and min(storm.gust(t / 10) for t in range(300)) < -.9
    assert all(c.gust(t) == 0 for c in COURSES if not c.wind for t in range(30))
    turned = []
    for number in (0, 9):                                      # the same push of the stick for a quarter of a second
        game, kart = on(number, 60)
        h = kart['h']
        go(game, .2, a={'x': 1.0})
        turned.append(wrap(kart['h'] - h))
    assert 0 < turned[1] < .7 * turned[0]


def test_a_kart_wedged_between_trees_gets_out():
    game, kart = on(10, 192)
    x, z, _ = game.course.place(192, 8.3)
    kart.update(x=x, z=z, side=8.3, v=0.0)
    game.leave('a')
    game.crew['z'] = {**game.crew.get('z', {}), 'wall': 0, 'stick': (0, 0), 'gas': None, 'brake': False, 'drift': False, 'tap': False, 'done': False, 'seen': game.time + 99, 'since': 0, 'way': 0}
    go(game, 14)
    assert kart['far'] > 230


# ---- the pictures of all courses -----------------------------------------------
def test_every_course_is_painted_once_and_read_back(monkeypatch, tmp_path):
    import numpy as np
    import heide_scene as H
    monkeypatch.setitem(H._MADE, 'shelf', tmp_path)
    first = H.ready(9, 256)
    monkeypatch.setattr(H, 'land', None)                       # painting again would fail now
    for a, b in zip(first, H.ready(9, 256)):
        assert np.array_equal(a, b)
    monkeypatch.undo()
    monkeypatch.setitem(H._MADE, 'shelf', tmp_path)
    (tmp_path / '9-256.npz').write_bytes(b'cut off')
    assert np.array_equal(H.ready(9, 256)[0], first[0])
    assert [f.name for f in tmp_path.iterdir()] == ['9-256.npz']


def test_no_course_draws_more_than_the_first_one_did():
    """The first course runs at 60 pictures a second on a Pi; the others must not need noticeably more triangles."""
    import types
    import numpy as np
    import heide_scene as H
    worst = []
    for c in COURSES:
        _, fields = H.scenery(c.number)
        scene = types.SimpleNamespace(fields=fields)
        seen = []
        for s in range(0, int(c.length), 40):
            x, z, h = c.place(s)
            camera = 0, x - math.sin(h) * 7, z - math.cos(h) * 7, h, (2.7, .63)
            seen.append(sum(n for _, n in H.HeideScene._seen(scene, camera, 50.5)))
        worst.append(max(seen))
    assert max(worst) < 1.25 * worst[0], dict(zip((c.name for c in COURSES), worst))


@pytest.mark.parametrize('number', range(11))
def test_every_course_and_the_podium_can_be_seen(egl_context, number):
    from gl_pipeline import GLStage
    from heide_scene import HeideScene
    from roommodel import default_node_entry
    stage = GLStage(64, 32); stage.init_gl(); stage.set_entry(default_node_entry('t'))
    game = KartGame(number); game.demo = True; game._to_race(number); go(game, 9)
    walls = [[180, 39.5], [270, 50.5], [0, 39.5], [90, 50.5]]
    scene = HeideScene(stage, {'x': .46, 'y': .46, 'w': .1, 'h': .13}, width=640, height=400, map_size=512)
    scene.update({'t': 0, 'walls': walls, 'pair': [], **game.state()})
    picture = pixels(scene).astype(int)
    assert scene.course.number == number and picture.std() > 25 and picture.mean() > 85     # bright: dark ones show the overlaps
    game._podium(); go(game, 1)
    scene.update({'t': 0, 'walls': walls, 'pair': [], **game.state()})
    assert abs(pixels(scene).astype(int) - picture).mean() > 5
    scene.close()


def pedals(game, seconds, gas=False, brake=False):
    go(game, seconds, a={'gas': gas, 'brake': brake})


def test_gas_brake_coasting_and_reverse():
    game = racing()
    kart = alone(game)
    kart['v'] = 0
    pedals(game, 2)
    assert abs(kart['v']) < .1 and not kart['gas']                       # nobody drives without gas
    assert 'HOLD A   GAS' in [t[0] for t in game.state()['texts'] if t[1] == 180]
    pedals(game, 2, gas=True)
    full = kart['v']
    assert full > 15 and game.state()['karts'][0][23] == 1
    assert 'HOLD A   GAS' not in [t[0] for t in game.state()['texts']]
    pedals(game, .5)
    rolled = kart['v']
    pedals(game, .5, brake=True)
    assert full > rolled > full - 4 and kart['v'] < rolled - 8 and game.state()['karts'][0][24] == 1
    pedals(game, 2, brake=True)
    assert kart['v'] < -3                                                # keeps braking: backs up
    pedals(game, .1, gas=True, brake=True)
    assert not kart['gas']                                              # the brake wins


def test_a_is_gas_in_the_race_and_confirms_in_menus():
    game = racing()
    kart = alone(game)
    kart['item'], kart['item_at'] = 1, -9
    pedals(game, .5, gas=True)
    assert kart['item'] == 1 and kart['gas']                             # gas never throws
    go(game, STEP, a={'gas': True, 'throw': True})
    assert kart['item'] == 0                                             # the trigger does, with the gas held down
    menu = K.KartGame(3)
    menu.control('a', fire=True, gas=True)
    go(menu, .5, a={'gas': False, 'throw': True})
    assert menu.phase == 'lobby'                                         # the trigger confirms nothing
    go(menu, .1, a={'gas': False}); go(menu, 1, a={'gas': True})
    assert menu.phase == 'intro'


def test_phone_without_pedals_still_drives_by_itself():
    game = racing()
    kart = alone(game)
    kart['v'] = 0
    go(game, 1.5, a={})
    assert kart['v'] > 8
    go(game, .4, a={'y': -1})
    assert kart['brake']


def test_holding_only_the_gas_counts_as_playing():
    game = racing()
    alone(game)
    for _ in range(int(K.IDLE_S + 3) * 4):
        pedals(game, .25, gas=True)
        if game.phase != 'race':
            break
    assert 'a' in game.crew


def test_pairing_menu_never_covers_somebody_who_drives():
    from types import SimpleNamespace
    import live_game
    radio = SimpleNamespace(until=0.0, error=None, busy=False, failed_at=-99.0, opened=0)
    def open_(seconds):
        radio.until, radio.opened = 100 + seconds, radio.opened + 1
    radio.open, radio.close = open_, lambda: setattr(radio, 'until', 0.0)
    live = live_game.LiveGame(SimpleNamespace(bluetooth=radio), None)
    live.game = racing(3, 'ab')
    live._auto, live._menu_held, live._known = False, False, {'a', 'b'}
    view = lambda held: live._pairing(100, {'a': {'menu': held}, 'b': {'menu': False}})
    driving = {p['wall'] for p in live.game.crew.values()}
    assert {t[1] for t in view(True)} == {0, 90, 180, 270} - driving
    view(False)
    assert view(True) == [] and radio.until == 0                         # pressing it again closes it
    for i, key in enumerate('cd'):
        live.game.control(key, join=True)
    view(False)
    assert view(True) == [] and radio.opened == 1                        # four people drive: no wall is free


def test_a_kart_rattles_but_keeps_its_size():
    import heide_scene as H
    game = racing()
    kart = alone(game)
    scene = SimpleNamespace(state=None, course=COURSES[game.course.number], rattle=H.HeideScene.rattle)
    moved = []
    for speed in (0, 22):
        rows = []
        for i in range(120):
            game.time += 1 / 60
            kart['v'], kart['hop'], kart['gas'] = speed, -9, speed > 0
            kart['x'], kart['z'] = kart['x'] + math.sin(kart['h']) * speed / 60, kart['z'] + math.cos(kart['h']) * speed / 60
            scene.state = {**game.state(), 'phase': 'race', 'coins': '', 'boxes': ''}
            rows.append(H.HeideScene.build(scene, 0, [(0, kart['x'], kart['z'], kart['h'], 0)])['kart'][0])
        assert {(row[3], row[7]) for row in rows} == {(1, 1)}            # it never breathes
        up = [row[1] for row in rows]
        assert min(up) >= 0 and max(abs(row[6]) for row in rows) < .07
        moved.append(max(up) - min(up))
    assert .004 < moved[0] < .02 < moved[1] < .06                        # a tremble at rest, bumps on the road


def test_only_the_painting_code_names_the_shelf(monkeypatch, tmp_path):
    import heide_scene as H
    from pathlib import Path
    monkeypatch.setenv('IMMERSIVE_CACHE_DIR', str(tmp_path))
    real = Path.read_bytes
    def name(change):
        monkeypatch.delitem(H._MADE, 'shelf', raising=False)
        monkeypatch.setattr(Path, 'read_bytes', lambda self: change(real(self)) if self.name == 'heide_scene.py' else real(self))
        return H._shelf().name
    now = name(lambda code: code)
    assert name(lambda code: code + b'# another way to move a kart') == now
    assert name(lambda code: b'# another way to paint' + code) != now
