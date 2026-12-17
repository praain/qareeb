#!/usr/bin/env python3
"""Call signalling test for the Qareeb desktop window.

The "phone" here is written straight from the Kotlin in
app/src/main/java/com/qareeb/app/core/{Wire,Lan}.kt and from the call flow in
QareebViewModel.kt: it beacons, answers the laptop's connection, and speaks the
CALL_* frames. The window is driven through its own HTTP API the way the page
does, so this checks the signalling path end to end without a browser.

What this does NOT cover: the media itself. SDP and ICE are carried and handed
to the window in order; the browser test (tests/browser_call_test.py) is what
proves a real WebRTC call connects.

Run:  python3 linux/tests/call_test.py
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)
GUI = os.path.join(LINUX, "qareeb_gui.py")

MAGIC = b"QRB1"
HELLO, TEXT, FILE_START, FILE_CHUNK, FILE_END, RECEIPT, BYE = 1, 2, 3, 4, 5, 6, 7
CALL_INVITE, CALL_ACCEPT, CALL_DECLINE, CALL_END = 8, 9, 10, 11
CALL_SDP, CALL_ICE = 13, 14

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-700:]))


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_frame(sock, ftype, payload=b""):
    sock.sendall(MAGIC + bytes((ftype, 0)) + len(payload).to_bytes(4, "big") + payload)


def send_json(sock, ftype, obj):
    send_frame(sock, ftype, json.dumps(obj, separators=(",", ":")).encode("utf-8"))


def read_frame(sock, timeout=8.0):
    sock.settimeout(timeout)
    header = recv_exact(sock, 10)
    if header is None:
        return None
    if header[:4] != MAGIC:
        raise AssertionError("bad magic %r" % header[:4])
    length = int.from_bytes(header[6:10], "big")
    payload = recv_exact(sock, length) if length else b""
    return header[4], payload


def frame_json(payload):
    try:
        return json.loads(payload.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}


class Phone:
    """A phone that answers the laptop, beacons, and speaks the call frames."""

    def __init__(self, device_id="phone0001", name="هاتف سارة"):
        self.device_id = device_id
        self.name = name
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.sock = None
        self.frames = []
        self.connections = 0
        self.lock = threading.Lock()
        self.running = True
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
            with self.lock:
                self.connections += 1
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
                self.frames = []
            while self.running:
                frame = read_frame(sock, timeout=60.0)
                if frame is None:
                    break
                with self.lock:
                    self.frames.append((frame[0], frame_json(frame[1])))
        except (OSError, AssertionError):
            pass

    def send(self, ftype, obj=None):
        with self.lock:
            sock = self.sock
        if sock is None:
            raise AssertionError("the laptop is not connected to the phone")
        send_json(sock, ftype, obj or {})

    def wait_frame(self, ftype, seconds=8.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            with self.lock:
                for code, body in self.frames:
                    if code == ftype:
                        self.frames.remove((code, body))
                        return body
            time.sleep(0.05)
        return None

    def stop(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass


def get(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode())


def post_json(url, payload):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return {"error": json.loads(exc.read().decode() or "{}").get("error", str(exc))}


def wait_state(base, predicate, seconds=12.0):
    deadline = time.time() + seconds
    last = {}
    while time.time() < deadline:
        last = get(base + "/api/state")
        if predicate(last):
            return last
        time.sleep(0.1)
    return last


def signals(base, since=0, timeout=1):
    return get(base + "/api/call/signals?since=%d&timeout=%d" % (since, timeout))


def wait_signal(base, since, kind, seconds=8.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        data = signals(base, since, 1)
        for item in data.get("signals", []):
            if item.get("type") == kind:
                # Advance only past the signal that was used, so a batch that
                # carried two kinds does not hide the second one.
                return item, item.get("seq", since)
        time.sleep(0.1)
    return None, since


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8897)
    args = parser.parse_args()

    base_dir = tempfile.mkdtemp(prefix="qareeb-call-")
    home = os.path.join(base_dir, "home")
    folder = os.path.join(base_dir, "laptop")
    os.makedirs(home)
    os.makedirs(folder)

    phone = Phone()
    env = dict(os.environ, HOME=home)
    gui = subprocess.Popen([sys.executable, GUI, "--no-browser", "--port", str(args.port),
                            "--name", "لابتوب إبراهيم", "--dir", folder, "--ftp-port", "2225"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    base = "http://127.0.0.1:%d" % args.port
    deadline = time.time() + 20
    while time.time() < deadline:
        if any("Qareeb window" in line for line in lines):
            break
        time.sleep(0.05)
    check("the window process starts", any("Qareeb window" in line for line in lines), "".join(lines))

    state = wait_state(base, lambda s: any(p["id"] == phone.device_id for p in s.get("peers", [])), 15)
    peers = [p for p in state.get("peers", []) if p["id"] == phone.device_id]
    check("the phone shows up from its beacon", bool(peers), json.dumps(state.get("peers"), ensure_ascii=False))
    peer = peers[0] if peers else {}
    check("the admin view carries the full device picture",
          peer.get("host") == "127.0.0.1" and peer.get("port") == phone.port
          and peer.get("ftp_port") == 2221 and peer.get("protocol") == "QRB1 v1"
          and peer.get("state") in ("على الشبكة", "متصل") and peer.get("first_seen")
          and "seen_at" in peer and "rtt_ms" in peer,
          json.dumps(peer, ensure_ascii=False))
    check("the phone advertises its FTP port and the window reads it",
          peer.get("ftp_known") is True, json.dumps(peer, ensure_ascii=False))

    # ---- the laptop calls -------------------------------------------------
    started = post_json(base + "/api/call/start", {"peer": phone.device_id, "video": True})
    invite = phone.wait_frame(CALL_INVITE, 10)
    check("a video call from the window sends CALL_INVITE {video:true} to the phone",
          bool(invite) and invite.get("video") is True, invite)
    check("the window shows the call as outgoing", started.get("state") == "outgoing", started)

    phone.send(CALL_ACCEPT)
    accepted, seq = wait_signal(base, 0, "accepted", 8)
    check("CALL_ACCEPT from the phone reaches the page as a signal", bool(accepted), accepted)
    connecting = wait_state(base, lambda s: s.get("call", {}).get("state") == "connecting", 5)
    check("the call moves to connecting when the phone answers",
          connecting.get("call", {}).get("state") == "connecting", connecting.get("call"))

    offer_sdp = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
    post_json(base + "/api/call/sdp", {"type": "offer", "sdp": offer_sdp})
    carried = phone.wait_frame(CALL_SDP, 8)
    check("the offer the page makes is carried to the phone as CALL_SDP",
          bool(carried) and carried.get("type") == "offer" and offer_sdp in carried.get("sdp", ""), carried)

    answer_sdp = "v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=-\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
    phone.send(CALL_SDP, {"type": "answer", "sdp": answer_sdp})
    phone.send(CALL_ICE, {"mid": "0", "index": 0, "candidate": "candidate:1 1 udp 2130706431 127.0.0.1 5004 typ host"})
    answer, seq = wait_signal(base, seq, "sdp", 8)
    ice, seq = wait_signal(base, seq, "ice", 8)
    check("the phone's answer reaches the page", bool(answer) and answer.get("kind") == "answer"
          and answer_sdp in answer.get("sdp", ""), answer)
    check("the phone's ICE candidate reaches the page with its mid and index",
          bool(ice) and ice.get("mid") == "0" and ice.get("index") == 0
          and "127.0.0.1" in ice.get("candidate", ""), ice)

    post_json(base + "/api/call/ice", {"mid": "0", "index": 0,
                                       "candidate": "candidate:2 1 udp 2130706431 192.168.1.5 6000 typ host"})
    ours = phone.wait_frame(CALL_ICE, 8)
    check("the page's ICE candidate is carried to the phone as CALL_ICE",
          bool(ours) and ours.get("mid") == "0" and "192.168.1.5" in ours.get("candidate", ""), ours)

    active = post_json(base + "/api/call/state", {"state": "active"})
    check("the call turns active when the media side connects", active.get("state") == "active", active)
    flags = post_json(base + "/api/call/flags", {"muted": True, "camera": False})
    check("mute and camera are reflected in the call state",
          flags.get("muted") is True and flags.get("camera") is False, flags)

    ended = post_json(base + "/api/call/end", {})
    check("ending the call sends CALL_END to the phone",
          phone.wait_frame(CALL_END, 8) is not None, "no CALL_END")
    check("the call state is back to idle", ended.get("state") == "idle", ended)

    # ---- the phone calls the laptop --------------------------------------
    phone.send(CALL_INVITE, {"video": False})
    incoming = wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    call = incoming.get("call", {})
    check("an incoming call from the phone shows as incoming with the caller's name",
          call.get("state") == "incoming" and call.get("name") == "هاتف سارة"
          and call.get("video") is False, call)
    invite_signal, seq2 = wait_signal(base, 0, "invite", 8)
    check("the page is told about the incoming call", bool(invite_signal)
          and invite_signal.get("peer") == phone.device_id, invite_signal)

    post_json(base + "/api/call/accept", {})
    check("accepting from the window sends CALL_ACCEPT to the phone",
          phone.wait_frame(CALL_ACCEPT, 8) is not None, "no CALL_ACCEPT")

    phone.send(CALL_SDP, {"type": "offer", "sdp": offer_sdp})
    got_offer, seq2 = wait_signal(base, seq2, "sdp", 8)
    check("the phone's offer reaches the page as an offer",
          bool(got_offer) and got_offer.get("kind") == "offer", got_offer)
    post_json(base + "/api/call/sdp", {"type": "answer", "sdp": answer_sdp})
    answer_frame = phone.wait_frame(CALL_SDP, 8)
    check("the answer the page makes is carried back to the phone",
          bool(answer_frame) and answer_frame.get("type") == "answer", answer_frame)

    phone.send(CALL_END, {})
    after_end, seq2 = wait_signal(base, seq2, "ended", 8)
    check("a CALL_END from the phone closes the call in the window",
          bool(after_end) and wait_state(base, lambda s: s.get("call", {}).get("state") == "idle", 5)
          .get("call", {}).get("state") == "idle", after_end)

    # ---- decline and busy -------------------------------------------------
    phone.send(CALL_INVITE, {"video": True})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    post_json(base + "/api/call/decline", {})
    check("declining from the window sends CALL_DECLINE to the phone",
          phone.wait_frame(CALL_DECLINE, 8) is not None, "no CALL_DECLINE")

    post_json(base + "/api/call/start", {"peer": phone.device_id, "video": False})
    phone.wait_frame(CALL_INVITE, 8)
    phone.send(CALL_INVITE, {"video": False})
    busy = phone.wait_frame(CALL_DECLINE, 8)
    check("a second call while one is running is declined automatically", busy is not None, "no busy decline")
    post_json(base + "/api/call/end", {})

    # ---- reconnect --------------------------------------------------------
    before = phone.connections
    reconnected = post_json(base + "/api/reconnect", {"peer": phone.device_id})
    deadline = time.time() + 8
    while time.time() < deadline and phone.connections <= before:
        time.sleep(0.1)
    check("the reconnect button builds a new link to the phone",
          reconnected.get("ok") and phone.connections > before
          and reconnected.get("port") == phone.port, (reconnected, phone.connections, before))
    check("the reconnect reports the handshake time", int(reconnected.get("rtt_ms", 0)) >= 1, reconnected)
    after = wait_state(base, lambda s: any(p["id"] == phone.device_id and p["connected"]
                                           for p in s.get("peers", [])), 8)
    check("after reconnecting the device reads as connected",
          any(p["id"] == phone.device_id and p["connected"] for p in after.get("peers", [])),
          json.dumps(after.get("peers"), ensure_ascii=False))
    peer_after = [p for p in after.get("peers", []) if p["id"] == phone.device_id][0]
    check("the admin view shows when the link was opened and the last activity",
          peer_after.get("connected_at", 0) > 0 and peer_after.get("last_activity") is not None
          and peer_after.get("rtt_ms", 0) >= 1, json.dumps(peer_after, ensure_ascii=False))

    log_text = " | ".join(item["text"] for item in after.get("log", []))
    check("the log records the calls", "مكالمة" in log_text, log_text[-400:])

    gui.terminate()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()
    phone.stop()

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
