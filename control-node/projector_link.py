"""Ask an Epson projector whether it receives a picture (ESC/VP.net, port 3629).

PJLink cannot answer this on every model in the room. ASPECT? can: with the
aspect set to automatic it returns "00 30" while a signal is present and
"30 30" without one. Measured on 28 December 2026 by cutting HDMI to all 12
projectors (Epson 700U and 535): every one changed and changed back.
"""
import re
import socket
import time

HELLO = b'ESC/VP.net\x10\x03\x00\x00\x00\x00'
AUTO = '30'


def aspect(host, timeout=4, port=3629):
    deadline = time.monotonic() + timeout
    with socket.create_connection((host, port), timeout) as link:
        link.settimeout(timeout)
        link.sendall(HELLO)
        greeting = b''
        while len(greeting) < 16:
            data = link.recv(16 - len(greeting))
            if not data:
                raise OSError('connection closed')
            greeting += data
        if greeting[14] != 0x20:
            raise OSError(f'connection refused with status {greeting[14]:#x}')
        link.sendall(b'ASPECT?\r')
        reply = ''
        # Unsolicited IMEVENT lines may arrive before the answer.
        while time.monotonic() < deadline:
            data = link.recv(256)
            if not data:
                raise OSError('connection closed')
            reply += data.decode('ascii', 'replace')
            found = re.search(r'ASPECT=([0-9A-F]{2})(?: ([0-9A-F]{2}))?\r', reply)
            if found:
                return found.groups()
            if re.search(r'(?:^|[\r:])ERR\r', reply):
                return None
        raise OSError('no answer')


def picture(host):
    """signal: ok | missing | unverifiable | unknown."""
    try:
        answer = aspect(host)
    except OSError as exc:
        return {'signal': 'unknown', 'detail': str(exc)}
    if answer is None or answer[1] != AUTO:
        return {'signal': 'unverifiable', 'detail': 'set the projector aspect to automatic'}
    if answer[0] == AUTO:
        return {'signal': 'missing', 'detail': 'projector receives no picture'}
    return {'signal': 'ok', 'detail': 'receives a picture'}
