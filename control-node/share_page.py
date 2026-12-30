"""The guests' page: shows the screens of up to four laptops in the room and can do nothing else.

Browsers hand out the screen only on encrypted pages. With IMMERSIVE_SHARE_NAME, _CERT and _KEY the page uses a real
certificate; otherwise the room makes its own, and the browser asks once whether to trust it."""
import asyncio
import contextlib
from http import HTTPStatus
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import time

import websockets

from h264_label import clean

PAGE = Path(__file__).with_name('web') / 'share.html'
STORE = Path('/var/lib/immersive/share')
SILENT_S = 12


def own_address():
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as s:
        try:
            s.connect(('10.255.255.255', 1))                  # only asks the routing table, sends nothing
            return s.getsockname()[0]
        except OSError:
            return '127.0.0.1'


def certificate(name, store):
    """The room's own certificate, made once for each address."""
    store.mkdir(parents=True, exist_ok=True)
    cert, key, made_for = store / 'cert.pem', store / 'key.pem', store / 'name'
    if not (cert.exists() and key.exists() and made_for.exists() and made_for.read_text() == name):
        kind = 'IP' if name.replace('.', '').isdigit() else 'DNS'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-days', '820',
                        '-subj', '/CN=Immersive Room', '-addext', f'subjectAltName={kind}:{name}', '-keyout', str(key), '-out', str(cert)],
                       check=True, capture_output=True)
        key.chmod(0o600)
        made_for.write_text(name)
    return cert, key


class SharePage:
    def __init__(self, relay, https=443, http=80, store=STORE, host=None, screen=None):
        self.relay, self.ports, self.store, self.host = relay, (https, http), store, host
        self.screen = screen
        self.name = os.environ.get('IMMERSIVE_SHARE_NAME') or own_address()
        self.servers, self.lines, self.wrong, self.used, self.telling = [], set(), [], False, None
        self.new_code()

    def new_code(self):
        self.code = f'{secrets.randbelow(10000):04d}'

    async def open(self):
        cert, key = os.environ.get('IMMERSIVE_SHARE_CERT'), os.environ.get('IMMERSIVE_SHARE_KEY')
        if not (cert and key):
            cert, key = await asyncio.to_thread(certificate, self.name, self.store)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.servers.append(await websockets.serve(self._line, self.host, self.ports[0], ssl=context, process_request=self._page,
                                                   max_size=8 << 20, max_queue=8, compression=None))
        self.servers.append(await asyncio.start_server(self._forward, self.host, self.ports[1]))
        self.telling = asyncio.create_task(self._tell_walls())

    async def close(self):
        if self.telling:
            self.telling.cancel()
        for line in list(self.lines):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(line.close(1001, 'room'), 1)
        for server in self.servers:
            server.close()
        self.servers.clear()

    async def _page(self, path, headers):
        path = path.split('?')[0]
        if path == '/line':
            # Only this page itself may open the line, not some other website in the guest's browser.
            return None if headers.get('Origin', '').split('://')[-1] == headers.get('Host') else (HTTPStatus.FORBIDDEN, [], b'')
        if path != '/':
            return HTTPStatus.NOT_FOUND, [], b''
        return HTTPStatus.OK, [('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store'), ('X-Frame-Options', 'DENY'),
                     ('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; worker-src blob:; style-src 'unsafe-inline'; connect-src 'self' wss:; media-src blob:")], PAGE.read_bytes()

    async def _forward(self, reader, writer):
        """People type the bare address; that arrives here."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 5)
            port = '' if self.ports[0] == 443 else f':{self.ports[0]}'
            writer.write(f'HTTP/1.1 302 Found\r\nLocation: https://{self.name}{port}/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'.encode())
            await writer.drain()
        writer.close()

    def _right(self, code):
        """Guessing stops for everybody after ten wrong codes in a minute."""
        now = time.monotonic()
        self.wrong = [t for t in self.wrong if now - t < 60]
        if len(self.wrong) >= 10:
            return False
        if isinstance(code, str) and code.isascii() and secrets.compare_digest(code, self.code):
            return True
        self.wrong.append(now)
        return False

    async def _line(self, ws, path=None):
        self.lines.add(ws)
        allowed, slot, channel, watch = False, None, None, None
        try:
            async for message in ws:
                if isinstance(message, bytes):
                    if channel:
                        channel.take(clean(message))
                        self.used = True
                    continue
                m = json.loads(message)
                if not isinstance(m, dict):
                    return
                if 'code' in m:
                    allowed = self._right(m['code'])
                    await ws.send(json.dumps({'code': allowed}))
                elif m.get('start') and allowed and channel is None:
                    slot = next((n for n, c in enumerate(self.relay.channels) if c.sender is None), None)
                    if slot is not None:
                        channel = self.relay.channels[slot]
                        channel.sender, channel.colour = ws, [0, 0]
                        if self.screen:
                            self.screen.hang(slot)
                        watch = asyncio.create_task(self._watch(ws, channel))
                    await ws.send(json.dumps({'start': channel is not None}))
                elif 'colour' in m and channel:
                    channel.colour = [int(bool(v)) for v in m['colour'][:2]]
                elif 'steer' in m and channel and self.screen:
                    self.screen.steer(slot, m['steer'])
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f'[share] line closed: {exc!r}', flush=True)
        except websockets.ConnectionClosed:
            pass
        finally:
            self.lines.discard(ws)
            if channel:
                watch.cancel()
                if channel.sender is ws:
                    channel.sender = None
                    if self.screen:
                        self.screen.take_down(slot)
                if self.used and not any(c.sender for c in self.relay.channels):
                    self.used = False
                    self.new_code()                                # the next group of guests gets another code

    async def _tell_walls(self):
        """Every page switches off the buttons of the walls on which somebody else's screen hangs."""
        told = {}
        while True:
            for slot, channel in enumerate(self.relay.channels):
                taken = self.screen.taken(slot) if self.screen and channel.sender else None
                if told.get(slot) != (channel.sender, taken):
                    told[slot] = channel.sender, taken
                    if taken is not None:
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(channel.sender.send(json.dumps({'walls': taken})), 1)
            await asyncio.sleep(.25)

    async def _watch(self, ws, channel):
        """A laptop that fell asleep must not block the wall."""
        seen = -1
        while channel.pictures != seen:
            seen = channel.pictures
            await asyncio.sleep(SILENT_S)
        await ws.close(1001, 'silent')
