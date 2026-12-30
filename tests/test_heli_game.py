import json
import math
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT / 'render-node'), str(ROOT)]
import heli_game as H                                    # noqa: E402
from heli_trees import Lister, Trees                     # noqa: E402
from shared.heli_land import CELL, CELLS, Land           # noqa: E402
from wall_language import german                         # noqa: E402

STEP = 1 / 60


@pytest.fixture(scope='module')
def home(tmp_path_factory):
    """A small hilly country with a wood, in the same files as the real one."""
    path = tmp_path_factory.mktemp('heli')
    y, x = np.mgrid[0:1600, 0:1600]
    (100 + 20 * np.sin(x / 9) * np.cos(y / 7)).astype('<f4').tofile(path / 'heights.f32')
    land, rng = Land(path), np.random.default_rng(1)
    e, n = np.concatenate([rng.uniform((-600, -600), (3600, 4600), (4000, 2)), rng.uniform((1400, 1500), (1900, 2000), (3000, 2))]).T
    up = np.array([land.floor(a, b) for a, b in zip(e, n)])
    wood = (e > 1400) & (e < 1900) & (n > 1500) & (n < 2000)
    cell = ((n + 700) // CELL).astype(int) * CELLS[0] + ((e + 700) // CELL).astype(int)
    order = np.argsort(cell, kind='stable')
    np.stack([e, n, up, rng.uniform(5, 20, len(e)), rng.integers(0, 3, len(e)), wood * .99 + 2 * rng.integers(0, 8, len(e))], 1)[order].astype('<f4').tofile(path / 'trees.f32')
    np.searchsorted(cell[order], np.arange(CELLS[0] * CELLS[1] + 1)).astype('<i4').tofile(path / 'cells.i32')
    return path


def fly(game, seconds, **stick):
    if stick:
        game.control('pad', **stick)
    for _ in range(round(seconds / STEP)):
        game.step(STEP)
        e, n, up = game.place
        assert up >= game.land.floor(e, n) + 1, 'inside the ground'
        assert H.EDGE <= e <= H.MIDDLE[0] - H.EDGE and H.EDGE <= n <= H.MIDDLE[1] - H.EDGE
        assert abs(math.degrees(game.pitch)) < 5 and abs(math.degrees(game.roll)) < 7


def test_sightseeing_flight_goes_round_above_everything(home):
    game, seen = H.HeliGame(home=home), set()
    for _ in range(40):
        fly(game, 15)
        seen.add(game.goal)
        assert game.place[2] - game.lowest(*game.place[:2]) > 5
    assert len(seen) == len(H.TOUR) and game.demo


def test_a_person_takes_over_and_the_autopilot_returns(home):
    game = H.HeliGame(home=home)
    game.control('pad', x=1)
    assert game.demo
    game.control('pad', gas=True)
    game.control('other', gas=True)
    assert game.pilot == 'pad' and game.crew == {'pad': {'role': 'pilot'}, 'other': {'role': 'crew'}}
    assert game.place[:2] == list(H.BASE) and game.mission['kind'] == 'hiker'
    fly(game, 3, y2=1)
    fly(game, 5, y=1, y2=.3)
    assert game.speed[0] > 30
    game.leave('pad')
    assert game.pilot == 'other' and game.crew['other']['role'] == 'pilot' and not game.demo
    game.control('other')
    game.place[2] += 100
    fly(game, H.IDLE_S + 1)
    assert game.demo and not game.crew
    game.control('other', gas=True)
    assert game.pilot == 'other' and game.score == 0
    game.leave('other')
    assert game.demo and not game.crew


def test_landing_and_taking_off_again(home):
    game = H.HeliGame(home=home)
    game.control('pad', gas=True)
    fly(game, 5, y2=1)
    fly(game, 40, y2=-1)
    assert game.landed and game.phase == 'fly' and game.height() < .5 and max(map(abs, game.speed)) < .1
    before = game.place[:2]
    fly(game, 5, y=1, y2=-1)
    assert math.dist(before, game.place[:2]) < 3
    fly(game, 12, y2=1)
    assert game.height() > 40


def test_wild_flying_never_leaves_the_heath_or_hits_the_ground(home):
    game, rng = H.HeliGame(home=home), np.random.default_rng(4)
    game.control('pad', gas=True)
    game.place[2] += 5
    lost = 0
    for _ in range(60):
        lost += game.phase == 'crash'
        fly(game, 4, **dict(zip(('x', 'y', 'x2', 'y2'), rng.choice((-1, 0, 1), 4))))
    assert lost
    game = H.HeliGame(home=home)
    game.control('pad', gas=True)
    fly(game, 20, y2=1)
    fly(game, 100, y=1, y2=0)
    assert any('EDGE' in t[0] for t in game.texts())


def test_state_is_small_and_german(home):
    game = H.HeliGame(home=home)
    assert len(json.dumps(game.state())) < 1500
    texts = [t[0] for t in game.texts()]
    game.control('pad', gas=True)
    fly(game, 1, y=1)
    texts += [t[0] for t in game.texts()]
    game.blocked = 1
    texts += [t[0] for t in game.texts()]
    assert all(german(t) != t for t in texts if not t.endswith('0 M'))
    assert game.news()['crew'] == {'pad': {'role': 'pilot'}}


def bot(g):
    """A pilot who knows the rules and has nothing but the sticks."""
    m, s = g.mission, {'x': 0, 'y': 0, 'x2': 0, 'y2': 0, 'throw': False}
    if not m or m['done'] is not None:
        return s
    t, height = g.target(), 0
    if g.danger:
        return {**s, 'y2': 1, 'y': -.3 if g.speed[0] > 5 else 0}
    if m['kind'] == 'flock':                                     # behind the sheep, seen from the fold
        e, n = t[0] - H.FOLD[0], t[1] - H.FOLD[1]
        far = math.hypot(e, n) or 1
        t, height = (t[0] + e / far * 38, t[1] + n / far * 38), 20
    elif m['kind'] == 'winch' and not m['aboard']:
        height = 8
    e, n = t[0] - g.place[0], t[1] - g.place[1]
    far, off = math.hypot(e, n), math.remainder(math.atan2(e, n) - g.heading, 2 * math.pi)
    if m['kind'] == 'fire' and t != H.POND:
        s['x'], s['y'] = max(-1, min(1, off * 2.5)), max(-.7, min(1, (far - g.height() * 3.5 - g.speed[0] * 1.9) / 40)) if abs(off) < .5 else 0
        s['throw'] = any(math.dist(q[:2], g.aim()) < 17 for q in m['spots'])
        s['y2'] = max(-1, min(1, (20 - g.above) * .12))
        return s
    ahead, side = math.cos(off) * far, math.sin(off) * far
    if far > 25:
        s['x'], s['y'] = max(-1, min(1, off * 2.5)), max(-1, min(1, (ahead - g.speed[0] * 2.2) / 45)) if abs(off) < .6 and g.above > min(15, far / 6) else 0
    else:
        s['y'], s['x2'] = max(-.6, min(.6, (ahead - g.speed[0] * 2) / 12)), max(-.8, min(.8, (side - g.speed[1] * 1.4) / 8))
    s['y2'] = max(-1, min(1, ((45 if far > 60 else height) - g.above) * .12 - (.5 if height == 0 and far < 18 else 0)))
    return s


@pytest.fixture(scope='module')
def open_heath(home, tmp_path_factory):
    """The same hills with a single wood where the winch is needed."""
    path = tmp_path_factory.mktemp('open')
    (path / 'heights.f32').write_bytes((home / 'heights.f32').read_bytes())
    land = Land(path)
    e, n = np.concatenate([np.random.default_rng(2).normal(w, 40, (300, 2)) for w in H.WOODS]).T
    np.stack([e, n, [land.floor(a, b) for a, b in zip(e, n)], 0 * e + 16, 0 * e, 0 * e], 1).astype('<f4').tofile(path / 'trees.f32')
    return path


def test_a_whole_duty_can_be_won_and_is_remembered(open_heath):
    from leaderboard import Leaderboard
    game, texts = H.HeliGame(board=Leaderboard(), home=open_heath, seed=3), set()
    game.control('pad', gas=True)
    while game.phase == 'fly' and game.time < 900:
        game.control('pad', gas=False, **bot(game))
        game.step(STEP)
        if round(game.time / STEP) % 30 == 0:
            texts |= {t[0] for t in game.texts()}
            assert len(json.dumps(game.state())) < 3000
    assert game.phase == 'result' and [kind for kind, _ in game.log] == ['hiker', 'fire', 'flock', 'winch']
    assert all(points > H.SOLVED for _, points in game.log) and game.score == sum(points for _, points in game.log)
    texts |= {t[0] for t in game.texts()}
    fly(game, H.RESULT_S + 1, x=0, y=0, x2=0, y2=0)
    assert game.phase == 'name'
    fly(game, .1, gas=True)                                       # the letter A, then START
    texts |= {t[0] for t in game.texts() if len(t[0]) > 1}
    fly(game, 1.2, gas=False)
    fly(game, .1, join=True)
    assert game.phase == 'board' and game.board.entries[0]['name'] == 'A' and game.board.entries[0]['score'] == game.score
    texts |= {t[0] for t in game.texts()}
    numbers = {t for t in texts if t.strip('+0123456789 M') == '' or t.startswith('1 A ')}
    assert not [t for t in texts - numbers if german(t) == t]
    fly(game, H.BOARD_S + 1, join=False)
    assert game.demo and game.phase == 'fly'


@pytest.mark.parametrize('how', ('trees', 'ground', 'tent'))
def test_a_crash_costs_the_helicopter_and_the_mission(open_heath, how):
    game = H.HeliGame(home=open_heath, seed=1)
    game.control('pad', gas=True)
    if how == 'trees':
        e, n = H.WOODS[0]
        game.place = [e - 200, n, game.land.floor(e - 200, n) + 12]
        game.heading = math.pi / 2
        for _ in range(900):
            low = game.land.floor(*game.place[:2]) + 11
            game.control('pad', gas=False, y=1, y2=max(-1, min(1, (low - game.place[2]) * .3)))
            warned = game.danger
            game.step(STEP)
            if game.phase == 'crash':
                break
        assert warned
    elif how == 'ground':
        game.place = [900, 1500, game.land.floor(900, 1500) + 40]
        fly(game, 15, gas=False, y=1, y2=-1)
    else:
        game.place = [H.BASE[0] - 27, H.BASE[1], game.land.floor(*H.BASE) + 20]
        fly(game, 9, gas=False, y2=-1)
    assert game.phase == 'crash' or game.number == 1
    assert game.log == [('hiker', 0)]
    if game.phase == 'crash':
        assert any(t[0] == 'wreck' for t in game.things()) and all(german(t[0]) != t[0] for t in game.texts())
        fly(game, H.CRASH_S, y=0, y2=0)
    assert game.phase == 'fly' and game.mission['kind'] == 'fire' and game.apart(*H.BASE) < 5 and game.wreck is None


def test_nobody_doing_anything_loses_every_mission_but_no_helicopter(open_heath):
    game = H.HeliGame(home=open_heath)
    game.control('pad', gas=True)
    for i in range(int(900 / STEP)):
        if i % 600 == 0:
            game.control('pad', gas=False, x2=.2 if i // 600 % 2 else 0)            # still there
        game.step(STEP)
        if game.phase != 'fly':
            break
    assert game.phase == 'result' and [p for _, p in game.log] == [0] * 4


def test_missions_are_drawn_as_whole_triangles(home):
    from heli_things import Things, dial
    land = Land(home)
    things, eye = Things(land.floor), (1000.0, 1000.0, 150.0)
    for thing in (['pad', 1615, 265, 100], ['pond', 1255, 905, 100, 28], ['fold', 1225, 1655, 100, 20]):
        part = things.standing(thing)
        assert part.shape[1] == 10 and len(part) % 3 == 0 and np.isfinite(part).all() and part is things.standing(thing)
        assert np.hypot(part[:, 0] - thing[1], part[:, 1] - thing[2]).max() < 45
    everything = [['person', 1010, 1020, 100, 1],
                  ['smoke', 1010, 1020, 100, 0, 1.0], ['smoke', 1010, 1020, 100, 3, 1.0], ['fire', 1010, 1050, 100, .7], ['sheep', 1010, 1030, 100, 1.0, 3.0],
                  ['aim', 1010, 1030, 100, 15, 1], ['wreck', 1010, 1030, 100, 1.0, .5], ['beam', 1500, 1500, 100]]
    for thing in everything:
        for part in things.build([thing], 12.3, .02, eye):
            assert part.shape[1] == 10 and len(part) % 3 == 0 and np.isfinite(part).all() and part.dtype == np.float32
            if len(part):
                assert np.hypot(part[:, 0] - thing[1], part[:, 1] - thing[2]).max() < 90 or thing[0] == 'aim'
    solid, flat, puffs = things.build(everything, 12.3, .02, eye)
    assert len(solid) > 150 and len(flat) and len(puffs) > 500
    assert [p.shape for p in things.build([], 0, 0, eye)] == [(0, 10)] * 3
    assert all(len(b) == 8 for b in dial(100, -50, False)) and max(abs(v) for v in dial(500, -500, False)[-1][:4]) < 5.2


def test_list_of_trees_holds_what_is_in_view(home):
    trees = Trees(home)
    cores, leaves, near, near_leaves = trees.seen(1300, 1300, .5, .5)
    far = np.hypot(cores[:, 0] - 1300, cores[:, 1] - 1300)
    assert (np.diff(far) >= -1e-3).all() and far.max() < 2700
    assert (far[:near] <= 320.1).all() and (far[near:] >= 319.9).all()
    back = np.hypot(leaves[:, 0] - 1300, leaves[:, 1] - 1300)
    assert (np.diff(back) <= 1e-3).all() and (back[len(back) - near_leaves:] <= 320.1).all()
    e, n = trees.table[:, 0] - 1300, trees.table[:, 1] - 1300
    inside = (np.hypot(e, n) < 600) & (np.abs(np.arctan2(e, n) - .5) < .5)
    assert inside.sum() > 50 and {tuple(t) for t in trees.table[inside][:, :2]} <= {tuple(t) for t in cores[:, :2]}
    lister = Lister(home)
    try:
        lister.ask(1300, 1300, .5, .5)
        answer = lister.take(wait=True)
        assert answer[0] == cores.tobytes() and answer[1] == leaves.tobytes() and answer[2:] == (len(cores), near, len(leaves), near_leaves)
        assert lister.take() is None
    finally:
        lister.close()


def test_without_the_country_the_game_says_so(tmp_path):
    with pytest.raises(FileNotFoundError):
        H.HeliGame(home=tmp_path)
