"""Start-up gate: "on" means every projector shows its picture, curtains closed.

All 12 projectors get the same treatment; no number or model is special:
  1. Every Pi whose projector is off renews its HDMI output, so the projector
     starts up on a fresh and steady signal.
  2. The projectors switch on together and each is asked for its picture.
  3. A projector without one, or without an answer, gets a new HDMI link, then a restart.

A normal start (Node-RED, guests) never waits for a person. A projector that
stays broken is reported to staff and the show starts anyway. The staff check
also puts each projector's number on its wall and waits for one confirmation,
because nothing in the room reports the curtain position.
"""
import asyncio
import re
import time

import projector_link

COUNT = 12
CAPABILITY = 'room_gate_v1'
REPAIRS = 2
WALLS = {0: 'front wall', 1: 'right wall', 2: 'back wall', 3: 'left wall'}
SIDES = ('left', 'middle', 'right')


def place(number):
    return f'projector {number} ({WALLS[(number - 1) // 3]}, {SIDES[(number - 1) % 3]})'


class RoomGate:
    # Delays are attributes so tests can run the real sequence quickly.
    tick_s = 2
    hdmi_off_s = 5
    patience_s = 25           # the slowest projector needed 8 s to lock on
    cooldown_s = 15
    power_timeout_s = 150
    node_timeout_s = 90
    confirm_timeout_s = 900

    def __init__(self, controller, picture=projector_link.picture):
        self.controller = controller
        self.picture = picture
        self.state = 'idle'       # idle | starting | checking | passed | failed
        self.message = ''
        self.staff = False        # numbers on the walls, confirmation required
        self.faults = []          # projectors the show started without
        self.projectors = {}
        self._actions = None
        self._repairs = {}
        self._receipts = {}
        self._misses = {}         # when a projector first answered without a picture
        self._losses = {}         # consecutive bad answers during a show

    # ---- state for the website ------------------------------------------
    @property
    def enabled(self):
        return bool(self.controller.devices.base)

    @property
    def passed(self):
        return not self.enabled or self.state == 'passed'

    @property
    def time_budget_s(self):
        """Upper bound for callers that wait on a complete start."""
        repair = 3 * self.power_timeout_s + self.cooldown_s + 3 * self.patience_s + 30
        return self.node_timeout_s + REPAIRS * repair + 120

    def snapshot(self):
        return {'enabled': self.enabled, 'state': self.state, 'message': self.message,
                'staff': self.staff, 'faults': [place(n) for n in self.faults],
                'projectors': [{'nr': n, **row} for n, row in sorted(self.projectors.items())],
                'can_confirm': self.staff and self.state == 'checking' and not self.open_problems()}

    async def _publish(self, message=None):
        if message is not None:
            self.message = message
        await self.controller._broadcast_web({'type': 'room_gate', 'gate': self.snapshot()})

    def open_problems(self):
        return [n for n, row in sorted(self.projectors.items())
                if row['status'] not in ('ok', 'look')]

    async def invalidate(self, reason):
        if self.state == 'passed':
            self.state = 'idle'
            await self._publish(reason)

    # ---- mapping ---------------------------------------------------------
    def node_for(self, number):
        mapping = self.controller.devices.config.get('nodes', {})
        if str(number) in mapping:
            return mapping[str(number)]
        matches = [n for n in self.controller.room.nodes()
                   if re.search(rf'(?:^|\D)0*{number}$', n)]
        if len(matches) != 1:
            raise RuntimeError(f'No unique render node belongs to {place(number)}; '
                               'set room_devices.nodes in the room model')
        return matches[0]

    def _device(self, number):
        return next((p for p in self.controller.devices.snapshot['beamer']
                     if p.get('nr') == number), {})

    # ---- operator input --------------------------------------------------
    async def action(self, message):
        kind = message.get('action')
        if not self.staff or self.state != 'checking' or self._actions is None:
            raise ValueError('No staff check is running')
        if kind == 'confirm':
            problems = self.open_problems()
            if problems:
                raise ValueError('Not ready: ' + ', '.join(place(n) for n in problems))
            self._actions.put_nowait(('confirm', None))
        elif kind == 'repair':
            number = message.get('projector')
            if type(number) is not int or not 1 <= number <= COUNT:
                raise ValueError('Unknown projector')
            if number not in self._repairs:
                self._actions.put_nowait(('repair', number))
        elif kind == 'curtains':
            await self.close_curtains()
        else:
            raise ValueError('Unknown room check action')

    def receipt(self, node, message):
        waiter = self._receipts.get(node)
        if waiter and not waiter.done():
            waiter.set_result(message.get('error'))

    # ---- start sequence --------------------------------------------------
    async def close_curtains(self):
        # Node-RED accepts the request but reports no position.
        for curtain in ('curtain/1', 'curtain/2'):
            await self.controller.devices.command(curtain, 'zu')

    async def run(self, staff=False):
        if not self.enabled:
            return
        if self.state == 'passed' and not staff:
            await self.close_curtains()
            return
        self.state = 'starting'
        self.staff = staff
        self.faults = []
        self.projectors = {}
        self._actions = asyncio.Queue()
        self._repairs = {}
        self._misses = {}
        self._losses = {}
        try:
            await self._publish('Closing curtains and switching projectors on')
            await self.close_curtains()
            await self._wait_for_nodes()
            await self._fresh_signals()
            await self._power_on()
            self.projectors = {n: {'name': self._device(n).get('name', ''), 'status': 'checking',
                                   'detail': '', 'repairs': 0} for n in range(1, COUNT + 1)}
            self.state = 'checking'
            await self._publish('Checking every picture')
            await (self._check_until_confirmed() if staff else self._check_unattended())
            await self.close_curtains()
            self.state = 'passed'
            if self.faults:
                text = 'Started with a fault: ' + ', '.join(
                    f"{place(n)}: {self.projectors[n]['detail']}" for n in self.faults)
                self.controller.events.record('projector_fault', error=text)
            else:
                text = 'All projectors confirmed' if staff else 'Room ready'
            await self._publish(text)
        except BaseException as exc:
            self.state = 'failed'
            self.message = 'Room check cancelled' if isinstance(exc, asyncio.CancelledError) else str(exc)
            await self._stop_repairs()
            await self._publish()
            raise
        finally:
            self._actions = None
            if staff:
                await self.controller._broadcast_nodes({'cmd': 'check_picture', 'number': None})

    async def _wait_for_nodes(self):
        wanted = {n: self.node_for(n) for n in range(1, COUNT + 1)}
        deadline = time.monotonic() + self.node_timeout_s
        while True:
            missing = [n for n, node in wanted.items() if node not in self.controller.nodes]
            if not missing:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('Raspberry Pi offline for ' + ', '.join(place(n) for n in missing))
            await self._publish('Waiting for the Raspberry Pi of ' + ', '.join(place(n) for n in missing))
            await asyncio.sleep(self.tick_s)
        old = [node for node in wanted.values()
               if CAPABILITY not in self.controller.node_info.get(node, {}).get('capabilities', [])]
        if old:
            raise RuntimeError('Upgrade nodes for the room check: ' + ', '.join(old))

    async def _fresh_signals(self):
        """Renew HDMI before power-on; never disturb a projector that is running."""
        await self.controller.devices.refresh()
        off = [n for n in range(1, COUNT + 1) if self._device(n).get('ist') == 'aus']
        results = await asyncio.gather(*(self._reset_hdmi(self.node_for(n)) for n in off),
                                       return_exceptions=True)
        # The picture check after power-on decides whether this mattered.
        for number, result in zip(off, results):
            if isinstance(result, Exception):
                self.controller.events.record('hdmi_reset_failed', node=self.node_for(number), error=str(result))

    async def _power_on(self):
        devices = self.controller.devices
        try:
            await devices.ready(self.controller._broadcast_web)
        except RuntimeError:
            # One dead projector must not cost guests the show.
            if devices.snapshot.get('error') or not any(
                    self._device(n).get('ist') == 'an' for n in range(1, COUNT + 1)):
                raise

    async def _show_numbers(self):
        for number in range(1, COUNT + 1):
            node = self.node_for(number)
            shown = self.controller.heartbeats.get(node, {}).get('check_picture')
            if number not in self._repairs and shown != number:
                await self.controller._send_node(node, {'cmd': 'check_picture', 'number': number})

    async def _check_unattended(self):
        """Repair what can be measured, then start. Never wait for a person."""
        while True:
            await self._check_pictures()
            if self._repairs:
                await self._publish('Repairing ' + ', '.join(place(n) for n in sorted(self._repairs)))
            elif not any(row['status'] == 'checking' for row in self.projectors.values()):
                self.faults = self.open_problems()
                return
            await asyncio.sleep(self.tick_s)

    async def _check_until_confirmed(self):
        deadline = time.monotonic() + self.confirm_timeout_s
        while True:
            await self._show_numbers()
            await self._check_pictures()
            problems = self.open_problems()
            if self._repairs:
                text = 'Repairing ' + ', '.join(place(n) for n in sorted(self._repairs))
            elif problems:
                text = 'Needs attention: ' + ', '.join(
                    f"{place(n)}: {self.projectors[n]['detail']}" for n in problems)
            else:
                text = 'Look around: is every number 1 to 12 visible and are both curtains closed?'
            await self._publish(text)
            try:
                kind, number = await asyncio.wait_for(self._actions.get(), self.tick_s)
            except asyncio.TimeoutError:
                kind = None
            if kind == 'repair' and number not in self._repairs:
                self._start_repair(number, restart=True)
            elif kind == 'confirm':
                # The picture may have changed between the tap and this point.
                await self._check_pictures()
                if not self.open_problems():
                    return
            if self._repairs:
                # Waiting on a cooling projector must not use up the operator's time.
                deadline = time.monotonic() + self.confirm_timeout_s
            elif time.monotonic() >= deadline:
                raise RuntimeError('Room check was not confirmed. ' + self.message)

    async def _read(self, number):
        address = self._device(number).get('ip')
        if not address:
            return {'signal': 'unverifiable', 'detail': 'projector address unknown'}
        return await asyncio.to_thread(self.picture, address)

    async def _check_pictures(self):
        for number, task in list(self._repairs.items()):
            if task.done():
                del self._repairs[number]
                if not task.cancelled() and task.exception():
                    self.projectors[number].update(status='failed', detail=str(task.exception()))
                else:
                    self.projectors[number].update(status='checking', detail='')
                    self._misses.pop(number, None)
        numbers = [n for n in self.projectors if n not in self._repairs]
        for number, result in zip(numbers, await asyncio.gather(*(self._read(n) for n in numbers))):
            self._judge(number, result)

    def _judge(self, number, result):
        row, signal = self.projectors[number], result['signal']
        powered = self._device(number)
        if powered.get('ist') != 'an' or powered.get('antwortet') is not True:
            row.update(status='failed', detail='projector does not switch on')
            return
        elif signal == 'ok':
            row.update(status='ok', detail=result['detail'])
            self._misses.pop(number, None)
            return
        elif signal == 'unverifiable':
            # A failed repair stays failed until the operator requests another.
            if row['status'] != 'failed':
                row.update(status='look', detail='check by eye')
            return
        # A projector that has just started still needs time to lock on.
        since = self._misses.setdefault(number, time.monotonic())
        if time.monotonic() - since < self.patience_s:
            if row['status'] != 'failed':
                row.update(status='checking', detail=result['detail'])
        # Without a usable signal projector 4 often did not answer in time, so a
        # missing answer is repaired exactly like a missing picture.
        elif row['repairs'] < REPAIRS:
            self._start_repair(number)
        else:
            row.update(status='failed', detail=f"{'no answer: ' if signal == 'unknown' else ''}{result['detail']} after {row['repairs']} repairs; "
                                               'check HDMI cable and connectors')

    # ---- repair ----------------------------------------------------------
    def _start_repair(self, number, restart=False):
        row = self.projectors[number]
        row.update(status='repairing', detail='resetting HDMI', repairs=row['repairs'] + 1)
        self._repairs[number] = asyncio.create_task(self._repair(number, restart))

    async def _stop_repairs(self):
        tasks, self._repairs = list(self._repairs.values()), {}
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _repair(self, number, restart):
        """Fresh HDMI link first; then restart the projector on a steady signal.

        A person who sees a wrong picture outranks the projector's answer, so
        their request always includes the restart.
        """
        await self._reset_hdmi(self.node_for(number))
        if self.staff:
            await self.controller._send_node(self.node_for(number), {'cmd': 'check_picture', 'number': number})
        if await self._picture_returns(number) and not restart:
            return
        devices, target = self.controller.devices, f'beamer/{number}'
        self.projectors[number]['detail'] = 'switching projector off'
        await devices.command(target, 'off')
        await self._wait_power(number, 'aus')
        self.projectors[number]['detail'] = 'cooling down'
        await asyncio.sleep(self.cooldown_s)
        self.projectors[number]['detail'] = 'switching projector on'
        await devices.command(target, 'on')
        try:
            await self._wait_power(number, 'an')
        except RuntimeError:
            await devices.command(target, 'on')
            await self._wait_power(number, 'an')
        await self._picture_returns(number)

    async def _picture_returns(self, number):
        deadline = time.monotonic() + self.patience_s
        while True:
            await asyncio.sleep(self.tick_s)
            if (await self._read(number))['signal'] == 'ok':
                return True
            if time.monotonic() >= deadline:
                return False

    async def _reset_hdmi(self, node):
        waiter = self._receipts[node] = asyncio.get_running_loop().create_future()
        try:
            await self.controller._send_node(node, {'cmd': 'hdmi_reset', 'off_s': self.hdmi_off_s})
            try:
                error = await asyncio.wait_for(waiter, self.hdmi_off_s + 10)
            except asyncio.TimeoutError:
                raise RuntimeError(f'{node} did not confirm the HDMI reset') from None
            if error:
                raise RuntimeError(f'{node}: HDMI reset failed: {error}')
        finally:
            self._receipts.pop(node, None)

    async def _wait_power(self, number, wanted):
        deadline = time.monotonic() + self.power_timeout_s
        while time.monotonic() < deadline:
            await self.controller.devices.refresh()
            if not self.controller.devices.snapshot.get('error') and self._device(number).get('ist') == wanted:
                return
            await asyncio.sleep(self.tick_s)
        raise RuntimeError(f'{place(number)} did not switch {"on" if wanted == "an" else "off"}')

    # ---- supervision after the gate --------------------------------------
    async def supervise(self):
        """Report a picture lost after confirmation. Never interrupts a show."""
        if not self.enabled or self.state != 'passed':
            return
        lost = []
        if not self.controller.devices.snapshot.get('error'):
            results = await asyncio.gather(*(self._read(n) for n in range(1, COUNT + 1)))
            if self.state != 'passed':
                return
            for number, result in enumerate(results, 1):
                bad = self._device(number).get('ist') != 'an' or result['signal'] == 'missing'
                bad = bad and number not in self.faults
                self._losses[number] = self._losses.get(number, 0) + 1 if bad else 0
                if self._losses[number] >= 2:
                    lost.append(number)
        if lost:
            text = 'Picture lost: ' + ', '.join(place(n) for n in lost)
            await self.invalidate(text)
            await self.controller._broadcast_web({'type': 'error', 'message': text})
