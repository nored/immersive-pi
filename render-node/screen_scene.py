"""The heath all around as one finished picture, and up to four laptops' screens hanging in it."""
import os
from pathlib import Path
import socket
import threading
import time

import numpy as np

from space_scene import FONT, GameScene

PORT = 8767
WIDTH, HEIGHT = 1600, 1000                             # finer than the projector: the way onto the wall costs sharpness
ROUND, TOP, BOTTOM = 11520, 14.0, -26.0                # the picture: columns for 360 degrees, its upper and lower edge
# Directions are worked out at the corners of small cells; in between they are straight enough (less than 0.002 degrees off).
VERTEX = '''precision highp float; attribute vec2 a_pos; varying vec2 v_at; varying vec3 v_local;
uniform vec4 u_view; uniform vec3 u_right, u_up, u_ahead;
void main(){ v_at=a_pos; float az=radians(u_view.x+a_pos.x*u_view.y), el=radians(u_view.z-a_pos.y*u_view.w);
 vec3 d=vec3(sin(az)*cos(el),sin(el),cos(az)*cos(el)); v_local=vec3(dot(d,u_right),dot(d,u_up),dot(d,u_ahead));
 gl_Position=vec4(a_pos.x*2.0-1.0,a_pos.y*2.0-1.0,0.0,1.0); }'''
CELLS = 48, 32
NEAR, FAR = 20, 32                                     # degrees outside the view at which a screen is fetched and let go


def grid():
    x, y = (np.arange(n + 1, dtype=np.float32) / n for n in CELLS)
    corner = np.stack(np.meshgrid(x, y), -1)
    a, b, c, d = corner[:-1, :-1], corner[:-1, 1:], corner[1:, :-1], corner[1:, 1:]
    return np.stack([a, b, c, c, b, d], 2).reshape(-1, 2).copy()


FRAGMENT = '''precision highp float; varying vec2 v_at; varying vec3 v_local;
uniform vec2 u_half, u_colour; uniform float u_live, u_wide, u_dim;
uniform sampler2D u_land, u_luma, u_chroma;
#ifdef OVER
#define SHOW(colour,cover) gl_FragColor=vec4((colour)*(cover),cover)
void main(){ gl_FragColor=vec4(0.0);
#else
#define SHOW(colour,cover) c=mix(c,colour,cover)
void main(){ vec3 c=texture2D(u_land,v_at).rgb*u_dim;
#endif
 if(u_live>0.0 && v_local.z>0.05){ vec2 p=v_local.xy/v_local.z, far=abs(p)-u_half; float edge=max(far.x,far.y);
  if(edge<0.0){ vec2 q=vec2(p.x/u_half.x,-p.y/u_half.y)*0.5+0.5;
   float y=texture2D(u_luma,q).r; vec2 uv=texture2D(u_chroma,q).ra-0.502;
   if(u_colour.y<0.5){ y=(y-0.0627)*1.1644; uv*=1.1384; }
   vec3 s=u_colour.x>0.5 ? vec3(y+1.402*uv.y,y-0.3441*uv.x-0.7141*uv.y,y+1.772*uv.x) : vec3(y+1.5748*uv.y,y-0.1873*uv.x-0.4681*uv.y,y+1.8556*uv.x);
   s=clamp(s,0.0,1.0);
   SHOW(s,u_live*clamp(-edge/u_wide,0.0,1.0)); }
  else if(edge<0.006) SHOW(vec3(0.05,0.05,0.06),u_live);
  else if(edge<0.16){ float soft=length(max(far,0.0)); SHOW(vec3(0.0),0.45*u_live*exp(-soft*26.0)); } }
#ifndef OVER
 gl_FragColor=vec4(c,1.0);
#endif
}'''


def landscape(region, home=None):
    """The part of the round picture this projector shows; a plain evening when the file is missing."""
    w, h = 1280, 800
    column = ((region['x'] + region['w'] * (np.arange(w) + .5) / w) % 1) * ROUND
    row = (TOP - ((.5 - region['y']) * 180 - region['h'] * 180 * (np.arange(h) + .5) / h)) / (TOP - BOTTOM)
    path = Path(home or os.environ.get('IMMERSIVE_HELI_DIR', '/var/lib/immersive/heli')) / 'heath-360.rgb'
    try:
        rows = path.stat().st_size // (ROUND * 3)
        picture = np.memmap(path, np.uint8, 'r', shape=(rows, ROUND, 3))
    except (OSError, ValueError) as exc:
        print(f'[screen] no landscape: {exc}')
        shade = np.clip(row, 0, 1)[:, None, None]
        flat = np.where(shade < .35, (.62, .74, .88), (.42, .36, .40)) * 255
        return np.broadcast_to(np.concatenate([flat, 0 * shade + 255], 2), (h, w, 4)).astype(np.uint8)
    y = np.clip(row * rows - .5, 0, rows - 1.001)
    x = (column - .5) % ROUND
    i, j = y.astype(int), x.astype(int)
    v, u = (y - i).astype(np.float32)[:, None, None], (x - j).astype(np.float32)[None, :, None]
    out = np.empty((h, w, 4), np.uint8)
    for a in range(0, h, 100):
        k = slice(a, a + 100)
        near, below = picture[i[k]], picture[i[k] + 1]
        after = (j + 1) % ROUND
        mixed = (near[:, j] * (1 - u) + near[:, after] * u) * (1 - v[k]) + (below[:, j] * (1 - u) + below[:, after] * u) * v[k]
        out[k, :, :3] = mixed + .5
    out[..., 3] = 255
    return out


def sign(name, code, german):
    """How to share, as a picture in the same form as the laptop's screen."""
    lines = (('BILDSCHIRM TEILEN' if german else 'SHARE YOUR SCREEN', 5, 40), ('IM BROWSER ÖFFNEN' if german else 'OPEN IN YOUR BROWSER', 3, 138),
             (name.upper(), 7 if len(name) < 21 else 5, 192), ('CODE', 3, 312), (code, 14, 362))
    luma = np.full((540, 960), 34, np.uint8)
    luma[:8] = luma[-8:] = luma[:, :8] = luma[:, -8:] = 90
    for text, dot, top in lines:
        bits = np.array([[bits >> row & 1 for char in text for bits in (*FONT.get(char, FONT[' ']), 0)][:-1] for row in range(7)], np.uint8)
        block = np.kron(bits, np.ones((dot, dot), np.uint8))
        left = (960 - block.shape[1]) // 2
        area = luma[top:top + block.shape[0], left:left + block.shape[1]]
        area[block > 0] = 225
    return luma, np.full((270, 960), 128, np.uint8)


def header(unit):
    """The sequence header inside a picture, if it carries one."""
    at = unit.find(b'\x00\x00\x01')
    while at >= 0 and at + 3 < len(unit):
        after = unit.find(b'\x00\x00\x01', at + 3)
        if unit[at + 3] & 31 == 7:                     # its priority bits differ from browser to browser
            return unit[at:after]
        at = after
    return None


STARTING = threading.Lock()                             # GStreamer loads its parts only once; two screens may begin together


class Feed:
    """Keeps the newest decoded picture of the laptop; connects again whenever the line breaks."""
    def __init__(self, host, port=PORT, decoder=None, slot=0):
        self.host, self.port, self.decoder, self.slot = host, port, decoder, slot
        self.latest, self.count, self.error, self.running = None, 0, None, True
        self.pipeline = self.line = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _open(self):
        with STARTING:
            import gi
            gi.require_version('Gst', '1.0')
            gi.require_version('GstVideo', '1.0')
            from gi.repository import Gst, GstVideo
            Gst.init(None)
            return self._build(Gst, GstVideo)

    def _build(self, Gst, GstVideo):
        self.Gst, self.GstVideo = Gst, GstVideo
        decoder = self.decoder or ('v4l2h264dec' if Gst.ElementFactory.find('v4l2h264dec') else 'avdec_h264')
        convert = '' if decoder == 'v4l2h264dec' else ' ! videoconvert'
        self.pipeline = Gst.parse_launch(
            'appsrc name=in is-live=true do-timestamp=true format=time caps=video/x-h264,stream-format=byte-stream,alignment=au '
            f'! h264parse ! {decoder}{convert} ! video/x-raw,format=NV12 ! appsink name=out sync=false max-buffers=1 drop=true emit-signals=true')
        self.pipeline.get_by_name('out').connect('new-sample', self._decoded)
        self.pipeline.set_state(Gst.State.PLAYING)
        return self.pipeline.get_by_name('in')

    def _decoded(self, sink):
        sample = sink.emit('pull-sample')
        buffer, info = sample.get_buffer(), self.GstVideo.VideoInfo.new_from_caps(sample.get_caps())
        meta = self.GstVideo.buffer_get_video_meta(buffer)
        strides, offsets = (meta.stride, meta.offset) if meta else (info.stride, info.offset)
        ok, mapped = buffer.map(self.Gst.MapFlags.READ)
        if ok:
            try:
                planes = [np.ndarray((rows, info.width), np.uint8, mapped.data, offsets[i], (strides[i], 1)).copy()
                          for i, rows in ((0, info.height), (1, info.height // 2))]
                self.count += 1
                self.latest = self.count, info.width, info.height, planes
            finally:
                buffer.unmap(mapped)
        return self.Gst.FlowReturn.OK

    def _exactly(self, size):
        parts = bytearray()
        while len(parts) < size:
            data = self.line.recv(min(size - len(parts), 1 << 18))
            if not data:
                raise OSError('line closed')
            parts += data
        return bytes(parts)

    def _run(self):
        while self.running:
            try:
                self.line = socket.create_connection((self.host, self.port), 3)
                self.line.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.line.settimeout(None)
                self.line.sendall(b'SHOW %d\n' % self.slot)
                source = known = None
                while self.running:
                    unit = self._exactly(int.from_bytes(self._exactly(4), 'big'))
                    fresh = header(unit)
                    if source is None and fresh is None:
                        continue
                    if fresh and fresh != known:       # first picture, or the shared window changed its shape
                        self._stop_decoder()
                        source, known = self._open(), fresh
                    source.emit('push-buffer', self.Gst.Buffer.new_wrapped(unit))
                    fault = self.pipeline.get_bus().pop_filtered(self.Gst.MessageType.ERROR)
                    if fault:
                        raise RuntimeError(fault.parse_error()[0].message)
            except Exception as exc:
                if self.running:
                    self.error = str(exc)
            finally:
                self._shut()
            if self.running:
                time.sleep(.5)

    def _shut(self):
        line, self.line = self.line, None
        if line:
            line.close()
        self._stop_decoder()

    def _stop_decoder(self):
        pipeline, self.pipeline = self.pipeline, None
        if pipeline:
            pipeline.set_state(self.Gst.State.NULL)

    def close(self):
        self.running = False
        line = self.line
        if line:
            try:
                line.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.thread.join(3)


class Picture:
    """What hangs at one place: a laptop's screen, or the sign that tells how to share."""
    def __init__(self, scene):
        self.scene, self.feed, self.shown, self.shape, self.light = scene, None, None, None, 0.0
        self.place, self.colour, self.wanted = (180, 0, 40), (0, 0), False
        self.luma, self.chroma = scene._texture(None, 4, 4), scene._texture(None, 4, 4)

    def upload(self, key, w, h, planes):
        if key == self.shown:
            return
        gl, self.shown = self.scene.gl, key
        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
        for unit, texture, form, wide, high, data in ((1, self.luma, gl.GL_LUMINANCE, w, h, planes[0]), (2, self.chroma, gl.GL_LUMINANCE_ALPHA, w // 2, h // 2, planes[1])):
            data = np.ascontiguousarray(data)
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
            if self.shape != (w, h):
                gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, form, wide, high, 0, form, gl.GL_UNSIGNED_BYTE, data)
            else:
                gl.glTexSubImage2D(gl.GL_TEXTURE_2D, 0, 0, 0, wide, high, form, gl.GL_UNSIGNED_BYTE, data)
        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 4)
        self.shape = w, h

    def let_go(self):
        """Stops decoding. Waiting for the decoder happens elsewhere, the wall must not stand still for it."""
        feed, self.feed = self.feed, None
        self.shown = self.shape = None
        if feed:
            threading.Thread(target=feed.close, daemon=True).start()


class ScreenScene(GameScene):
    host = None

    def __init__(self, stage, region, width=WIDTH, height=HEIGHT, feeds=None):
        self.stage, self.gl, self.size = stage, stage.gl, (width, height)
        self.left, self.span = region['x'] * 360, region['w'] * 360
        self.top, self.height = (.5 - region['y']) * 180, region['h'] * 180
        self.state = self.received = self.drawn = self.last = None
        self.pictures, self.signs, self.dim = {}, {}, 1.0
        self.feeds = feeds or (lambda slot: Feed(self.host, slot=slot))
        gl = self.gl
        names = 'u_view', 'u_right', 'u_up', 'u_ahead', 'u_half', 'u_live', 'u_wide', 'u_dim', 'u_colour', 'u_land', 'u_luma', 'u_chroma'
        self.programs = [stage._link(VERTEX, start + FRAGMENT) for start in ('', '#define OVER\n')]     # with the landscape; on top of it
        self.at = {p: {n: gl.glGetUniformLocation(p, n) for n in names} for p in self.programs}
        self.square = gl.glGenBuffers(1)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.square)
        cells = grid()
        self.corners = len(cells)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, cells.nbytes, cells, gl.GL_STATIC_DRAW)
        picture = landscape(region)
        self.land = self._texture(np.ascontiguousarray(picture), picture.shape[1], picture.shape[0])
        self._init_target(width, height)

    def _outside(self, place):
        """Degrees between the edge of this projector's view and the nearest edge of the screen; below 0 it is visible."""
        away = abs((place[0] - self.left - self.span / 2 + 180) % 360 - 180)
        return away - self.span / 2 - place[2] / 2

    def _arrange(self, s, passed):
        """Fetches the screens near this projector and lets go of the others. Returns what is visible."""
        for p in self.pictures.values():
            p.wanted = False
        for slot, az, el, wide, live, *colour in s['screens'] if s else ():
            p = self.pictures.get(slot)
            outside = self._outside((az, el, wide))
            if p is None and outside < NEAR:
                p = self.pictures[slot] = Picture(self)
            if p is None:
                continue
            p.place, p.colour = (az, el, wide), colour
            if p.feed is None and outside < NEAR:
                p.feed = self.feeds(slot)
            elif p.feed and outside > FAR:
                p.let_go()
            if p.feed and p.feed.latest:
                count, *latest = p.feed.latest
                p.upload((id(p.feed), count), *latest)
            p.wanted = bool(live and p.shape)
        if s and s.get('sign'):
            name, code, *place = s['sign']
            if self._outside(place) < 5:
                p = self.pictures.get('sign') or self.pictures.setdefault('sign', Picture(self))
                key = name, code, bool(s.get('german'))
                if key not in self.signs:
                    self.signs = {key: sign(*key)}
                p.upload(key, 960, 540, self.signs[key])
                p.place, p.wanted = tuple(place), True
        for slot, p in list(self.pictures.items()):
            p.light += max(-passed * 2, min(passed * 2, p.wanted - p.light))     # half a second to appear and to go
            if not p.light and not p.wanted and not any(slot == other[0] for other in (s['screens'] if s else ())):
                self._drop(slot)
        return [p for slot, p in sorted(self.pictures.items(), key=lambda item: (item[0] != 'sign', str(item[0])))
                if p.light and p.shape and self._outside(p.place) < 10]

    def _drop(self, slot):
        p = self.pictures.pop(slot)
        p.let_go()
        self.gl.glDeleteTextures(2, [p.luma, p.chroma])

    def draw(self, clock_ns):
        gl, s, now = self.gl, self.state, time.monotonic()
        passed, self.drawn = now - (self.drawn or now), now
        visible = self._arrange(s, passed)
        # A bright landscape lights up the whole room and takes the contrast from the shared screens.
        target = .4 if s and any(screen[4] for screen in s['screens']) else 1.0
        self.dim += max(-passed, min(passed, target - self.dim))
        now_shown = self.dim, [(p.shown, p.light, p.place, tuple(p.colour)) for p in visible]
        if now_shown == self.last:
            self._present()                            # nothing moved: the finished picture is still there
            return
        self.last = now_shown
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.fbo)
        gl.glViewport(0, 0, *self.size)
        gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glDisable(gl.GL_BLEND)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.square)
        gl.glEnableVertexAttribArray(0)
        gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 0, None)
        self._pass(self.programs[0], visible[0] if visible else None)
        for p in visible[1:]:                          # only the strip of the wall it covers
            start = (p.place[0] - p.place[2] / 2 - 10 - self.left + 180) % 360 - 180
            a, b = (max(0, min(self.size[0], round(v / self.span * self.size[0]))) for v in (start, start + p.place[2] + 20))
            if b <= a:
                a, b = 0, self.size[0]
            gl.glEnable(gl.GL_SCISSOR_TEST)
            gl.glScissor(a, 0, b - a, self.size[1])
            gl.glEnable(gl.GL_BLEND)
            gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
            self._pass(self.programs[1], p)
            gl.glDisable(gl.GL_BLEND)
            gl.glDisable(gl.GL_SCISSOR_TEST)
        self._present()

    def _pass(self, program, p):
        gl, at = self.gl, self.at[program]
        gl.glUseProgram(program)
        for unit, (name, texture) in enumerate((('u_land', self.land), ('u_luma', p.luma if p else self.land), ('u_chroma', p.chroma if p else self.land))):
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
            gl.glUniform1i(at[name], unit)
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glUniform4f(at['u_view'], self.left, self.span, self.top, self.height)
        az, el, wide = p.place if p else (180, 0, 50)
        a, e, half = np.radians(az), np.radians(el), np.tan(np.radians(wide / 2))
        w, h = p.shape if p else (16, 9)
        gl.glUniform3f(at['u_ahead'], np.sin(a) * np.cos(e), np.sin(e), np.cos(a) * np.cos(e))
        gl.glUniform3f(at['u_right'], np.cos(a), 0, -np.sin(a))
        gl.glUniform3f(at['u_up'], -np.sin(a) * np.sin(e), np.cos(e), -np.cos(a) * np.sin(e))
        gl.glUniform2f(at['u_half'], half, half * h / w)
        gl.glUniform1f(at['u_live'], p.light if p else 0)
        gl.glUniform1f(at['u_dim'], self.dim)
        gl.glUniform2f(at['u_colour'], *(p.colour if p else (0, 0)))
        gl.glUniform1f(at['u_wide'], np.radians(self.span) / self.size[0] * 1.5)
        gl.glDrawArrays(gl.GL_TRIANGLES, 0, self.corners)

    def close(self):
        gl = self.gl
        for slot in list(self.pictures):
            self._drop(slot)
        gl.glDeleteTextures(2, [self.land, self.target])
        gl.glDeleteBuffers(1, [self.square])
        gl.glDeleteFramebuffers(1, [self.fbo])
        gl.glDeleteRenderbuffers(1, [self.depth])
        for program in self.programs:
            gl.glDeleteProgram(program)
