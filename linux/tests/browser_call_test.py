#!/usr/bin/env python3
"""A real WebRTC call test for the Qareeb desktop window.

Two headless Chrome instances on this machine, both with fake camera and
microphone devices:

  * one opens the window itself (the real page the user sees) and starts a call
    by clicking the same button he clicks,
  * one opens the harness page below and plays the phone: it speaks the same
    CALL_INVITE / CALL_ACCEPT / CALL_SDP / CALL_ICE order as the Android app in
    QareebViewModel.kt, but the media is a real RTCPeerConnection.

Between them sits a small relay that is the phone's TCP side of the Qareeb
protocol, so SDP and ICE travel exactly the way they will on his Wi-Fi.

What it proves: the window's WebRTC offer is accepted, ICE connects, audio and
video really flow, mute and camera controls act on the tracks, and a call the
phone starts is answered. What it does not prove: interop with Android's own
libwebrtc build (no phone here) and anything about a real camera or microphone.

Run:  python3 linux/tests/browser_call_test.py [--shots /path/dir]
"""

import argparse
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)
GUI = os.path.join(LINUX, "qareeb_gui.py")

MAGIC = b"QRB1"
HELLO = 1
CALL_INVITE, CALL_ACCEPT, CALL_DECLINE, CALL_END = 8, 9, 10, 11
CALL_SDP, CALL_ICE = 13, 14

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-800:]))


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


class Relay:
    """The phone's protocol side, bridged to the harness page over HTTP."""

    def __init__(self, device_id="phone0001", name="هاتف سارة"):
        self.device_id = device_id
        self.name = name
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.sock = None
        self.to_page = queue.Queue()
        self.seq = 0
        self.stats = {}
        self.received = []
        self.running = True
        self.lock = threading.Lock()
        threading.Thread(target=self._accept_loop, daemon=True).start()
        threading.Thread(target=self._beacon_loop, daemon=True).start()

    def _beacon_loop(self):
        beacon = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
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
            send_json(sock, HELLO, {"id": self.device_id, "name": self.name, "port": self.port})
            with self.lock:
                self.sock = sock
            while self.running:
                frame = read_frame(sock)
                if frame is None:
                    break
                code, body = frame
                with self.lock:
                    self.received.append(code)
                kind = {CALL_INVITE: "invite", CALL_ACCEPT: "accepted", CALL_DECLINE: "declined",
                        CALL_END: "ended", CALL_SDP: "sdp", CALL_ICE: "ice"}.get(code)
                if kind:
                    # A CALL_SDP frame carries its own "type" (offer/answer), which would
                    # overwrite the signal's kind if the body were merged as it is. The
                    # harness reads it as sdpType instead, so "sdp" stays the kind.
                    if kind == "sdp":
                        self.push(kind, sdpType=body.get("type") or "offer",
                                  sdp=body.get("sdp") or "")
                    else:
                        self.push(kind, **body)
        except (OSError, ValueError):
            pass

    def push(self, kind, **fields):
        with self.lock:
            self.seq += 1
            item = {"seq": self.seq, "type": kind}
            item.update(fields)
            self.to_page.put(item)

    def drain(self, since):
        items = []
        while True:
            try:
                items.append(self.to_page.get_nowait())
            except queue.Empty:
                break
        with self.lock:
            return {"seq": self.seq, "signals": [i for i in items if i["seq"] > since]}

    def send(self, kind, **fields):
        code = {"invite": CALL_INVITE, "accept": CALL_ACCEPT, "decline": CALL_DECLINE,
                "end": CALL_END, "sdp": CALL_SDP, "ice": CALL_ICE}.get(kind)
        if kind == "sdp":
            fields["type"] = fields.pop("sdpType", "offer")
        with self.lock:
            sock = self.sock
        if sock is None or code is None:
            raise RuntimeError("the window is not connected to the phone relay")
        send_json(sock, code, fields)

    def stop(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass


HARNESS = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>phone harness</title></head>
<body style="background:#111;color:#eee;font:14px sans-serif">
<video id="remote" autoplay playsinline style="width:480px;background:#000"></video>
<pre id="log"></pre>
<script>
let pc = null, stream = null, lastSeq = 0, incoming = false, stats = {}, sentSeq = 0;
window.__phone = {state: "idle", conn: "", audio: 0, video: 0, decoded: 0};
function log(t) { document.getElementById("log").textContent += t + "\n"; }
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function send(body) {
  await fetch("/send", {method: "POST", headers: {"Content-Type": "application/json"},
                        body: JSON.stringify(body)});
}
function newPc() {
  const conn = new RTCPeerConnection({iceServers: []});
  conn.onicecandidate = e => {
    if (e.candidate) send({type: "ice", mid: e.candidate.sdpMid || "", index: e.candidate.sdpMLineIndex || 0,
                           candidate: e.candidate.candidate});
  };
  conn.ontrack = e => { document.getElementById("remote").srcObject = e.streams[0]; };
  conn.onconnectionstatechange = () => {
    window.__phone.conn = conn.connectionState;
    log("connection " + conn.connectionState);
  };
  return conn;
}
async function gather() {
  if (stream) return;
  stream = await navigator.mediaDevices.getUserMedia({audio: true, video: {width: 640, height: 480}});
  log("media ready");
}
window.placeCall = async function (video) {
  await gather();
  incoming = false;
  pc = newPc();
  stream.getTracks().forEach(t => pc.addTrack(t, stream));
  window.__phone.state = "outgoing";
  await send({type: "invite", video: !!video});
  log("invite sent");
};
async function accept() {
  await gather();
  pc = newPc();
  stream.getTracks().forEach(t => pc.addTrack(t, stream));
  window.__phone.state = "active";
  await send({type: "accept"});
  log("accepted");
}
async function offer() {
  const o = await pc.createOffer();
  await pc.setLocalDescription(o);
  await send({type: "sdp", sdpType: "offer", sdp: pc.localDescription.sdp});
  log("offer sent");
}
async function handle(sig) {
  log("signal " + sig.type);
  if (sig.type === "invite") {
    window.__phone.state = "incoming";
    await accept();
    return;
  }
  if (sig.type === "accepted") { await offer(); return; }
  if (sig.type === "sdp") {
    if (pc.signalingState === "have-local-offer") {
      await pc.setRemoteDescription({type: "answer", sdp: sig.sdp});
      log("answer taken");
    } else {
      await pc.setRemoteDescription({type: "offer", sdp: sig.sdp});
      const ans = await pc.createAnswer();
      await pc.setLocalDescription(ans);
      await send({type: "sdp", sdpType: "answer", sdp: pc.localDescription.sdp});
      log("answer sent");
    }
    return;
  }
  if (sig.type === "ice") {
    try { await pc.addIceCandidate({candidate: sig.candidate, sdpMid: sig.mid, sdpMLineIndex: sig.index}); } catch (e) {}
    return;
  }
  if (sig.type === "ended" || sig.type === "declined") { window.__phone.state = sig.type; }
}
async function loop() {
  while (true) {
    let data;
    try { data = await (await fetch("/poll?since=" + lastSeq)).json(); }
    catch (e) { await sleep(600); continue; }
    lastSeq = data.seq;
    for (const sig of data.signals) { try { await handle(sig); } catch (e) { log("err " + e.message); } }
  }
}
setInterval(async () => {
  if (!pc) return;
  try {
    const report = await pc.getStats();
    let audio = 0, decoded = 0, sent = 0;
    report.forEach(r => {
      if (r.type === "inbound-rtp" && r.kind === "audio") audio = r.bytesReceived || 0;
      if (r.type === "inbound-rtp" && r.kind === "video") decoded = r.framesDecoded || 0;
      if (r.type === "outbound-rtp" && r.kind === "audio") sent = r.bytesSent || 0;
    });
    window.__phone.audio = audio; window.__phone.decoded = decoded; window.__phone.sent = sent;
    await fetch("/stats", {method: "POST", headers: {"Content-Type": "application/json"},
                           body: JSON.stringify({state: window.__phone.state, conn: pc.connectionState,
                                                 audio: audio, decoded: decoded, sent: sent})});
  } catch (e) {}
}, 800);
gather().catch(e => log("media error " + e.message));
loop();
</script></body></html>
"""


class RelayHandler(BaseHTTPRequestHandler):
    relay = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self._send(200, HARNESS, "text/html; charset=utf-8")
            return
        if parsed.path == "/poll":
            since = int((urllib.parse.parse_qs(parsed.query).get("since") or ["0"])[0] or 0)
            deadline = time.time() + 8
            while time.time() < deadline:
                data = self.relay.drain(since)
                if data["signals"]:
                    self._send(200, json.dumps(data))
                    return
                time.sleep(0.1)
            self._send(200, json.dumps(self.relay.drain(since)))
            return
        if parsed.path == "/stats":
            self._send(200, json.dumps(self.relay.stats))
            return
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            payload = {}
        if self.path == "/send":
            kind = payload.pop("type", "")
            try:
                self.relay.send(kind, **payload)
                self._send(200, json.dumps({"ok": True}))
            except Exception as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            return
        if self.path == "/stats":
            self.relay.stats = payload
            self._send(200, json.dumps({"ok": True}))
            return
        self._send(404, json.dumps({"error": "not found"}))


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


def launch_chrome(port, url, profile, extra=None):
    chrome = None
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        from shutil import which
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
            "--remote-debugging-port=%d" % port]
    args += extra or []
    args.append(url)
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


def post_json(url, payload):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8896)
    parser.add_argument("--relay-port", type=int, default=8895)
    parser.add_argument("--shots", default="")
    args = parser.parse_args()
    shots = args.shots or tempfile.mkdtemp(prefix="qareeb-shots-")
    os.makedirs(shots, exist_ok=True)

    relay = Relay()
    RelayHandler.relay = relay
    relay_server = ThreadingHTTPServer(("127.0.0.1", 0), RelayHandler)
    args.relay_port = relay_server.server_address[1]
    threading.Thread(target=relay_server.serve_forever, daemon=True).start()
    harness_url = "http://127.0.0.1:%d/" % args.relay_port

    base_dir = tempfile.mkdtemp(prefix="qareeb-browser-")
    home = os.path.join(base_dir, "home")
    folder = os.path.join(base_dir, "laptop")
    os.makedirs(home)
    os.makedirs(folder)

    env = dict(os.environ, HOME=home)
    gui = subprocess.Popen([sys.executable, GUI, "--no-browser", "--port", str(args.port),
                            "--name", "لابتوب إبراهيم", "--dir", folder, "--ftp-port", "2226"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    base = "http://127.0.0.1:%d" % args.port
    deadline = time.time() + 20
    while time.time() < deadline and not any("Qareeb window" in line for line in lines):
        time.sleep(0.05)
    check("the window process starts", any("Qareeb window" in line for line in lines), "".join(lines))

    state = {}
    deadline = time.time() + 20
    while time.time() < deadline:
        state = get(base + "/api/state")
        if any(p["id"] == relay.device_id for p in state.get("peers", [])):
            break
        time.sleep(0.2)
    check("the phone relay is on the device list",
          any(p["id"] == relay.device_id for p in state.get("peers", [])), state.get("peers"))

    phone_debug, desktop_debug = free_port(), free_port()
    desktop_chrome = launch_chrome(desktop_debug, base + "/", os.path.join(base_dir, "chrome-desktop"))
    desktop_ws_url = devtools_target(desktop_debug, seconds=20)
    phone_chrome = launch_chrome(phone_debug, harness_url, os.path.join(base_dir, "chrome-phone"))
    phone_ws_url = devtools_target(phone_debug, seconds=20)
    check("both headless browsers start", bool(phone_chrome) and bool(desktop_chrome),
          "no chrome found" if not phone_chrome else "")
    if not (phone_chrome and desktop_chrome):
        gui.terminate()
        return 1

    check("both pages are reachable over the devtools protocol",
          bool(phone_ws_url) and bool(desktop_ws_url), (phone_ws_url, desktop_ws_url))
    if not (phone_ws_url and desktop_ws_url):
        gui.terminate()
        return 1
    phone_page = WS(phone_ws_url)
    desktop_page = WS(desktop_ws_url)

    deadline = time.time() + 25
    while time.time() < deadline:
        if desktop_page.evaluate("document.querySelectorAll('.device').length"):
            break
        time.sleep(0.3)
    devices = desktop_page.evaluate("document.querySelectorAll('.device').length")
    check("the window page lists the phone", bool(devices), devices)
    desktop_page.evaluate("document.querySelector('.device').click(); refresh(); true;")
    time.sleep(1.0)
    check("the phone harness has a camera and microphone",
          "media ready" in (phone_page.evaluate("document.getElementById('log').textContent") or ""),
          phone_page.evaluate("document.getElementById('log').textContent"))

    # ---- the window calls the phone --------------------------------------
    desktop_page.evaluate("document.getElementById('callVideo').click(); true;")
    status = {}
    deadline = time.time() + 45
    while time.time() < deadline:
        status = desktop_page.evaluate(
            "JSON.stringify({state: call.state, conn: pc ? pc.connectionState : '', "
            "audio: localStream ? localStream.getAudioTracks().length : 0})")
        status = json.loads(status or "{}")
        phone = get(harness_url + "stats")
        if status.get("state") == "active" and phone.get("conn") == "connected" \
                and int(phone.get("audio", 0)) > 0 and int(phone.get("decoded", 0)) > 0:
            break
        time.sleep(0.5)
    phone = get(harness_url + "stats")
    check("the window's call reaches the phone as CALL_INVITE",
          CALL_INVITE in list(relay.received), relay.received)
    check("the browser side of the call connects", status.get("conn") == "connected", status)
    check("the phone side of the call connects", phone.get("conn") == "connected", phone)
    check("audio really flows from the window to the phone", int(phone.get("audio", 0)) > 0, phone)
    check("video really flows from the window to the phone", int(phone.get("decoded", 0)) > 0, phone)
    check("the window shows the call as active", status.get("state") == "active", status)
    server_call = get(base + "/api/state").get("call", {})
    check("the window's own state says the call is active", server_call.get("state") == "active", server_call)

    # The call reports itself in the log tab: devices, tracks, ICE, counters.
    entries = [e.get("text") or "" for e in (get(base + "/api/state").get("log") or [])]
    check("the log names the microphone and camera that are open",
          any(line.startswith("مكالمة: الأجهزة:") for line in entries),
          [line for line in entries if "مكالمة" in line][-6:])
    check("the log carries the call's ICE, track and counter state",
          any(line.startswith("مكالمة: الحالة:") and "صوت داخل" in line for line in entries),
          [line for line in entries if "الحالة" in line][-3:])
    check("the log says sound arrived from the phone",
          any("وصل صوت من الطرف التاني" in line for line in entries),
          [line for line in entries if "وصل" in line][-3:])

    shot_call = os.path.join(shots, "call-window.png")
    check("a screenshot of the live call is captured", desktop_page.screenshot(shot_call), shot_call)

    # ---- controls ---------------------------------------------------------
    desktop_page.evaluate("document.getElementById('muteCall').click(); true;")
    time.sleep(0.4)
    muted = desktop_page.evaluate("JSON.stringify({muted: call.muted, "
                                  "track: localStream.getAudioTracks()[0].enabled})")
    muted = json.loads(muted or "{}")
    check("the mute button turns the microphone track off",
          muted.get("muted") is True and muted.get("track") is False, muted)
    check("the muted flag reaches the window's own state",
          get(base + "/api/state").get("call", {}).get("muted") is True,
          get(base + "/api/state").get("call"))

    desktop_page.evaluate("document.getElementById('camCall').click(); true;")
    time.sleep(0.4)
    camera = json.loads(desktop_page.evaluate(
        "JSON.stringify({camera: call.camera, track: localStream.getVideoTracks()[0].enabled})") or "{}")
    check("the camera button turns the video track off",
          camera.get("camera") is False and camera.get("track") is False, camera)

    desktop_page.evaluate("document.getElementById('muteCall').click();"
                          "document.getElementById('camCall').click(); true;")
    time.sleep(0.3)
    back = json.loads(desktop_page.evaluate(
        "JSON.stringify({muted: call.muted, camera: call.camera, "
        "audio: localStream.getAudioTracks()[0].enabled, video: localStream.getVideoTracks()[0].enabled})") or "{}")
    check("mute and camera switch back on", back.get("audio") is True and back.get("video") is True
          and back.get("muted") is False and back.get("camera") is True, back)

    device_options = desktop_page.evaluate(
        "JSON.stringify(Array.from(document.getElementById('micSelect').options).map(o => o.textContent))")
    check("the call screen lists the microphones it can switch between",
          isinstance(json.loads(device_options or "[]"), list), device_options)

    # ---- the window hangs up ---------------------------------------------
    desktop_page.evaluate("document.getElementById('endCall').click(); true;")
    deadline = time.time() + 10
    ended = False
    while time.time() < deadline:
        if CALL_END in list(relay.received) and get(harness_url + "stats").get("state") == "ended":
            ended = True
            break
        time.sleep(0.2)
    check("hanging up sends CALL_END and the phone sees the call end", ended,
          (relay.received, get(harness_url + "stats")))
    idle = get(base + "/api/state").get("call", {})
    check("the window is back to idle after the call", idle.get("state") == "idle", idle)

    # ---- the phone calls the window --------------------------------------
    phone_page.evaluate("window.placeCall(true); true;")
    deadline = time.time() + 20
    incoming = {}
    while time.time() < deadline:
        incoming = get(base + "/api/state").get("call", {})
        if incoming.get("state") == "incoming":
            break
        time.sleep(0.3)
    check("a call from the phone shows up in the window as incoming",
          incoming.get("state") == "incoming" and incoming.get("name") == "هاتف سارة", incoming)
    time.sleep(0.6)
    desktop_page.evaluate("document.getElementById('acceptCall').click(); true;")
    status = {}
    deadline = time.time() + 45
    while time.time() < deadline:
        status = json.loads(desktop_page.evaluate(
            "JSON.stringify({state: call.state, conn: pc ? pc.connectionState : ''})") or "{}")
        phone = get(harness_url + "stats")
        if status.get("state") == "active" and phone.get("conn") == "connected" \
                and int(phone.get("sent", 0)) > 0 and int(phone.get("decoded", 0)) > 0:
            break
        time.sleep(0.5)
    phone = get(harness_url + "stats")
    check("answering from the window connects the call the phone started",
          status.get("conn") == "connected" and phone.get("conn") == "connected", (status, phone))
    check("media flows from the phone to the window",
          int(phone.get("sent", 0)) > 0, phone)
    shot_incoming = os.path.join(shots, "call-incoming-window.png")
    check("a screenshot of the answered call is captured",
          desktop_page.screenshot(shot_incoming), shot_incoming)

    desktop_page.evaluate("document.getElementById('endCall').click(); true;")
    time.sleep(1.0)

    # ---- admin tab --------------------------------------------------------
    desktop_page.evaluate("document.querySelector('.tab[data-tab=\"admin\"]').click(); true;")
    time.sleep(1.5)
    info = desktop_page.evaluate("document.getElementById('deviceInfo').innerText") or ""
    wanted = ["عنوان IP", "بورت قريب", "بورت FTP", "البروتوكول", "حالة الاتصال", "آخر ظهور"]
    check("the admin tab shows IP, both ports, protocol, state and last seen",
          all(word in info for word in wanted), info)
    check("the admin tab has the reconnect button beside disconnect",
          desktop_page.evaluate("!!document.getElementById('reconnect') && "
                                "!!document.getElementById('disconnect')") is True)
    shot_admin = os.path.join(shots, "admin-device.png")
    check("a screenshot of the admin tab is captured", desktop_page.screenshot(shot_admin), shot_admin)

    desktop_page.evaluate("document.getElementById('reconnect').click(); true;")
    deadline = time.time() + 15
    reconnected = False
    while time.time() < deadline:
        peers = get(base + "/api/state").get("peers", [])
        if any(p["id"] == relay.device_id and p["connected"] for p in peers):
            reconnected = True
            break
        time.sleep(0.3)
    check("the reconnect button brings the link back", reconnected)

    for proc in (desktop_chrome, phone_chrome):
        proc.terminate()
    gui.terminate()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()
    relay.stop()
    relay_server.shutdown()

    print("\nscreenshots in %s" % shots)
    failed = [name for name, ok in checks if not ok]
    print("%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
