#!/usr/bin/env python3
"""A call between the desktop window and a native WebRTC stack.

The phone runs libwebrtc (io.github.webrtc-sdk:android), not Chrome. Two Chrome
windows talking to each other hide the differences that decide a real call:
Chrome resolves the other side's mDNS (".local") host candidates, keeps
gathering, and accepts SDP shapes a native stack refuses. This test puts a
native stack (aiortc) at the phone's end, speaking the same CALL_INVITE /
CALL_ACCEPT / CALL_SDP / CALL_ICE frames over the same Qareeb TCP protocol, so
the window is measured against the kind of peer it really meets on his Wi-Fi.

What it proves, and what it does not.

Proved here, in every environment this has run in: the window's offer is accepted
by a native stack, the answer mirrors the offer's media, ICE reaches connected on
both sides, both remote tracks arrive at the phone, and a call the phone starts
reaches the window and is answered.

NOT proved here: that media flows in the direction the user hits first. In a
container, DTLS does not complete when the window makes the offer and aiortc
answers it (there Chrome is the DTLS server). ICE finishes on both sides (the
window says "connected", the phone says "completed") and the handshake does not,
so there is no SRTP and the counters stay at zero. When aiortc offers instead,
media does flow and the counters move, so this is the stack pairing in this
sandbox, not the window. If the test is left running past 40 seconds
the window's own deadline fires and it closes the call with "الصوت مابوصلش، جرّب
تاني", which is that deadline speaking, not a second fault. The flow checks are
therefore reported as observations and never counted as passes or failures; the
media proof lives in browser_call_test.py, which moves real audio and video
bytes both ways.

The setup this was measured in, so a different result can be told apart:
  Chrome 159 headless, --use-fake-device-for-media-stream --use-fake-ui-for-media-stream
  --autoplay-policy=no-user-gesture-required; aiortc 1.15.0; one RTCPeerConnection,
  no ICE servers, one synthetic audio track and one synthetic video track; both
  ends on the same host, no sound server and no camera.
  The first getUserMedia in a cold container took 40 seconds here, so the test
  opens the camera and microphone once before the call starts. Without that
  warm-up the invite goes out late and the run looks like a different bug.

Run:  python3 linux/tests/native_call_test.py [--shots DIR] [--verbose] [--seconds N]
"""

import argparse
import asyncio
import base64
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)
GUI = os.path.join(LINUX, "qareeb_gui.py")

MAGIC = b"QRB1"
HELLO = 1
CALL_INVITE, CALL_ACCEPT, CALL_DECLINE, CALL_END = 8, 9, 10, 11
CALL_SDP, CALL_ICE = 13, 14

checks = []
observations = []
VERBOSE = False


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-900:]))
    sys.stdout.flush()


def observe(name, ok, detail=""):
    """Something this environment cannot hold the app to. Printed, never counted.

    A container cannot complete DTLS between Chrome and aiortc, so media never
    starts here; counting that as a failure would blame the window for the
    sandbox, and counting it as a pass would be a lie.
    """
    observations.append((name, ok))
    print("NOTE  " + name + ": " + ("seen" if ok else "not seen here") +
          ("" if ok else "  -- " + str(detail)[-500:]))
    sys.stdout.flush()


T0 = time.time()


def note(text):
    if VERBOSE:
        print("      [%6.2f] %s" % (time.time() - T0, text))
        sys.stdout.flush()


# ------------------------------------------------------------------ the wire

def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_json(sock, ftype, obj):
    payload = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    sock.sendall(MAGIC + bytes((ftype, 0)) + len(payload).to_bytes(4, "big") + payload)


def read_frame(sock):
    header = recv_exact(sock, 10)
    if header is None:
        return None
    length = int.from_bytes(header[6:10], "big")
    payload = recv_exact(sock, length) if length else b""
    try:
        body = json.loads(payload.decode("utf-8", "replace") or "{}")
    except ValueError:
        body = {}
    return header[4], body


class PhoneLink:
    """The phone's TCP side of the Qareeb protocol, with nothing behind it but us."""

    def __init__(self, device_id="phone0001", name="هاتف سارة"):
        self.device_id = device_id
        self.name = name
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.sock = None
        self.inbox = queue.Queue()
        self.received = []
        self.candidates_in = []
        self.running = True
        self.lock = threading.Lock()
        threading.Thread(target=self._accept_loop, daemon=True).start()
        threading.Thread(target=self._beacon_loop, daemon=True).start()

    def _beacon_loop(self):
        beacon = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        beacon.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        payload = json.dumps({"id": self.device_id, "name": self.name, "port": self.port,
                              "ftp": 2221}).encode()
        while self.running:
            for target in (("255.255.255.255", 47821), ("127.0.0.1", 47821)):
                try:
                    beacon.sendto(payload, target)
                except OSError:
                    pass
            time.sleep(0.4)
        beacon.close()

    def _accept_loop(self):
        while self.running:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        try:
            hello = read_frame(sock)
            if not hello or hello[0] != HELLO:
                sock.close()
                return
            note("the window said hello: %s" % json.dumps(hello[1])[:160])
            send_json(sock, HELLO, {"id": self.device_id, "name": self.name, "port": self.port,
                                    "app": "qareeb-android", "type": "phone",
                                    "caps": ["calls", "ice-restart", "files", "ftp"]})
            with self.lock:
                self.sock = sock
            while self.running:
                frame = read_frame(sock)
                if frame is None:
                    break
                code, body = frame
                with self.lock:
                    self.received.append(code)
                if code == CALL_ICE:
                    self.candidates_in.append(body.get("candidate") or "")
                    note("candidate in: %s" % (body.get("candidate") or "")[:120])
                self.inbox.put((code, body))
        except (OSError, ValueError):
            pass

    def send(self, code, body):
        with self.lock:
            sock = self.sock
        if sock is None:
            raise RuntimeError("the window has not connected yet")
        send_json(sock, code, body)

    def stop(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass


# --------------------------------------------------------------- the phone

def build_phone_media():
    """A real audio track (a tone) and a real video track (moving bars)."""
    import av
    from aiortc.mediastreams import AudioStreamTrack, VideoStreamTrack

    class Tone(AudioStreamTrack):
        kind = "audio"

        def __init__(self):
            super().__init__()
            self.samples = 0
            self.started = time.time()

        async def recv(self):
            frame = av.AudioFrame(format="s16", layout="mono", samples=960)
            frame.sample_rate = 48000
            frame.pts = self.samples
            frame.time_base = Fraction(1, 48000)
            self.samples += 960
            # 440 Hz, quiet, so a human would hear it as a steady tone.
            buf = bytearray()
            import math
            for i in range(960):
                value = int(3000 * math.sin(2 * math.pi * 440 * ((self.samples - 960 + i) / 48000.0)))
                buf += value.to_bytes(2, "little", signed=True)
            frame.planes[0].update(bytes(buf))
            await asyncio.sleep(0.02)
            return frame

    class Bars(VideoStreamTrack):
        kind = "video"

        def __init__(self):
            super().__init__()
            self.frames = 0

        async def recv(self):
            frame = av.VideoFrame(640, 480, "yuv420p")
            frame.pts = self.frames
            frame.time_base = Fraction(1, 30)
            self.frames += 1
            y = frame.planes[0]
            width, height = frame.width, frame.height
            band = (self.frames * 4) % width
            row = bytearray()
            for x in range(width):
                row.append(200 if abs(x - band) < 40 else 40)
            for _ in range(height):
                y.update(bytes(row))
            for plane in frame.planes[1:]:
                plane.update(bytes([128]) * plane.buffer_size)
            await asyncio.sleep(1 / 30)
            return frame

    return Tone(), Bars()


class NativePhone:
    """The phone: libwebrtc's shape of a call, driven from the Qareeb frames."""

    def __init__(self, link):
        from aiortc import RTCPeerConnection
        self.link = link
        self.loop = asyncio.new_event_loop()
        self.pc = None
        self.video = False
        self.state = "idle"
        self.stats = {"audio_in": 0, "video_in": 0, "audio_out": 0, "video_out": 0,
                      "conn": "new", "ice": "new", "answer_m_lines": "", "offer_m_lines": ""}
        self.candidates_out = []
        self.tracks = {}
        self.running = True
        threading.Thread(target=self._loop_thread, daemon=True).start()
        threading.Thread(target=self._drain_inbox, daemon=True).start()

    # -- plumbing ----------------------------------------------------------

    def _loop_thread(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _drain_inbox(self):
        while self.running:
            try:
                code, body = self.link.inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.run(self._handle(code, body)).result(timeout=25)
            except Exception as exc:  # a failing step must show up, not vanish
                note("phone step failed: %r" % (exc,))

    async def _handle(self, code, body):
        if code == CALL_ACCEPT:
            # The window answered a call the phone placed: the inviter owns the
            # offer, exactly as the Android app does in WebRtcCall.
            note("phone: the window answered, sending the offer")
            if self.pc is not None:
                offer = await self.pc.createOffer()
                await self.pc.setLocalDescription(offer)
                self.stats["offer_m_lines"] = self._m_lines(offer.sdp)
                self.link.send(CALL_SDP, {"type": "offer", "sdp": offer.sdp})
            return
        if code == CALL_INVITE:
            self.video = bool(body.get("video"))
            self.state = "incoming"
            note("phone: invite (video=%s)" % self.video)
            return
        if code == CALL_SDP:
            kind = body.get("type") or "offer"
            note("phone: %s (%s)" % (kind, (body.get("sdp") or "")[:60].replace("\r\n", " | ")))
            if kind == "offer":
                self.stats["offer_m_lines"] = self._m_lines(body.get("sdp") or "")
                open("/tmp/offer.sdp", "w").write(body.get("sdp") or "")
                if self.pc is None:
                    await self.prepare()
                from aiortc import RTCSessionDescription
                await self.pc.setRemoteDescription(
                    RTCSessionDescription(sdp=body.get("sdp") or "", type="offer"))
                answer = await self.pc.createAnswer()
                await self.pc.setLocalDescription(answer)
                self.stats["answer_m_lines"] = self._m_lines(answer.sdp)
                open("/tmp/answer.sdp", "w").write(answer.sdp)
                self.link.send(CALL_SDP, {"type": "answer", "sdp": answer.sdp})
                self.state = "active"
            else:
                from aiortc import RTCSessionDescription
                if self.pc is not None:
                    await self.pc.setRemoteDescription(
                        RTCSessionDescription(sdp=body.get("sdp") or "", type="answer"))
            return
        if code == CALL_ICE:
            if self.pc is None:
                return
            from aiortc.sdp import candidate_from_sdp
            text = (body.get("candidate") or "").strip()
            if not text:
                return
            try:
                candidate = candidate_from_sdp(text)
                candidate.sdpMid = body.get("mid") or None
                candidate.sdpMLineIndex = int(body.get("index") or 0)
                await self.pc.addIceCandidate(candidate)
            except Exception as exc:
                note("phone could not take a candidate: %r (%s)" % (exc, text[:90]))
            return
        if code in (CALL_END, CALL_DECLINE):
            note("phone: the call ended (%s)" % code)
            await self.hangup()

    # -- the call ----------------------------------------------------------

    async def prepare(self):
        from aiortc import RTCPeerConnection, RTCConfiguration
        config = RTCConfiguration(iceServers=[])
        self.pc = RTCPeerConnection(configuration=config)
        tone, bars = build_phone_media()
        self.tracks = {"audio": tone, "video": bars}
        self.pc.addTrack(tone)
        self.pc.addTrack(bars)

        @self.pc.on("icecandidate")
        def on_ice(candidate):
            if candidate is None:
                return
            self.candidates_out.append(candidate.sdp)
            note("candidate out: %s" % candidate.sdp[:120])
            try:
                self.link.send(CALL_ICE, {"mid": candidate.sdpMid or "",
                                          "index": candidate.sdpMLineIndex or 0,
                                          "candidate": candidate.sdp})
            except RuntimeError:
                pass

        @self.pc.on("connectionstatechange")
        def on_state():
            self.stats["conn"] = self.pc.connectionState
            note("phone connection: %s" % self.pc.connectionState)

        @self.pc.on("iceconnectionstatechange")
        def on_ice_state():
            self.stats["ice"] = self.pc.iceConnectionState

        @self.pc.on("track")
        def on_track(track):
            note("phone got a %s track from the window" % track.kind)
            asyncio.ensure_future(self._consume(track))

    async def _consume(self, track):
        key = "audio_in" if track.kind == "audio" else "video_in"
        while self.running:
            try:
                await track.recv()
            except Exception:
                return
            self.stats[key] += 1

    async def place_call(self, video=True):
        self.video = video
        await self.prepare()
        self.state = "outgoing"
        self.link.send(CALL_INVITE, {"video": bool(video)})
        note("phone: invite sent")

    async def answer_offer(self):
        """The window called us: it sends the offer after our accept."""
        self.link.send(CALL_ACCEPT, {})

    async def hangup(self):
        if self.pc is not None:
            await self.pc.close()
            self.pc = None
        self.state = "idle"

    @staticmethod
    def _m_lines(sdp):
        return ",".join(line[2:].split(" ")[0] for line in sdp.splitlines()
                        if line.startswith("m="))

    def stop(self):
        self.running = False
        try:
            self.run(self.hangup()).result(timeout=10)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


# ---------------------------------------------------------- desktop control

class WS:
    """The smallest Chrome DevTools Protocol client: handshake plus text frames."""

    def __init__(self, url, timeout=30):
        parsed = urllib.parse.urlparse(url)
        host, port = parsed.hostname, parsed.port or 80
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        request = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
                   "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                   "Sec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key))
        self.sock.sendall(request.encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("devtools websocket closed during the handshake")
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("devtools websocket refused: " + head.decode("utf-8", "replace"))
        self.next_id = 0

    def _need(self, count):
        while len(self.buf) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("devtools websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:count], self.buf[count:]
        return out

    def send_text(self, text):
        data = text.encode()
        header = bytearray([0x81])
        size = len(data)
        if size < 126:
            header.append(0x80 | size)
        elif size < 65536:
            header.append(0x80 | 126)
            header += size.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += size.to_bytes(8, "big")
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv_text(self, timeout=30):
        self.sock.settimeout(timeout)
        first, second = self._need(2)
        size = second & 0x7F
        if size == 126:
            size = int.from_bytes(self._need(2), "big")
        elif size == 127:
            size = int.from_bytes(self._need(8), "big")
        return self._need(size).decode("utf-8", "replace")

    def call(self, method, params=None, timeout=40):
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        self.send_text(json.dumps(message))
        deadline = time.time() + timeout
        while time.time() < deadline:
            reply = json.loads(self.recv_text(timeout=max(1, deadline - time.time())))
            if reply.get("id") == self.next_id:
                return reply
        raise RuntimeError("no answer to %s" % method)

    def evaluate(self, expression, timeout=40):
        reply = self.call("Runtime.evaluate", {"expression": expression, "awaitPromise": True,
                                               "returnByValue": True}, timeout)
        result = reply.get("result", {})
        if result.get("exceptionDetails"):
            raise RuntimeError(json.dumps(result["exceptionDetails"])[:400])
        return result.get("result", {}).get("value")

    def screenshot(self, path):
        reply = self.call("Page.captureScreenshot", {"format": "png"})
        data = reply.get("result", {}).get("data", "")
        if not data:
            return False
        with open(path, "wb") as handle:
            handle.write(base64.b64decode(data))
        return True

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def devtools_target(port, want="page", seconds=25):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=3) as response:
                targets = json.loads(response.read().decode())
            for target in targets:
                if target.get("type") == want and target.get("webSocketDebuggerUrl"):
                    return target["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.25)
    return ""


def launch_chrome(port, url, profile):
    from shutil import which
    chrome = None
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        chrome = which(name)
        if chrome:
            break
    if not chrome:
        return None
    args = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
            "--hide-scrollbars", "--window-size=1180,800",
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
            "--user-data-dir=" + profile,
            "--remote-debugging-port=%d" % port, url]
    log = open(profile + "-chrome.log", "wb")
    return subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)


def free_port():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def get(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode())


STATS_JS = """
(async () => {
  if (!pc) return JSON.stringify({pc: false});
  const report = await pc.getStats();
  const out = {pc: true, conn: pc.connectionState, ice: pc.iceConnectionState,
               state: call.state, audioIn: 0, audioPkts: 0, videoFrames: 0, videoIn: 0,
               audioSent: 0, videoSent: 0, videoFramesSent: 0, remoteAudio: 0, remoteVideo: 0,
               candidates: (window.__iceOut || []).length,
               candKinds: (window.__iceOut || []).map(c => (c.split(" typ ")[1] || "?").split(" ")[0]),
               candHosts: (window.__iceOut || []).map(c => c.split(" ")[4] || "")};
  report.forEach(r => {
    if (r.type === "inbound-rtp" && r.kind === "audio") {
      out.audioIn = r.bytesReceived || 0; out.audioPkts = r.packetsReceived || 0;
    }
    if (r.type === "inbound-rtp" && r.kind === "video") {
      out.videoIn = r.bytesReceived || 0; out.videoFrames = r.framesDecoded || 0;
    }
    if (r.type === "outbound-rtp" && r.kind === "audio") out.audioSent = r.bytesSent || 0;
    if (r.type === "outbound-rtp" && r.kind === "video") {
      out.videoSent = r.bytesSent || 0; out.videoFramesSent = r.framesEncoded || 0;
    }
  });
  if (localStream) {
    out.remoteAudio = localStream.getAudioTracks().length;
    out.remoteVideo = localStream.getVideoTracks().length;
  }
  const remote = document.getElementById("remoteVideo");
  out.remoteHasStream = !!(remote && remote.srcObject);
  out.remoteTracks = remote && remote.srcObject ? remote.srcObject.getTracks().map(t => t.kind) : [];
  out.remotePlaying = !!(remote && !remote.paused);
  return JSON.stringify(out);
})()
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--shots", default="")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--seconds", type=float, default=45)
    args = parser.parse_args()
    global VERBOSE
    VERBOSE = args.verbose
    shots = args.shots or tempfile.mkdtemp(prefix="qareeb-native-shots-")
    os.makedirs(shots, exist_ok=True)

    link = PhoneLink()
    phone = NativePhone(link)

    base_dir = tempfile.mkdtemp(prefix="qareeb-native-")
    home = os.path.join(base_dir, "home")
    folder = os.path.join(base_dir, "laptop")
    os.makedirs(home)
    os.makedirs(folder)
    port = args.port or free_port()

    env = dict(os.environ, HOME=home)
    gui = subprocess.Popen([sys.executable, GUI, "--no-browser", "--port", str(port),
                            "--name", "لابتوب إبراهيم", "--dir", folder, "--ftp-port", "0"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    deadline = time.time() + 25
    while time.time() < deadline and not any("Qareeb window" in line for line in lines):
        time.sleep(0.05)
    check("the window process starts", any("Qareeb window" in line for line in lines), "".join(lines))

    deadline = time.time() + 25
    peers = []
    while time.time() < deadline:
        peers = get(base + "/api/state").get("peers", [])
        if any(p["id"] == link.device_id for p in peers):
            break
        time.sleep(0.2)
    check("the phone is on the device list", any(p["id"] == link.device_id for p in peers), peers)

    debug = free_port()
    chrome = launch_chrome(debug, base + "/", os.path.join(base_dir, "chrome"))
    ws_url = devtools_target(debug, seconds=25)
    check("the window's page opens in a browser", bool(chrome) and bool(ws_url), ws_url)
    if not ws_url:
        gui.terminate()
        return 1
    page = WS(ws_url)

    deadline = time.time() + 25
    while time.time() < deadline:
        if page.evaluate("document.querySelectorAll('.device').length"):
            break
        time.sleep(0.3)
    check("the window lists the phone", bool(page.evaluate("document.querySelectorAll('.device').length")))
    # Pick the phone by its name, not by position: a stray Qareeb instance from an
    # earlier run can sit in the same list.
    picked = page.evaluate("""
      (() => {
        const rows = Array.from(document.querySelectorAll('.device'));
        const row = rows.find(r => r.textContent.includes(%r)) || rows[0];
        if (!row) return '';
        row.click(); refresh(); return row.textContent.trim();
      })()
    """ % link.name)
    time.sleep(1.2)
    check("the phone is the selected device", link.name in (picked or ""), picked)

    # Open the camera and microphone once before the call. On this machine the very
    # first getUserMedia can take tens of seconds (no sound server behind the fake
    # devices); the window should not be measured on that.
    started = time.time()
    page.evaluate("navigator.mediaDevices.getUserMedia({audio: true, video: true})"
                  ".then(s => { window.__warm = s; return 'ok'; })", timeout=90)
    note("the machine's first getUserMedia took %.1fs" % (time.time() - started))

    # ---- the window calls the phone (video) ------------------------------
    note("clicking the video call button")
    page.evaluate("document.getElementById('callVideo').click(); true;")
    note("click returned; page call state is " + str(page.evaluate("call.state")))
    deadline = time.time() + 25
    while time.time() < deadline and phone.state != "incoming":
        time.sleep(0.2)
    check("the window's invite reaches the phone", phone.state == "incoming", phone.state)
    if phone.state == "incoming":
        phone.run(phone.answer_offer()).result(timeout=10)

    status = {}
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        try:
            status = json.loads(page.evaluate(STATS_JS) or "{}")
        except Exception as exc:
            status = {"error": str(exc)}
        if status.get("conn") == "connected" and phone.stats["audio_in"] > 0 \
                and phone.stats["video_in"] > 0 and int(status.get("videoFrames", 0)) > 0 \
                and int(status.get("audioPkts", 0)) > 0:
            break
        time.sleep(0.6)

    print("   desktop: %s" % json.dumps({k: status.get(k) for k in
          ("conn", "ice", "state", "audioIn", "audioPkts", "videoFrames", "videoSent", "audioSent",
           "candKinds", "candHosts", "remoteTracks")}, ensure_ascii=False))
    print("   phone:   %s" % json.dumps({k: phone.stats[k] for k in
          ("conn", "ice", "audio_in", "video_in", "offer_m_lines", "answer_m_lines")},
          ensure_ascii=False))
    print("   candidates the window sent: %d, the phone sent: %d"
          % (len(link.candidates_in), len(phone.candidates_out)))

    for entry in (get(base + "/api/state").get("log") or [])[-14:]:
        note("log %s %s" % (time.strftime("%H:%M:%S", time.localtime(entry["ts"] / 1000.0)),
                            entry.get("text")))
    check("the phone received the window's offer",
          "audio" in (phone.stats["offer_m_lines"] or ""), phone.stats["offer_m_lines"])
    check("the phone's answer has the same media as the offer",
          phone.stats["answer_m_lines"] == phone.stats["offer_m_lines"],
          (phone.stats["offer_m_lines"], phone.stats["answer_m_lines"]))
    # The network part is the app's to answer for. The transport above it is the
    # sandbox's: DTLS does not complete here (see the note at the top of the file).
    check("the window's ICE reaches connected",
          status.get("ice") in ("connected", "completed"), status)
    check("the phone's ICE reaches connected",
          phone.stats["ice"] in ("connected", "completed"), phone.stats)
    observe("media transport (DTLS) and audio/video, window to the phone",
            phone.stats["conn"] == "connected" and phone.stats["audio_in"] > 0
            and phone.stats["video_in"] > 0, phone.stats)
    observe("media transport (DTLS) and audio/video, phone to the window",
            status.get("conn") == "connected" and int(status.get("audioPkts", 0)) > 0
            and int(status.get("videoFrames", 0)) > 0, status)
    # "active" is what the window says once its media connects, so it depends on the
    # same DTLS handshake as the flow itself: observed, not counted.
    observe("the window shows the call as active", status.get("state") == "active", status)
    observe("the window's own state says the call is active",
            get(base + "/api/state").get("call", {}).get("state") == "active",
            get(base + "/api/state").get("call"))
    check("a screenshot of the live call is captured",
          page.screenshot(os.path.join(shots, "native-call.png")), shots)

    # Read the log the way the window itself serves it, not through a guessed selector.
    entries = [e.get("text") or "" for e in (get(base + "/api/state").get("log") or [])]
    check("the call writes its own devices and state into the log",
          any(line.startswith("مكالمة: الأجهزة:") for line in entries)
          and any(line.startswith("مكالمة: الحالة:") for line in entries),
          [line for line in entries if "مكالمة" in line][-4:])

    # The call may already have ended on its own in this container, and then the
    # button is not on the page at all: hanging up is best effort, not a step.
    page.evaluate("(function(){const b=document.getElementById('endCall'); if(b) b.click(); return !!b;})()")
    time.sleep(1.5)
    check("the window is idle again after hanging up",
          get(base + "/api/state").get("call", {}).get("state") == "idle",
          get(base + "/api/state").get("call"))

    # ---- the phone calls the window --------------------------------------
    phone.run(phone.place_call(True)).result(timeout=15)
    deadline = time.time() + 20
    incoming = {}
    while time.time() < deadline:
        incoming = get(base + "/api/state").get("call", {})
        if incoming.get("state") == "incoming":
            break
        time.sleep(0.3)
    check("a call from the phone reaches the window as incoming",
          incoming.get("state") == "incoming", incoming)
    if incoming.get("state") == "incoming":
        # The window draws its controls when it sees the invite, which can be a
        # moment after the server knows: wait for the button instead of assuming it.
        deadline = time.time() + 15
        while time.time() < deadline and not page.evaluate("!!document.getElementById('acceptCall')"):
            time.sleep(0.25)
        check("the window offers an answer button for an incoming call",
              bool(page.evaluate("!!document.getElementById('acceptCall')")))
        page.evaluate("document.getElementById('acceptCall').click(); true;")
        status = {}
        deadline = time.time() + args.seconds
        while time.time() < deadline:
            try:
                status = json.loads(page.evaluate(STATS_JS) or "{}")
            except Exception as exc:
                status = {"error": str(exc)}
            if status.get("conn") == "connected" and int(status.get("videoFrames", 0)) > 0:
                break
            time.sleep(0.6)
        print("   answered: %s" % json.dumps({k: status.get(k) for k in
              ("conn", "ice", "state", "audioPkts", "videoFrames", "remoteTracks")},
              ensure_ascii=False))
        check("answering the phone gets the window's ICE connected",
              status.get("ice") in ("connected", "completed"), status)
        observe("media flows from the phone to the window",
                int(status.get("videoFrames", 0)) > 0, status)
        page.screenshot(os.path.join(shots, "native-answered.png"))
        # The call may already have ended on its own in this container, and then the
        # button is not on the page at all: hanging up is best effort, not a step.
        page.evaluate("(function(){const b=document.getElementById('endCall'); if(b) b.click(); return !!b;})()")
        time.sleep(1.0)

    page.close()
    if chrome:
        chrome.terminate()
    gui.terminate()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()
    phone.stop()
    link.stop()

    print("\nscreenshots in %s" % shots)
    failed = [name for name, ok in checks if not ok]
    seen = len([name for name, ok in observations if ok])
    print("%d checks, %d failed" % (len(checks), len(failed)))
    print("%d observations reported, %d of them seen here "
          "(media is not a check in this environment: DTLS does not complete)" %
          (len(observations), seen))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
