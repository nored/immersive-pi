"""Select an advertised progressive display mode without a silent downgrade."""
import re


def refresh(mode):
    if mode.clock and mode.htotal and mode.vtotal:
        return mode.clock*1000/(mode.htotal*mode.vtotal)
    return float(mode.vrefresh)


# VESA CVT 1.1 reduced blanking: the same pixels at a lower HDMI clock.
# clock, hsync start/end, htotal, vsync start/end, vtotal, flags (+hsync -vsync)
REDUCED_BLANKING = {(1280, 800, 60): (71000, 1328, 1360, 1440, 803, 809, 823, (1 << 0) | (1 << 3))}


def reduce_blanking(mode):
    """Lower the HDMI clock of a mode where a standard short timing exists.

    Measured 29 December 2026: an Epson 535 reported no input signal at
    1280x800 with 83.5 MHz but locked on to every mode up to 74.25 MHz.
    """
    timing = REDUCED_BLANKING.get((mode.hdisplay, mode.vdisplay, round(refresh(mode))))
    if timing and mode.clock > timing[0]:
        (mode.clock, mode.hsync_start, mode.hsync_end, mode.htotal, mode.vsync_start,
         mode.vsync_end, mode.vtotal, mode.flags) = timing
        mode.type = 1 << 5    # DRM_MODE_TYPE_USERDEF
    return mode


def select_mode(modes, requested=None):
    if not modes:
        raise ValueError('display has no advertised modes')
    if not requested or requested == 'preferred':
        return modes[0]
    match = re.fullmatch(r'(\d+)x(\d+)@(\d+)', requested)
    if not match:
        raise ValueError('display mode must be WIDTHxHEIGHT@REFRESH or preferred')
    width,height,hz = map(int,match.groups())
    candidates = [m for m in modes if m.hdisplay==width and m.vdisplay==height
                  and not m.flags & ((1<<4)|(1<<5)) and abs(refresh(m)-hz)<=1]
    if not candidates:
        raise ValueError(f'requested {requested} progressive mode is not advertised; check projector power, HDMI and EDID')
    return min(candidates,key=lambda m:abs(refresh(m)-hz))
