"""The guests' page in real browsers: code, sharing, stopping."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'control-node')]
from screen_share import Relay, ScreenRoom
from share_page import SharePage

# A red window with something moving in it stands in for the laptop's screen.
FAKE = '''navigator.mediaDevices.getDisplayMedia=async()=>{const c=document.createElement('canvas');c.width=1280;c.height=720;const g=c.getContext('2d');let n=0;
 setInterval(()=>{g.fillStyle='#e02020';g.fillRect(0,0,1280,720);g.fillStyle='#fff';g.fillRect(n++*7%1200,600,60,60)},30);return window.shared=c.captureStream(30)}'''


@pytest.fixture
def room(tmp_path, monkeypatch):
    if not shutil.which('openssl'):
        pytest.skip('needs openssl')
    monkeypatch.setenv('IMMERSIVE_SHARE_NAME', 'localhost')
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    relay = Relay()
    page = SharePage(relay, 18443, 18080, tmp_path, '127.0.0.1', screen=ScreenRoom())
    units = []
    take = relay.channels[0].take
    relay.channels[0].take = lambda unit: (units.append(unit), take(unit))
    page.units = units
    asyncio.run_coroutine_threadsafe(page.open(), loop).result(20)
    yield page
    asyncio.run_coroutine_threadsafe(page.close(), loop).result(20)
    loop.call_soon_threadsafe(loop.stop)


def wait(what, seconds=15):
    limit = time.monotonic() + seconds
    while not what() and time.monotonic() < limit:
        time.sleep(.05)
    return what()


def visit(runner, name, **more):
    browser = getattr(runner, name).launch(headless=True)
    tab = browser.new_context(ignore_https_errors=True, locale=more.get('locale', 'de-DE')).new_page()
    tab.add_init_script(FAKE if not more.get('phone') else 'delete MediaDevices.prototype.getDisplayMedia')
    if more.get('extra'):
        tab.add_init_script(more['extra'])
    tab.goto('http://localhost:18080/')                       # the way people type it
    assert tab.url == 'https://localhost:18443/'
    return browser, tab


# Firefox on a Mac says yes to realtime encoding and then refuses it.
STUBBORN = '''(()=>{const make=URL.createObjectURL;URL.createObjectURL=b=>make(new Blob([`{const real=VideoEncoder.prototype.configure;VideoEncoder.prototype.configure=function(c){
 if(c.latencyMode==='realtime')throw new DOMException('The given encoding is not supported.','EncodingError');return real.call(this,c)}}`,b],{type:'text/javascript'}))})()'''


@pytest.mark.parametrize('stubborn', [False, True])
def test_a_guest_shares_and_stops(room, tmp_path, stubborn):
    playwright = pytest.importorskip('playwright.sync_api')
    with playwright.sync_playwright() as runner:
        browser, tab = visit(runner, 'firefox', extra=STUBBORN if stubborn else '')
        code = room.code
        tab.fill('#code', f'{(int(code) + 1) % 10000:04d}')
        assert wait(lambda: tab.evaluate("document.querySelector('#say').textContent.includes('stimmt nicht')")), tab.inner_text("#say")
        assert tab.locator('#go').is_disabled()
        tab.fill('#code', '')
        tab.type('#code', code)
        assert wait(lambda: tab.evaluate("!document.querySelector('#go').disabled")), tab.inner_text("#say")
        tab.click('#go')
        assert wait(lambda: tab.evaluate("!document.querySelector('#stop').hidden")), tab.inner_text("#say")
        assert wait(lambda: len(room.units) > 40), len(room.units)
        assert room.relay.channels[0].sender
        # The names people use for the walls, and the projectors that light them: 1-3, 4-6, 7-9, 10-12.
        assert [tab.inner_text(f'[data-wall="{w}"]') for w in (180, 270, 0, 90)] in (['Vorne', 'Rechts', 'Hinten', 'Links'], ['Front', 'Right', 'Back', 'Left'])
        tab.click('[data-wall="270"]')
        assert wait(lambda: round(room.screen.hung[0].goal[0]) == 270)
        assert tab.locator('#pad').is_visible()
        arrow = tab.locator('[data-move="0,0,1"]')
        arrow.hover(); tab.mouse.down()
        assert wait(lambda: room.screen.hung[0].stick == (0, 0, .8)), room.screen.hung
        tab.mouse.up()
        assert wait(lambda: room.screen.hung[0].stick == (0, 0, 0)), room.screen.hung
        tab.keyboard.down('d'); tab.keyboard.down('ArrowUp')
        assert wait(lambda: room.screen.hung[0].stick == (.8, .8, 0)), room.screen.hung
        tab.keyboard.up('d'); tab.keyboard.up('ArrowUp')
        assert wait(lambda: room.screen.hung[0].stick == (0, 0, 0)), room.screen.hung
        if not stubborn:
            tab.set_viewport_size({'width': 760, 'height': 820}); tab.screenshot(path='/shots/pad.png') if Path('/shots').exists() else None
        tab.click('#stop')
        assert wait(lambda: room.relay.channels[0].sender is None) and room.code != code or room.relay.channels[0].sender is None
        browser.close()
    if shutil.which('ffmpeg'):
        clip = tmp_path / 'clip.h264'
        clip.write_bytes(b''.join(room.units))
        out = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(clip), '-vf', 'scale=in_color_matrix=' + ('bt601' if room.relay.channels[0].colour[0] else 'bt709') + ',format=rgb24', '-f', 'rawvideo', '-'], check=True, capture_output=True).stdout
        size = 1280 * 720 * 3
        assert len(out) >= 30 * size
        at = 20 * size + (300 * 1280 + 600) * 3
        assert all(abs(a - b) < 25 for a, b in zip(out[at:at + 3], (224, 32, 32))), (list(out[at:at + 3]), room.relay.channels[0].colour)


def test_two_laptops_share_on_two_walls(room):
    playwright = pytest.importorskip('playwright.sync_api')
    sender = lambda n: room.relay.channels[n].sender
    with playwright.sync_playwright() as runner:
        code, tabs = room.code, []
        for number in range(2):
            browser, tab = visit(runner, 'firefox')
            tabs.append((browser, tab))
            tab.type('#code', room.code)                      # still the same code while others share
            assert wait(lambda: tab.evaluate("!document.querySelector('#go').disabled")), tab.inner_text('#say')
            tab.click('#go')
            assert wait(lambda: room.relay.channels[number].pictures > 15), tab.inner_text('#say')
        assert [room.screen.hung[n].goal[0] for n in (0, 1)] == [180, 270] and sender(0) is not sender(1)
        first, second = tabs[0][1], tabs[1][1]
        assert wait(lambda: first.locator('[data-wall="270"]').is_disabled() and second.locator('[data-wall="180"]').is_disabled())
        second.click('[data-wall="0"]')
        assert wait(lambda: round(room.screen.hung[1].goal[0]) == 360) and room.screen.hung[0].goal[0] == 180
        assert wait(lambda: first.locator('[data-wall="270"]').is_enabled() and first.locator('[data-wall="0"]').is_disabled())
        first.click('#stop')
        assert wait(lambda: sender(0) is None) and sender(1) and room.code == code and list(room.screen.hung) == [1]
        seen = room.relay.channels[1].pictures
        assert wait(lambda: room.relay.channels[1].pictures > seen + 15)      # the other one goes on
        second.click('#stop')
        assert wait(lambda: sender(1) is None and not room.screen.hung)
        for browser, _ in tabs:
            browser.close()
    assert not room.used


def test_a_phone_and_a_browser_without_encoder_get_a_clear_answer(room):
    playwright = pytest.importorskip('playwright.sync_api')
    with playwright.sync_playwright() as runner:
        browser, tab = visit(runner, 'chromium', phone=True)
        assert wait(lambda: tab.evaluate("document.querySelector('#say').textContent.includes('Handys')")), tab.inner_text("#say")
        assert not tab.locator('#code').is_visible()
        browser.close()
        browser, tab = visit(runner, 'chromium', locale='en-US')
        tab.type('#code', room.code)
        tab.click('#go')
        assert wait(lambda: tab.evaluate("document.querySelector('#say').textContent.includes('cannot encode')")), tab.inner_text("#say")
        assert tab.locator('#code').is_visible() and wait(lambda: room.relay.channels[0].sender is None)
        browser.close()


def test_guessing_the_code_stops_working():
    page = SharePage(Relay())
    wrong = f'{(int(page.code) + 1) % 10000:04d}'
    assert page._right(page.code) and not page._right(None) and not page._right('٣٣٣٣')
    for _ in range(8):
        assert not page._right(wrong)
    assert not page._right(page.code)


def test_nothing_else_is_served_and_no_other_site_gets_the_line(room):
    import ssl
    context = ssl._create_unverified_context()
    def ask(path, **headers):
        try:
            return urllib.request.urlopen(urllib.request.Request('https://localhost:18443' + path, headers=headers), context=context, timeout=5).status
        except urllib.error.HTTPError as exc:
            return exc.code
    assert ask('/') == 200
    assert [ask(p) for p in ('/admin', '/ws', '/app.js', '/../controller.py', '/api/status')] == [404] * 5
    assert ask('/line', Origin='https://evil.example', Upgrade='websocket') == 403
