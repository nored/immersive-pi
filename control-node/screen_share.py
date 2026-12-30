"""Laptop screens floating in the heath: where each one hangs, and the relay of its picture to the projectors.

The guests' page (share_page.py) hands over one H.264 picture after the other. The Pis open a TCP port, say SHOW and
the number of a screen, and get every picture of it with its length in front. Nobody but the room's own Pis gets an answer there."""
import asyncio
import contextlib
import math

from share_page import SharePage

PORT = 8767
DELIMITER = b'\x00\x00\x00\x01\x09'
SCREENS = 4                                            # laptops at the same time, one for each wall
BEHIND = 12                                            # pictures a slow Pi may lag before it waits for the next full one


def has_keyframe(unit):
    at = unit.find(b'\x00\x00\x01')
    while at >= 0 and at + 3 < len(unit):
        if unit[at + 3] & 31 == 5:
            return True
        at = unit.find(b'\x00\x00\x01', at + 3)
    return False


class Channel:
    """One laptop's pictures. Never lets one slow Pi delay the others: it skips to the next full picture instead."""
    def __init__(self):
        self.sender, self.shows, self.pictures, self.colour, self.asked = None, {}, 0, [0, 0], False

    def take(self, unit):
        """One whole picture, from the laptop to every Pi that shows it."""
        full = has_keyframe(unit)
        self.pictures += 1
        for queue in self.shows.values():
            if queue.qsize() > BEHIND:
                while not queue.empty():
                    queue.get_nowait()
                queue.waiting = True
            if full:
                queue.waiting = False
            if not queue.waiting:
                queue.put_nowait(unit)

    def ask(self):
        """A projector joined: the laptop sends a full picture now instead of within two seconds."""
        async def now():
            await asyncio.sleep(.1)                    # several projectors join together
            self.asked = False
            if self.sender:
                with contextlib.suppress(Exception):
                    await self.sender.send('{"key": true}')
        if not self.asked:
            self.asked = True
            self.asking = asyncio.create_task(now())


class Relay:
    def __init__(self, allowed=lambda address: True):
        self.server, self.allowed = None, allowed
        self.channels = [Channel() for _ in range(SCREENS)]

    async def open(self, host='0.0.0.0', port=PORT):
        self.server = await asyncio.start_server(self._welcome, host, port)

    async def close(self):
        if self.server:
            self.server.close()
            self.server = None
        for channel in self.channels:
            for task in list(channel.shows):
                task.cancel()
            channel.shows.clear()
            channel.sender = None

    async def _welcome(self, reader, writer):
        task, channel = asyncio.current_task(), None
        try:
            if not self.allowed(writer.get_extra_info('peername')[0]):
                return
            word, number = (await asyncio.wait_for(reader.readline(), 5)).split()
            if word != b'SHOW' or not 0 <= int(number) < SCREENS:
                return
            channel = self.channels[int(number)]
            channel.shows[task] = queue = asyncio.Queue()
            queue.waiting = True                       # for a full picture
            channel.ask()
            while True:
                unit = await queue.get()
                writer.write(len(unit).to_bytes(4, 'big') + unit)
                await writer.drain()
        except (asyncio.CancelledError, asyncio.TimeoutError, OSError, ValueError):
            pass
        finally:
            if channel:
                channel.shows.pop(task, None)
            with contextlib.suppress(Exception):
                writer.close()


def apart(a, b):
    return abs((a - b + 180) % 360 - 180)


class Hanging:
    """One laptop's place in the room."""
    def __init__(self, az):
        self.home = az, *ScreenRoom.HOME[1:]
        self.goal, self.now = list(self.home), list(self.home)
        self.stick, self.seen, self.fresh = (0, 0, 0), None, -9.0

    def turn(self, az):
        self.goal[0] += (az - self.goal[0] + 180) % 360 - 180                 # the short way round


class ScreenRoom:
    """Behaves like a game: sticks move and size the first screen. Directions as in the games, 180 is the front."""
    HOME = 180.0, -4.9, 40.0                           # a 16:9 screen fills the height of the wall
    WALLS = 180, 270, 90, 0                            # in this order they are given away
    demo, phase = False, 'show'

    def __init__(self, board=None):
        self.board, self.crew = board, {}
        self.time, self.sticks, self.pressed = 0.0, {}, {}
        self.relay, self.page, self.hung = Relay(), None, {}

    async def begin(self, controller):
        def ours(address):
            return any(ws.remote_address and ws.remote_address[0].replace('::ffff:', '') == address for ws in controller.nodes.values())
        self.relay.allowed = ours
        self.page = SharePage(self.relay, screen=self)
        try:
            await self.relay.open()
            await self.page.open()
        except Exception:
            await self.end()
            raise

    async def end(self):
        if self.page:
            await self.page.close()
        await self.relay.close()

    def free_wall(self):
        """The first wall without a screen; if screens hang between the walls, the one with the most room."""
        room = {wall: min((apart(wall, h.goal[0]) for h in self.hung.values()), default=180) for wall in self.WALLS}
        return next((wall for wall in self.WALLS if room[wall] >= 60), max(self.WALLS, key=room.get))

    def hang(self, slot):
        self.hung[slot] = Hanging(self.free_wall())
        self.hung[slot].seen = self.relay.channels[slot].pictures

    def take_down(self, slot):
        self.hung.pop(slot, None)

    def taken(self, slot):
        """Walls on which somebody else's screen hangs."""
        return [wall for wall in self.WALLS if any(apart(wall, h.goal[0]) < 45 for other, h in self.hung.items() if other != slot)]

    def control(self, player, x=0, y=0, x2=0, y2=0, join=False, swap=False, gas=None, fire=False, **_):
        self.sticks[player] = x, y, x2 + y2 if abs(x2) + abs(y2) < 1.4 else math.copysign(1.4, x2 + y2)
        home, step = join or (fire if gas is None else gas), swap
        before = self.pressed.get(player, (True, True))
        self.pressed[player] = home, step
        if not self.hung:
            return
        slot = min(self.hung)
        if home and not before[0]:
            self.steer(slot, {'home': True})
        if step and not before[1]:                     # the next free wall
            at = (math.floor(self.hung[slot].goal[0] / 90 + .5) + 1) * 90
            self.steer(slot, {'wall': next((w % 360 for w in (at, at + 90, at + 180) if w % 360 not in self.taken(slot)), None)})

    def steer(self, slot, m):
        """The buttons on a guest's page: a wall, the start position, or a direction for as long as it is held."""
        hung = self.hung.get(slot)
        if not hung:
            return
        if m.get('wall') in self.WALLS and m['wall'] not in self.taken(slot):
            hung.turn(m['wall'])
        if m.get('home') is True:
            hung.goal[1:] = hung.home[1:]
            hung.turn(self.free_wall() if hung.home[0] in self.taken(slot) else hung.home[0])
        if 'move' in m:
            x, y, size = (max(-1, min(1, int(v))) for v in m['move'])
            hung.stick = .8 * x, .8 * y, .8 * size

    def leave(self, player):
        self.sticks.pop(player, None)
        self.pressed.pop(player, None)

    def step(self, dt):
        self.time += dt
        ease = 1 - math.exp(-9 * dt)
        for slot, hung in self.hung.items():
            for x, y, size in (hung.stick, *(self.sticks.values() if slot == min(self.hung) else ())):
                x, y, size = (0 if abs(v) < .14 else v * abs(v) for v in (x, y, size))
                hung.goal[0] += x * 55 * dt
                hung.goal[1] = max(-14, min(6, hung.goal[1] + y * 14 * dt))
                hung.goal[2] = max(16, min(84, hung.goal[2] * (1 + .7 * size * dt)))
            hung.now = [a + (b - a) * ease for a, b in zip(hung.now, hung.goal)]
            pictures = self.relay.channels[slot].pictures
            if pictures != hung.seen:
                hung.seen, hung.fresh = pictures, self.time

    def live(self, slot):
        return slot in self.hung and self.time - self.hung[slot].fresh < 3

    def state(self):
        """screens: number, direction, height, width, live, two marks for the colours. sign: address, code and its place."""
        screens = [[slot, round(h.now[0] % 360, 3), round(h.now[1], 3), round(h.now[2], 3), int(self.live(slot)), *self.relay.channels[slot].colour]
                   for slot, h in sorted(self.hung.items())]
        sign = []
        if self.page and len(self.hung) < SCREENS:     # the next guest's screen appears where the sign hangs
            sign = [self.page.name, self.page.code, self.free_wall(), self.HOME[1], 26.0 if self.hung else self.HOME[2]]
        return {'s': round(self.time, 3), 'screens': screens, 'sign': sign, 'texts': []}

    def news(self):
        live = sum(self.live(slot) for slot in self.hung)
        return {'crew': {}, 'info': ('Waiting for a screen' if not live else 'Screen is live' if live == 1 else f'{live} screens are live')}
