from types import SimpleNamespace
import pytest
from shared.display_modes import select_mode
from gl_pipeline import KmsDisplay


def test_display_period_uses_pixel_clock_instead_of_rounded_refresh_label():
    display = KmsDisplay()
    timing = SimpleNamespace(clock=83500, htotal=1680, vtotal=831, flags=0, vscan=0)
    display._backend = SimpleNamespace(mode=timing)
    assert display.refresh_period_ns == 16_719_521
    timing.flags = 16
    assert display.refresh_period_ns is None


def mode(w,h,hz=60,flags=0):
    return SimpleNamespace(hdisplay=w,vdisplay=h,vrefresh=hz,flags=flags,
                           clock=0,htotal=0,vtotal=0)


def test_full_hd_request_does_not_use_low_preferred_mode_or_interlacing():
    low,interlaced,full = mode(1280,800),mode(1920,1080,flags=1<<4),mode(1920,1080)
    assert select_mode([low,interlaced,full],'1920x1080@60') is full
    assert select_mode([low,full]) is low
    with pytest.raises(ValueError,match='not advertised'):
        select_mode([low,interlaced],'1920x1080@60')


def test_refresh_selection_avoids_30_hz_and_accepts_5994():
    slow,correct=mode(1920,1080,30),mode(1920,1080,59.94)
    assert select_mode([slow,correct],'1920x1080@60') is correct


def test_1280x800_uses_the_lower_hdmi_clock_and_other_modes_stay():
    from drm_kms import drmModeModeInfo
    from shared.display_modes import reduce_blanking, refresh
    advertised = drmModeModeInfo(clock=83500, hdisplay=1280, hsync_start=1352, hsync_end=1480, htotal=1680,
                                 vdisplay=800, vsync_start=803, vsync_end=809, vtotal=831, vrefresh=60, flags=6)
    mode = reduce_blanking(select_mode([advertised], '1280x800@60'))
    assert (mode.clock, mode.hdisplay, mode.vdisplay, mode.flags) == (71000, 1280, 800, 9)
    assert mode.hdisplay < mode.hsync_start < mode.hsync_end < mode.htotal
    assert mode.vdisplay < mode.vsync_start < mode.vsync_end < mode.vtotal
    assert abs(refresh(mode) - 59.91) < .01
    hd = drmModeModeInfo(clock=74250, hdisplay=1280, htotal=1650, vdisplay=720, vtotal=750, flags=5)
    assert reduce_blanking(hd).clock == 74250
    low = drmModeModeInfo(clock=71000, hdisplay=1280, htotal=1440, vdisplay=800, vtotal=823, flags=9)
    assert reduce_blanking(low).htotal == 1440
