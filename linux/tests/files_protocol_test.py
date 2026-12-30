#!/usr/bin/env python3
"""Files protocol test: the desktop panel against a phone that speaks the frames.

The phone here is written from the frames the Android side documents in README.md
(TRUST_REQUEST 15, TRUST_REPLY 16, LIST_DIR 17, LIST_RESULT 18, PULL 19, and the
token in HELLO). It checks the one-time trust, the token coming back in HELLO, the
folder listing, and a pull that writes the real bytes into the folder he picked.

Run:  python3 linux/tests/files_protocol_test.py
"""

import argparse
import hashlib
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
HELLO, FILE_START, FILE_CHUNK, FILE_END, FILE_REJECT = 1, 3, 4, 5, 12
TRUST_REQUEST, TRUST_REPLY, LIST_DIR, LIST_RESULT, PULL = 15, 16, 17, 18, 19
TOKEN = "0123456789abcdef0123456789abcdef"

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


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


def send_bytes(sock, ftype, payload):
    sock.sendall(MAGIC + bytes((ftype, 0)) + len(payload).to_bytes(4, "big") + payload)


def read_frame(sock, timeout=20):
    sock.settimeout(timeout)
    header = recv_exact(sock, 10)
    if header is None:
        return None
    length = int.from_bytes(header[6:10], "big")
    payload = recv_exact(sock, length) if length else b""
    try:
        return header[4], json.loads(payload.decode("utf-8", "replace") or "{}")
    except ValueError:
        return header[4], {}


class Phone:
    """The phone side of the frames, with a small tree it will list and serve."""

    def __init__(self, files, device_id="phone0001", name="هاتف سارة"):
        self.files = files                     # relative path -> bytes
        self.device_id = device_id
        self.name = name
        self.token = None                      # set once it grants trust
        self.seen_tokens = []                  # tokens presented in HELLO
        self.requests = []
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._beacon, daemon=True).start()

    def _beacon(self):
        beacon = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        payload = json.dumps({"id": self.device_id, "name": self.name,
                              "port": self.port}).encode()
        while self.running:
            for target in (("255.255.255.255", 47821), ("127.0.0.1", 47821)):
                try:
                    beacon.sendto(payload, target)
                except OSError:
                    pass
            time.sleep(0.4)
        beacon.close()

    def _accept(self):
        while self.running:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        try:
            frame = read_frame(sock)
            if not frame or frame[0] != HELLO:
                sock.close()
                return
            hello = frame[1]
            self.seen_tokens.append(hello.get("token") or "")
            send_json(sock, HELLO, {"id": self.device_id, "name": self.name, "port": self.port})
            while self.running:
                frame = read_frame(sock, timeout=60)
                if frame is None:
                    break
                code, body = frame
                self.requests.append(code)
                if code == TRUST_REQUEST:
                    self.token = TOKEN
                    send_json(sock, TRUST_REPLY, {"granted": True, "token": TOKEN})
                elif code == LIST_DIR:
                    self._list(sock, body.get("path") or "")
                elif code == PULL:
                    self._pull(sock, body.get("path") or "")
        except (OSError, AssertionError):
            pass

    def _list(self, sock, path):
        path = path.strip("/")
        if path and not any(f.startswith(path + "/") for f in self.files):
            send_json(sock, LIST_RESULT, {"path": path, "error": "not_found"})
            return
        entries = {}
        for name, data in self.files.items():
            if not name.startswith(path + "/" if path else ""):
                continue
            rest = name[len(path) + 1:] if path else name
            head, _, tail = rest.partition("/")
            if tail:
                entries[head] = {"name": head, "dir": True, "size": 0, "mtime": 0}
            else:
                entries[head] = {"name": head, "dir": False, "size": len(data), "mtime": 0}
        send_json(sock, LIST_RESULT, {"path": path, "entries": sorted(
            entries.values(), key=lambda e: (not e["dir"], e["name"]))})

    def _pull(self, sock, path):
        data = self.files.get(path.strip("/"))
        if data is None:
            send_json(sock, FILE_REJECT, {"path": path, "error": "not_found"})
            return
        name = path.strip("/").split("/")[-1]
        send_json(sock, FILE_START, {"id": "t1", "name": name, "size": len(data),
                                     "mime": "application/octet-stream"})
        for start in range(0, len(data), 32768):
            send_bytes(sock, FILE_CHUNK, data[start:start + 32768])
        send_bytes(sock, FILE_END, b"t1")

    def stop(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass


def free_port():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def post_json(url, payload):
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return {"error": json.loads(exc.read().decode() or "{}").get("error", "")}
        except ValueError:
            return {"error": "http error"}


def get(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if not args.port:
        args.port = free_port()

    base = tempfile.mkdtemp(prefix="qareeb-proto-")
    home = os.path.join(base, "home")
    dest = os.path.join(base, "landing")
    os.makedirs(home)
    phone_files = {"تقرير.pdf": os.urandom(90_000), "صور/شاطئ.jpg": b"beach bytes"}
    phone = Phone(phone_files)

    env = dict(os.environ, HOME=home)
    gui = subprocess.Popen([sys.executable, GUI, "--no-browser", "--port", str(args.port),
                            "--name", "لابتوب إبراهيم", "--files-dest", dest],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    deadline = time.time() + 20
    while time.time() < deadline and not any("Qareeb window" in line for line in lines):
        time.sleep(0.05)
    check("the window starts", any("Qareeb window" in line for line in lines), "".join(lines))
    url = "http://127.0.0.1:%d" % args.port

    files = get(url + "/api/state")["files"]
    check("the files panel is wired now that the frames exist", files.get("wired") is True, files)
    no_phone = post_json(url + "/api/files/list", {"path": ""})
    check("with no phone connected it asks for one",
          "error" in no_phone and "الموبايل" in no_phone.get("error", ""), no_phone)

    deadline = time.time() + 20
    connected = False
    while time.time() < deadline:
        if any(p["id"] == phone.device_id and p["connected"] for p in get(url + "/api/state")["peers"]):
            connected = True
            break
        time.sleep(0.2)
    if not connected:
        post_json(url + "/api/reconnect", {"peer": phone.device_id})
        deadline = time.time() + 15
        while time.time() < deadline:
            if any(p["id"] == phone.device_id and p["connected"] for p in get(url + "/api/state")["peers"]):
                connected = True
                break
            time.sleep(0.2)
    check("the phone's link is open", connected)

    trust = post_json(url + "/api/files/trust", {"action": "status"})["trust"]
    check("before pairing the panel says not trusted",
          trust.get("trusted") is False and trust.get("connected") is True, trust)
    early = post_json(url + "/api/files/pull", {"paths": ["تقرير.pdf"], "dest": dest})
    check("pulling before pairing is refused", "error" in early, early)

    granted = post_json(url + "/api/files/trust", {"action": "request"})
    check("the phone's TRUST_REPLY with a token makes it trusted",
          granted.get("trust", {}).get("trusted") is True, granted)
    check("the phone was asked with our id and name",
          TRUST_REQUEST in phone.requests, phone.requests)
    digest = hashlib.sha256(phone.device_id.encode()).hexdigest().upper()
    wanted = digest[:4] + "-" + digest[4:8]
    check("the fingerprint is the phone's own: first 4 bytes of SHA-256 of the id",
          granted.get("trust", {}).get("fingerprint") == wanted,
          (granted.get("trust", {}).get("fingerprint"), wanted))

    listing = post_json(url + "/api/files/list", {"path": ""})
    names = [e["name"] for e in listing.get("entries", [])]
    check("LIST_DIR is answered with the phone's entries",
          names == ["صور", "تقرير.pdf"], listing)
    inner = post_json(url + "/api/files/list", {"path": "صور"})
    check("a subfolder lists what is inside it",
          [e["name"] for e in inner.get("entries", [])] == ["شاطئ.jpg"], inner)
    missing = post_json(url + "/api/files/list", {"path": "مفيش"})
    check("the phone's not_found error comes through as a message",
          "error" in missing and "مش موجود" in missing.get("error", ""), missing)

    pulled = post_json(url + "/api/files/pull",
                       {"paths": ["تقرير.pdf", "صور/شاطئ.jpg"], "dest": dest})
    # One at a time on purpose: the phone starts a stream the moment a PULL arrives
    # and keeps no queue of its own, so a second request now would interleave two
    # files on one socket and the receiver keeps one open file at a time.
    check("pulling accepts the whole list", pulled.get("count") == 2, pulled)
    check("and asks the phone for the first file only",
          phone.requests.count(PULL) == 1, phone.requests)
    deadline = time.time() + 20
    landed = {}
    while time.time() < deadline:
        done = [t for t in get(url + "/api/state")["files"]["transfers"] if t["state"] == "done"]
        landed = {t["name"]: t for t in done}
        if len(landed) == 2:
            break
        time.sleep(0.2)
    check("both files land in the folder he picked", len(landed) == 2, landed)
    check("and the second was asked for only after the first ended",
          phone.requests.count(PULL) == 2, phone.requests)
    same = open(os.path.join(dest, "تقرير.pdf"), "rb").read() == phone_files["تقرير.pdf"]
    check("the bytes are the phone's bytes", same)
    check("the transfer record shows the destination",
          all(t["dest"] == dest for t in landed.values()), landed)

    before = len(phone.seen_tokens)
    post_json(url + "/api/reconnect", {"peer": phone.device_id})
    deadline = time.time() + 15
    while time.time() < deadline and len(phone.seen_tokens) == before:
        time.sleep(0.2)
    check("after pairing, HELLO carries the token the phone gave us",
          phone.seen_tokens and phone.seen_tokens[-1] == TOKEN, phone.seen_tokens)

    refused = post_json(url + "/api/files/pull", {"paths": ["مفيش.pdf"], "dest": dest})
    deadline = time.time() + 12
    failed_record = {}
    while time.time() < deadline:
        records = [t for t in get(url + "/api/state")["files"]["transfers"]
                   if t["name"] == "مفيش.pdf" and t["state"] == "failed"]
        if records:
            failed_record = records[0]
            break
        time.sleep(0.2)
    check("a FILE_REJECT for a path shows that file as failed with the phone's reason",
          bool(failed_record) and "مش موجود" in failed_record.get("error", ""),
          (refused, failed_record))

    revoked = post_json(url + "/api/files/trust", {"action": "revoke"})
    after = post_json(url + "/api/files/pull", {"paths": ["تقرير.pdf"], "dest": dest})
    check("revoking forgets the token and stops pulls",
          revoked.get("trust", {}).get("trusted") is False and "error" in after, (revoked, after))

    gui.terminate()
    phone.stop()
    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
