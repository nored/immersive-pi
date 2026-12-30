import asyncio
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / 'control-node'), str(ROOT)]
from roommodel import CALIBRATION, RoomModel
from test_space_game import master                       # noqa: F401  (a controller with two projectors)


def approve(room):
    room.save('good')
    room.approved_path.write_text(room.path.read_text())


def edit(room):
    blend = room.entry_for('a')['blend']
    blend['left']['width'] = .3
    room.update_field('a', 'blend', blend)


@pytest.mark.parametrize('damage', [lambda p: p.unlink(), lambda p: p.write_text(''), lambda p: p.write_text('{"nodes": [')])
def test_lost_or_damaged_calibration_falls_back_to_the_approved_one(tmp_path, damage):
    room = RoomModel(tmp_path / 'room.json')
    room.ensure_node('a')
    edit(room)
    approve(room)
    damage(room.path)
    again = RoomModel(room.path)
    assert again.entry_for('a')['blend']['left']['width'] == .3
    again.save('next')
    assert RoomModel(room.path).nodes() == ['a']


def test_without_any_file_the_room_is_empty(tmp_path):
    assert RoomModel(tmp_path / 'room.json').nodes() == []


def test_saving_never_touches_the_approved_copy(tmp_path):
    room = RoomModel(tmp_path / 'room.json')
    room.ensure_node('a')
    approve(room)
    before = room.approved_path.read_bytes()
    edit(room)
    room.save('experiment')
    assert room.approved_path.read_bytes() == before


def test_restore_brings_back_every_projector_but_never_during_a_show(master):
    room = master.room
    good = {n: {f: room.entry_for(n).get(f, {}) for f in CALIBRATION} for n in room.nodes()}
    approve(room)
    blend = room.entry_for('node-0')['blend']
    blend['left']['width'] = .4
    room.update_field('node-0', 'blend', blend)

    async def run():
        master.show['playing'] = True
        with pytest.raises(ValueError):
            await master._on_web_msg(json.dumps({'cmd': 'restore_calibration'}), origin='browser')
        assert room.entry_for('node-0')['blend'] == blend
        master.show['playing'] = False
        await master._on_web_msg(json.dumps({'cmd': 'restore_calibration'}), origin='browser')
    asyncio.run(run())
    for n in room.nodes():
        assert {f: room.entry_for(n).get(f, {}) for f in CALIBRATION} == good[n]
    assert all({'set_mesh', 'set_blend', 'set_black'} <= {m['cmd'] for m in node.got} for node in master.fakes)
