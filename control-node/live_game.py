"""Run a live game for the whole room: 60 steps a second, every Pi draws it."""
import asyncio
import json
import os
import time

from gamepad import Gamepads
from heli_game import HeliGame
from leaderboard import Leaderboard
from screen_share import ScreenRoom
from space_game import SpaceGame
from kart_game import KartGame
from wall_language import german

GAMES = {'game:space': lambda board: SpaceGame(board=board),
         'game:space-monster': lambda board: SpaceGame(monster_first=True, board=board),
         'game:kart': lambda board: KartGame(board=board),
         'game:heli': lambda board: HeliGame(board=board),
         'game:screen': lambda board: ScreenRoom(board)}
STEP_S = 1 / 60
# Direction 180 is the front wall with projectors 1, 2 and 3; 270 the right (4 to 6), 0 the back (7 to 9), 90 the left.
TURN = 0
READY_S = 20
PAIRING_S = 45          # View button during a game
LANGUAGE_S = 120        # an empty room goes back to German after this
DRIVING = ('grid', 'race', 'fly', 'name')


class LiveGame:
    def __init__(self, controller, clock_ns):
        self.controller, self.clock_ns = controller, clock_ns
        self.name = self.game = self._task = None
        self._ready, self._feeds, self._latest = set(), {}, None
        self._pads = {}

    @property
    def active(self):
        return self.name is not None

    async def start(self, name):
        c = self.controller
        nodes = c.room.nodes()
        old = [n for n in nodes if n in c.nodes and 'live_game_v1' not in c.node_info.get(n, {}).get('capabilities', [])]
        if old:
            raise RuntimeError('upgrade nodes for live games: ' + ', '.join(old))
        self.name, self.game, self._ready = name, GAMES[name](self._board(name)), set()
        self.walls = self._corners(nodes)
        if hasattr(self.game, 'begin'):
            await self.game.begin(self.controller)
        for node in nodes:
            await self.join_node(node)
        # A dead Pi leaves one dark section; the others still play.
        limit = time.monotonic() + READY_S
        while not self._ready >= {n for n in nodes if n in c.nodes}:
            if time.monotonic() > limit:
                break
            await asyncio.sleep(.05)
        if not self._ready:
            await self.stop()
            raise RuntimeError('no render node could start the game')
        self._task = asyncio.create_task(self._run())

    def _corners(self, nodes):
        """Middle and half width of each wall in the game's degrees; the curtains are wider than the solid walls."""
        # Around the room by direction: the names sort as 1, 10, 11, 12, 2.
        room = sorted((self.controller.room.entry_for(n)['source_region'] for n in nodes), key=lambda r: r['x']) if len(nodes) == 12 else []
        spans = [(min(r['x'] for r in room[i:i + 3]) * 360, max(r['x'] + r['w'] for r in room[i:i + 3]) * 360) for i in range(0, len(room), 3)]
        walls = [[round((a + b) / 2 % 360, 2), round((b - a) / 2, 2)] for a, b in spans]
        fits = len(walls) == 4 and all(abs((m - w + 180) % 360 - 180) < 12 and 30 < half < 60 for (m, half), w in zip(walls, (180, 270, 0, 90)))
        if not fits:
            print(f'[game] walls not recognised, using four equal ones: {walls}')
            walls = [[w, 45.0] for w in (180, 270, 0, 90)]
        return [[round((m - TURN) % 360, 2), half] for m, half in walls]

    def _board(self, name):
        """Each game keeps its own list; it survives restarts and updates."""
        state = os.environ.get('IMMERSIVE_STATE_DIR')
        return Leaderboard(os.path.join(state, 'leaderboard-' + name.partition(':')[2] + '.json') if state else None)

    async def _save(self, board):
        try:
            await asyncio.to_thread(board.save)
        except OSError as exc:
            print(f'[game] leaderboard not saved: {exc}')

    async def join_node(self, node):
        await self.controller._send_node(node, {'cmd': 'game_start', 'game': self.name, 'turn': TURN,
                                                'clock_port': self.controller.clock_port})

    def node_ready(self, node):
        if self.active:
            self._ready.add(node)

    def node_gone(self, node):
        self._ready.discard(node)
        feed = self._feeds.pop(node, None)
        if feed:
            feed.cancel()

    def pad(self, player, message):
        """Stick from the phone page, or a controller paired with that phone."""
        def number(key):
            value = message.get(key, 0)
            return max(-1.0, min(1.0, float(value))) if type(value) in (int, float) and value == value else 0.0
        self._pads[player] = {'x': number('x'), 'y': number('y'), 'x2': number('x2'), 'y2': number('y2'), 'fire': message.get('fire') is True,
                              'join': message.get('join') is True, 'swap': message.get('swap') is True,
                              'throw': message.get('throw', message.get('fire')) is True, 'drift': message.get('drift') is True,
                              'gas': message['gas'] is True if 'gas' in message else None, 'brake': message.get('brake') is True}

    def leave(self, player):
        self._pads.pop(player, None)
        if self.game:
            self.game.leave(player)

    def _pairing(self, now, states):
        """Keep the walls ready for new controllers whenever nobody plays."""
        radio = self.controller.bluetooth
        held = any(s.pop('menu') for s in states.values())       # View button: menu during a game
        pressed, self._menu_held = held and not self._menu_held, held
        if self._known is not None:
            for player in states.keys() - self._known:           # switched on or just paired: that person wants to play
                states[player]['join'] = True
        came, self._known = self._known is not None and bool(states.keys() - self._known), set(states)
        demo = self.game.demo
        waiting = self.game.phase == 'wait' or demo
        # Never over the picture of somebody who plays: a kart race uses the free walls, the space crew looks ahead.
        taken = {p.get('wall') for p in self.game.crew.values()}
        walls = (0, 180) if waiting else (0,) if None in taken else tuple(w for w in (0, 90, 180, 270) if w not in taken)
        if waiting:
            self._auto = True
            if radio.until - now < 10:
                radio.open(30)
        elif self._auto or (pressed and radio.until > now) or (radio.until > now and came):
            self._auto = False
            radio.close()                                        # searching costs radio time while playing
        elif pressed and walls:
            radio.open(PAIRING_S)
        if radio.until <= now or (demo and not radio.busy):
            return []
        if radio.error:
            news = 'BLUETOOTH IS NOT WORKING', 1
        elif radio.busy:
            news = 'CONTROLLER FOUND   CONNECTING', 6
        elif now - radio.failed_at < 6:
            news = 'THAT DID NOT WORK   HOLD THE BUTTON AGAIN', 1
        elif waiting and states and not demo:
            news = f"{len(states)} CONTROLLER{'S' * (len(states) > 1)} READY   PRESS A", 2
        else:
            news = 'SEARCHING FOR CONTROLLERS', 0
        return [[text, wall, y, size, colour] for wall in walls for text, y, size, colour in (
            ('1  PRESS THE XBOX BUTTON', -4.6, 1.25, 5), ('2  HOLD THE SMALL BUTTON ON TOP', -6.7, 1.25, 5),
            ('   UNTIL THE LOGO FLASHES FAST', -8.5, 1.25, 5), (news[0], -11.6, 1.5, news[1]))]

    def _languages(self, now, states):
        """X switches between German and English, except while people drive or write a name."""
        held = {player for player, s in states.items() if s.pop('language', False)}
        fresh, self._language_held = held - self._language_held, held
        idle = self.game.demo or self.game.phase == 'wait'
        if idle or self.game.phase not in DRIVING:
            if fresh:
                self._german, self._language_at = not self._german, now
        if not idle:
            self._language_at = now
        elif now - self._language_at > LANGUAGE_S:
            self._german = True
        return idle or self.game.phase == 'lobby'

    def _on_walls(self, texts, offer):
        """Every line in the language of the people in the room."""
        if self._german:
            typed = self.game.phase == 'name'
            texts = [[text if typed and size >= 2.2 and text not in ('FINISHED', 'SPACE') else german(text), *rest]
                     for text, *rest in texts for size in rest[2:3]]
        if offer:
            texts = texts + [['X   ENGLISH' if self._german else 'X   DEUTSCH', wall, -14.4, 1.0, 0] for wall in (0, 90, 180, 270)]
        return texts

    async def _feed(self, node, wake):
        """One sender per Pi, always the newest state: a slow Pi delays nobody."""
        ws = self.controller.nodes.get(node)
        try:
            while ws is not None:
                await wake.wait()
                wake.clear()
                await ws.send(self._latest)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            if self._feeds.get(node) is asyncio.current_task():
                del self._feeds[node]

    async def _run(self):
        pads = Gamepads()
        self._auto, self._menu_held, self._known = False, False, None
        self._german, self._language_held, self._language_at = True, set(), 0.0
        wakes, next_scan, next_news, due = {}, 0.0, 0.0, time.monotonic()
        try:
            while True:
                now = time.monotonic()
                if now >= next_scan:
                    await asyncio.to_thread(pads.scan)
                    next_scan = now + 2
                states, gone = pads.read()
                for player in gone:
                    self.game.leave(player)
                offer = self._languages(now, states)
                menu = self._pairing(now, states)
                for player, state in {**states, **self._pads}.items():
                    self.game.control(player, **state)
                self.game.step(STEP_S)
                state = self.game.state()
                state['texts'] = self._on_walls(menu + (state['texts'] if self.game.phase != 'fly' or not menu else []), offer)
                state['german'] = self._german
                state['walls'] = self.walls
                state['pair'] = sorted({t[1] for t in menu})
                if self.game.board.changed:
                    self.game.board.changed = False
                    self._saving = asyncio.create_task(self._save(self.game.board))
                self._latest = json.dumps({'cmd': 'game_state', 't': self.clock_ns(), **state},
                                          separators=(',', ':'))
                for node in self._ready:
                    if node not in self._feeds:
                        wakes[node] = asyncio.Event()
                        self._feeds[node] = asyncio.create_task(self._feed(node, wakes[node]))
                    wakes[node].set()
                if now >= next_news:
                    next_news = now + .5
                    await self.controller._broadcast_web({'type': 'game', **self.game.news()})
                due += STEP_S
                if due < time.monotonic() - .25:      # never replay lost time in fast motion
                    due = time.monotonic()
                await asyncio.sleep(max(0, due - time.monotonic()))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            asyncio.get_running_loop().create_task(self.controller._fail_session(f'game stopped: {exc}'))
        finally:
            pads.close()
            if self._auto:
                self.controller.bluetooth.close()

    async def stop(self):
        task, self._task = self._task, None
        for running in [task, *self._feeds.values()]:
            if running and running is not asyncio.current_task():
                running.cancel()
        if task and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)
        self._feeds.clear()
        self._ready.clear()
        if hasattr(self.game, 'end'):
            await self.game.end()
        self.name = self.game = None
