"""A guest cannot restart a show: hiccups are tolerated, failures heal themselves."""
import asyncio
import json
import types

import pytest

import controller as module
from roommodel import RoomModel


@pytest.fixture
def show(tmp_path, monkeypatch):
    monkeypatch.setattr(module, 'RESUME_DELAY_S', .01)
    room = RoomModel(tmp_path / 'room.json')
    for i in range(2):
        room.ensure_node(f'node-{i}')
    master = module.Controller(room, 0, 0, 0, media_dir=tmp_path)
    master.events.record = lambda kind, **k: log.append((kind, k))
    log, starts = [], []

    class Socket:
        async def send(self, data):
            pass

    async def prepare(name, media):
        starts.append(media)
        if master.broken:
            raise RuntimeError('decoder failed')

    async def play():
        begin()

    def begin():
        master._session = 's'
        master._members = ['node-0', 'node-1']
        master._coordinator = types.SimpleNamespace(
            spec=types.SimpleNamespace(offset_ns=lambda n: 33_000_000 * n, frame_index=lambda s: s),
            sequence=10**6, presented={'node-0': -1, 'node-1': -1}, last_seen={})
        master.show.update(playing=True, state='playing', media='film.immersive.json', error=None)

    master.broken = False
    master.cmd_prepare, master.cmd_play = prepare, play
    master.nodes.update({'node-0': Socket(), 'node-1': Socket()})
    master.begin, master.starts, master.log = begin, starts, log
    return master


async def shown(master, sequence, late_ms=0):
    for node in ('node-0', 'node-1'):
        late = late_ms if node == 'node-1' else 0
        await master._on_node_msg(node, json.dumps({'type': 'frame_presented', 'session': 's',
            'sequence': sequence, 'frame': sequence, 'presented_at_ns': 10**9 + int(late * 1e6),
            'presentation_error_ns': int(late * 1e6)}))


def test_single_late_frame_does_not_stop_the_show(show):
    async def run():
        show.begin()
        for sequence in range(200):
            await shown(show, sequence, 39.2 if sequence == 60 else 0)
        assert show.show['playing'] and show.show['error'] is None
        assert [k for k, _ in show.log] == ['late_frame']
        assert show.starts == []
    asyncio.run(run())


def test_constantly_late_frames_restart_the_film(show):
    async def run():
        show.begin()
        for sequence in range(module.LATE_FRAMES + 1):
            await shown(show, sequence, 40)
        assert show.show['state'] == 'error' and 'missed frame' in show.show['error']
        await asyncio.wait_for(show._resume_task, 2)
        assert show.starts == ['film.immersive.json'] and show.show['playing']
    asyncio.run(run())


def test_restart_waits_for_a_rebooting_pi(show):
    async def run():
        show.begin()
        gone = show.nodes.pop('node-1')
        await show._fail_session('node-1 disconnected')
        await asyncio.sleep(.1)
        assert show.starts == []
        show.nodes['node-1'] = gone
        await asyncio.wait_for(show._resume_task, 3)
        assert show.show['playing']
    asyncio.run(run())


def test_stop_wins_over_a_pending_restart(show):
    async def run():
        show.begin()
        await show._fail_session('node-1 disconnected')
        await show.cmd_stop()
        await asyncio.sleep(.1)
        assert show.starts == [] and show.show['state'] == 'stopped'
    asyncio.run(run())


def test_restarts_are_limited_and_the_error_stays_visible(show):
    async def run():
        show.begin()
        show.broken = True
        await show._fail_session('node-1: decoder failed')
        await asyncio.wait_for(show._resume_task, 3)
        assert len(show.starts) == module.RESUME_LIMIT
        assert show.show['state'] == 'error' and show.log[-1][0] == 'show_restart_given_up'
    asyncio.run(run())
