import ast
from pathlib import Path
import re
import sys
from types import SimpleNamespace

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT / 'render-node'), str(ROOT)]

import live_game
import wall_language as W
from shared.heide_track import COURSES, CUPS
from space_scene import FONT


def words(path):
    """Every capital word a game can put on a wall."""
    tree = ast.parse((ROOT / path).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield from ((w, node.value) for w in re.findall(r"[A-Z]{2,}", node.value) if not re.search('[a-z_]', node.value))


def test_no_word_of_the_games_is_forgotten():
    known = set(re.findall('[A-Z]{2,}', ' '.join(W.LINES) + ' ' + ' '.join(p.pattern for p, _ in W.RULES)))
    fine = {'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'CREW', 'DEUTSCH', 'ENGLISH'}
    missing = {(p, w, s) for p in ('control-node/kart_game.py', 'control-node/space_game.py', 'control-node/live_game.py', 'shared/heide_track.py')
               for w, s in words(p) if w not in known | fine}
    assert not missing


def test_lines_with_names_and_numbers():
    for english, german in {
            'YOU ARE THE SHEEP': 'DU BIST DIE SCHNUCKE', 'SHEPHERD WINS THE FULL CUP': 'DER SCHÄFER GEWINNT DEN GESAMTPOKAL',
            'POTATO FROM WOLF': 'KARTOFFEL VOM WOLF', 'SHEEP SH@#!T FROM SHEEP': 'HEIDSCHNUCKENKÖTEL VON DER SCHNUCKE', 'YOU HIT BEEKEEPER': 'IMKER GETROFFEN',
            '2ND   FINISHED': 'PLATZ 2   IM ZIEL', 'YOU ARE 1ST   40 CUP POINTS': 'PLATZ 1   40 POKALPUNKTE',
            'HEATHER CUP   RACE 2 OF 4': 'HEIDEPOKAL   RENNEN 2 VON 4', 'SAND DUNES 0:31.20   PLACE 1 EVER': 'SANDDÜNEN 0:31.20   PLATZ 1 DER BESTENLISTE',
            '1 SHEEP     0:31.20    12': '1 SCHNUCKE  0:31.20    12', '>2 WOLF        6 POINTS': '>2 WOLF        6 PUNKTE',
            '3 CONTROLLERS READY   PRESS A': '3 CONTROLLER BEREIT   A DRÜCKEN', '+40': '+40',
            '1 SHEEP     0:31.20': '1 SHEEP     0:31.20',                       # a guest who calls themself SHEEP
            'BEST LAP EVER 0:29.10 SAVED': 'REKORDRUNDE 0:29.10 SAVED'}.items():
        assert W.german(english) == german


def test_courses_cups_and_letters_are_complete():
    assert set(W.COURSES) == {c.name for c in COURSES} and set(W.CUPS) == {name for name, _ in CUPS}
    assert all(c.trick in W.LINES for c in COURSES)
    german = [*W.LINES.values(), *(name for _, name in W.DRIVERS.values()), 'DU BIST NÄCHSTES SCHÜTZE RUNDE KOPPELN']
    assert not {ch for line in german for ch in line} - set(FONT)
    assert all(len(name) <= 9 for _, name in W.DRIVERS.values())


def room(phase='race', demo=False):
    game = live_game.LiveGame(None, None)
    game.game = SimpleNamespace(phase=phase, demo=demo)
    game._german, game._language_held, game._language_at = True, set(), 0.0
    return game


def press(game, now, x):
    return game._languages(now, {'a': {'language': x}})


def test_x_switches_the_language_only_outside_the_driving():
    game = room('lobby')
    assert press(game, 1, True) and not game._german
    press(game, 1.1, True)
    assert not game._german                                      # holding it changes nothing
    press(game, 1.2, False), press(game, 1.3, True)
    assert game._german
    game = room('race')
    assert not press(game, 1, True) and game._german
    assert room('race', demo=True)._languages(1, {}) is True


def test_empty_room_returns_to_german():
    game = room('race', demo=True)
    press(game, 10, True)
    press(game, 100, False)
    assert not game._german
    press(game, 131, False)
    assert game._german
    game._german, game.game.demo = False, False                  # but never while people play
    press(game, 900, False)
    assert not game._german


def test_walls_offer_the_other_language_and_keep_typed_names():
    game = room('name')
    lines = game._on_walls([['FINISHED', 180, .2, 2.2, 0], ['YOUR NAME', 180, 2.6, 1.2, 5], ['SAVED   ', 180, .2, 2.2, 0]], True)
    assert [t[0] for t in lines[1:3]] == ['DEIN NAME', 'SAVED   '] and lines[3][0] == 'X   ENGLISH'
    game._german = False
    assert game._on_walls([['YOUR NAME', 180, 2.6, 1.2, 5]], True)[0][0] == 'YOUR NAME'
    assert game._on_walls([], True)[0][0] == 'X   DEUTSCH'
