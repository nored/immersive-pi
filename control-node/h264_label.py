"""Give every browser's H.264 the one label the Pi's decoder accepts.

The decoder refuses streams whose colours are only half described, and it holds pictures back unless the
stream says that they arrive in order. Both live in the last part of the sequence header, which is rewritten here."""
import re

HIGH = {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134}


class Bits:
    def __init__(self, data):
        self.bits, self.at = ''.join(f'{b:08b}' for b in data), 0

    def u(self, count):
        value = self.bits[self.at:self.at + count]
        if len(value) < count:
            raise ValueError('sequence header ends early')
        self.at += count
        return int(value, 2) if count else 0

    def ue(self):
        zeros = self.bits.find('1', self.at) - self.at
        if not 0 <= zeros < 32:
            raise ValueError('bad number in the sequence header')
        self.at += zeros
        return self.u(zeros + 1) - 1


def ue(value):
    code = f'{value + 1:b}'
    return '0' * (len(code) - 1) + code


def relabel(sps):
    """A sequence header (without start code) with complete bt709 colours and pictures in order."""
    plain = sps[1:].replace(b'\x00\x00\x03', b'\x00\x00')
    b = Bits(plain)
    profile = b.u(8)
    b.u(16)
    b.ue()
    if profile in HIGH:
        if b.ue() == 3:
            b.u(1)
        b.ue(), b.ue(), b.u(1)
        if b.u(1):
            raise ValueError('scaling lists are not supported')
    b.ue()
    order = b.ue()
    if order == 0:
        b.ue()
    elif order == 1:
        b.u(1), b.ue(), b.ue()
        for _ in range(b.ue()):
            b.ue()
    references = b.ue()
    b.u(1), b.ue(), b.ue()
    if not b.u(1):
        b.u(1)
    b.u(1)
    if b.u(1):
        for _ in range(4):
            b.ue()
    head = b.bits[:b.at]
    colours = '1' + '101' + '0' + '1' + f'{1:08b}' * 3                     # present, unspecified format, limited range, bt709
    label = '1' + '0' + '0' + colours + '0' + '0' + '0' + '0' + '0'        # shape, overscan, place of colour, timing, two buffers, structure
    order = '1' + '1' + ue(0) + ue(0) + ue(16) + ue(16) + ue(0) + ue(max(1, references))
    bits = head + label + order + '1'
    bits += '0' * (-len(bits) % 8)
    raw = int(bits, 2).to_bytes(len(bits) // 8, 'big')
    return sps[:1] + re.sub(rb'\x00\x00(?=[\x00-\x03])', b'\x00\x00\x03', raw)


def clean(unit):
    """One picture as the browser sends it, with a delimiter in front and its header relabelled."""
    parts = [p.rstrip(b'\x00') for p in re.split(rb'\x00\x00\x01', unit)[1:]]
    if not parts:
        raise ValueError('not H.264')
    out = [b'\x09\xf0']
    for part in parts:
        kind = part[0] & 31 if part else 9
        if kind != 9:
            out.append(relabel(part) if kind == 7 else part)
    return b''.join(b'\x00\x00\x00\x01' + p for p in out)
