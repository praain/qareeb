#!/usr/bin/env python3
"""Resume test for docs/file-resume.md, the Linux half.

The spec has one rule that everything else hangs off: the offset declared in
FILE_START is the truth on disk, so the receiver cuts its partial to it before a
single byte is written. A lost RECEIPT, an old sender, an old receiver and a file
that changed all end in a full correct transfer; the only thing that can be lost
is the partial.

This drives the real core (`linux/qareeb.py`) in-process, with the phone written
from the frames themselves, and checks each case in the spec's test list.

Run:  python3 linux/tests/resume_test.py
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load_core():
    loader = importlib.machinery.SourceFileLoader("qareeb_core", os.path.join(LINUX, "qareeb.py"))
    spec = importlib.util.spec_from_loader("qareeb_core", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = load_core()

MAGIC = b"QRB1"


def send_json(sock, ftype, obj):
    payload = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sock.sendall(MAGIC + bytes((ftype, 0)) + len(payload).to_bytes(4, "big") + payload)


def send_bytes(sock, ftype, payload):
    sock.sendall(MAGIC + bytes((ftype, 0)) + len(payload).to_bytes(4, "big") + payload)


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def read_frame(sock, timeout=10.0):
    sock.settimeout(timeout)
    header = recv_exact(sock, 10)
    if header is None:
        return None
    length = int.from_bytes(header[6:10], "big")
    payload = recv_exact(sock, length) if length else b""
    return header[4], payload


def json_of(payload):
    try:
        return json.loads((payload or b"").decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}


class Laptop:
    """The receiving side: the real core client, in this process."""

    def __init__(self, folder):
        self.folder = folder
        self.events = []
        self.client = core.Client("laptop0001", "لابتوب إبراهيم", folder, quiet=True)
        self.client.listener = self.events.append
        self.port = self.client.start_server(0)

    def phone_session(self, device_id="phone0001", name="هاتف سارة"):
        """A phone connecting in, handshake done, ready to send frames."""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        send_json(sock, core.HELLO, {"id": device_id, "name": name, "port": 4444})
        frame = read_frame(sock)
        if not frame or frame[0] != core.HELLO:
            raise AssertionError("the laptop did not answer the handshake")
        return sock

    def wait_event(self, kind, seconds=10.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            for event in list(self.events):
                if event.get("kind") == kind:
                    return event
            time.sleep(0.02)
        return {}

    def close(self):
        self.client.running = False
        try:
            self.client.server.close()
        except OSError:
            pass


class PhoneSink:
    """The phone as the receiver of our file: records frames, optionally answers."""

    def __init__(self, answer=None):
        self.answer = answer                  # callable(meta) -> int or None
        self.frames = []
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("", 0))
        self.server.listen(2)
        self.port = self.server.getsockname()[1]
        self.sock = None
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self.running:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        frame = read_frame(sock, 10)
        if not frame or frame[0] != core.HELLO:
            return
        send_json(sock, core.HELLO, {"id": "phone0002", "name": "هاتف سارة", "port": 4445})
        self.sock = sock
        started = 0
        while self.running:
            frame = read_frame(sock, 30)
            if frame is None:
                return
            ftype, payload = frame
            self.frames.append((ftype, payload))
            if ftype == core.FILE_START and self.answer is not None:
                started += 1
                have = self.answer(json_of(payload))
                if have:
                    send_json(sock, core.RECEIPT, {"id": json_of(payload).get("id", ""), "have": have})

    def of(self, ftype):
        return [json_of(payload) for code, payload in self.frames if code == ftype]

    def chunks(self):
        return b"".join(payload for code, payload in self.frames if code == core.FILE_CHUNK)

    def close(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass


def part_of(folder, name):
    path = os.path.join(folder, name)
    return path, path + ".part", path + ".part.json"


def wait_for(predicate, seconds=8.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def send_file_in(sock, transfer_id, name, size, blob, start=0, mime="application/octet-stream",
                 have=None, chunk=32 * 1024):
    """One FILE_START and the rest of the stream, the way the phone sends it."""
    meta = {"id": transfer_id, "name": name, "size": size, "mime": mime}
    if have is not None:
        meta["have"] = have
    send_json(sock, core.FILE_START, meta)
    for offset in range(start, len(blob), chunk):
        send_bytes(sock, core.FILE_CHUNK, blob[offset:offset + chunk])
    send_bytes(sock, core.FILE_END, transfer_id.encode("utf-8"))


def main():
    base = tempfile.mkdtemp(prefix="qareeb-resume-")

    # ---- 1. a whole transfer, both sides new -----------------------------
    folder = os.path.join(base, "one")
    os.makedirs(folder)
    laptop = Laptop(folder)
    blob = os.urandom(150_000)
    sock = laptop.phone_session()
    send_file_in(sock, "r1", "تقرير.bin", len(blob), blob, have=0)
    event = laptop.wait_event("file")
    final = os.path.join(folder, "تقرير.bin")
    check("a whole file lands under its own name", bool(event) and event.get("path") == final, event)
    check("the bytes are the sender's bytes", os.path.exists(final) and open(final, "rb").read() == blob)
    check("nothing is left behind when the file completes",
          not os.path.exists(final + ".part") and not os.path.exists(final + ".part.json"))
    sock.close()
    laptop.close()

    # ---- 2. cut in the middle, then resume --------------------------------
    folder = os.path.join(base, "two")
    os.makedirs(folder)
    laptop = Laptop(folder)
    blob = os.urandom(200_000)
    name = "صورة-الرحلة.bin"
    final, part, state = part_of(folder, name)
    sock = laptop.phone_session()
    half = 96 * 1024
    send_json(sock, core.FILE_START, {"id": "r2", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream", "have": 0})
    send_bytes(sock, core.FILE_CHUNK, blob[:half])
    sock.close()                                   # the link drops mid-file
    check("a dropped transfer keeps its partial and its state",
          wait_for(lambda: os.path.exists(state) and os.path.getsize(part) == half, 5),
          (os.path.exists(part), os.path.exists(state)))
    kept = json_of(open(state, "rb").read()) if os.path.exists(state) else {}
    check("the state file names the file, the size and the transfer",
          kept.get("name") == name and kept.get("size") == len(blob) and kept.get("id") == "r2", kept)

    sock = laptop.phone_session()
    send_json(sock, core.FILE_START, {"id": "r2", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream", "have": 0})
    frame = read_frame(sock, 5)
    receipt = json_of(frame[1]) if frame else {}
    check("the receiver answers with what it really holds",
          bool(frame) and frame[0] == core.RECEIPT and receipt.get("id") == "r2"
          and receipt.get("have") == half, receipt)
    mine = receipt.get("have") or 0
    send_file_in(sock, "r2", name, len(blob), blob, start=mine, have=mine)
    event = laptop.wait_event("file")
    check("the resumed transfer finishes", bool(event), event)
    check("the resumed file is byte for byte the original",
          os.path.exists(final) and hashlib.sha256(open(final, "rb").read()).hexdigest()
          == hashlib.sha256(blob).hexdigest())
    check("the partial is gone after the resume completes",
          not os.path.exists(part) and not os.path.exists(state))
    sock.close()
    laptop.close()

    # ---- 3. a new session of the app resumes too (state on disk) ---------
    folder = os.path.join(base, "three")
    os.makedirs(folder)
    name = "فيديو.bin"
    blob = os.urandom(120_000)
    final, part, state = part_of(folder, name)
    first = Laptop(folder)
    sock = first.phone_session()
    send_json(sock, core.FILE_START, {"id": "r3", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream", "have": 0})
    send_bytes(sock, core.FILE_CHUNK, blob[:40_000])
    sock.close()
    wait_for(lambda: os.path.exists(state), 5)
    first.close()                                   # the app closes
    second = Laptop(folder)                         # and opens again
    sock = second.phone_session()
    send_json(sock, core.FILE_START, {"id": "r3", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream", "have": 0})
    frame = read_frame(sock, 5)
    receipt = json_of(frame[1]) if frame else {}
    check("the partial survives the app closing and reopening",
          receipt.get("have") == 40_000, receipt)
    send_file_in(sock, "r3", name, len(blob), blob, start=receipt.get("have") or 0,
                 have=receipt.get("have") or 0)
    check("the transfer completes after the restart",
          second.wait_event("file") and open(final, "rb").read() == blob)
    sock.close()
    second.close()

    # ---- 4. an old sender that knows nothing about have ------------------
    folder = os.path.join(base, "four")
    os.makedirs(folder)
    name = "قديم.bin"
    blob = os.urandom(90_000)
    final, part, state = part_of(folder, name)
    open(part, "wb").write(os.urandom(30_000))
    open(state, "w", encoding="utf-8").write(json.dumps(
        {"name": name, "size": len(blob), "bytes": 30_000, "id": "old1",
         "mime": "application/octet-stream", "updated": int(time.time())}))
    laptop = Laptop(folder)
    sock = laptop.phone_session()
    send_json(sock, core.FILE_START, {"id": "new1", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream"})   # no have at all
    for offset in range(0, len(blob), 32 * 1024):
        send_bytes(sock, core.FILE_CHUNK, blob[offset:offset + 32 * 1024])
    send_bytes(sock, core.FILE_END, b"new1")
    check("a sender without have still produces the right file",
          laptop.wait_event("file") and open(final, "rb").read() == blob)
    sock.close()
    laptop.close()

    # ---- 5. the file changed between the two attempts --------------------
    folder = os.path.join(base, "five")
    os.makedirs(folder)
    name = "متغيّر.bin"
    blob = os.urandom(70_000)
    final, part, state = part_of(folder, name)
    open(part, "wb").write(os.urandom(20_000))
    open(state, "w", encoding="utf-8").write(json.dumps(
        {"name": name, "size": 50_000, "bytes": 20_000, "id": "x1",
         "mime": "application/octet-stream", "updated": int(time.time())}))
    laptop = Laptop(folder)
    sock = laptop.phone_session()
    send_json(sock, core.FILE_START, {"id": "x2", "name": name, "size": len(blob),
                                      "mime": "application/octet-stream", "have": 0})
    sock.settimeout(1.2)
    try:
        frame = read_frame(sock, 1.2)
    except OSError:
        frame = None
    check("a different size is not matched, so nothing is offered to resume", frame is None, frame)
    for offset in range(0, len(blob), 32 * 1024):
        send_bytes(sock, core.FILE_CHUNK, blob[offset:offset + 32 * 1024])
    send_bytes(sock, core.FILE_END, b"x2")
    check("the changed file arrives whole", laptop.wait_event("file")
          and open(final, "rb").read() == blob)
    sock.close()
    laptop.close()

    # ---- 6. a declared offset past the partial, and past the size --------
    folder = os.path.join(base, "six")
    os.makedirs(folder)
    name = "مقطوع.bin"
    size = 100_000
    final, part, state = part_of(folder, name)
    keep = os.urandom(30_000)
    open(part, "wb").write(keep)
    open(state, "w", encoding="utf-8").write(json.dumps(
        {"name": name, "size": size, "bytes": len(keep), "id": "s1",
         "mime": "application/octet-stream", "updated": int(time.time())}))
    laptop = Laptop(folder)
    sock = laptop.phone_session()
    tail = os.urandom(20_000)
    # The sender says it starts at 30_005: five bytes it thinks we already have.
    send_json(sock, core.FILE_START, {"id": "s1", "name": name, "size": size,
                                      "mime": "application/octet-stream", "have": 30_005})
    send_bytes(sock, core.FILE_CHUNK, tail)
    send_bytes(sock, core.FILE_END, b"s1")
    event = laptop.wait_event("file-incomplete", 6)
    got = open(part, "rb").read() if os.path.exists(part) else b""
    check("an offset past the partial skips the stream and invents nothing",
          got == keep + tail[5:], (len(got), len(keep) + len(tail) - 5))
    check("a transfer that cannot reach the declared size stays a partial", bool(event), event)
    sock.close()

    # the same file, now declaring an offset past its own size
    send_json(laptop.phone_session(), core.FILE_START, {"id": "s1", "name": name,
                                                       "size": size,
                                                       "mime": "application/octet-stream",
                                                       "have": size + 50_000})
    time.sleep(0.4)
    laptop.close()

    # ---- 7. our own send: wait for a big file, do not wait for a small --
    folder = os.path.join(base, "seven")
    os.makedirs(folder)
    big = os.path.join(folder, "big.bin")
    open(big, "wb").write(os.urandom(5 * 1024 * 1024))
    sink = PhoneSink(answer=None)                   # an old phone: no RECEIPT
    client = core.Client("laptop0001", "لابتوب", folder, quiet=True)
    client.start_server(0)
    conn = client.connect({"id": "phone0002", "name": "هاتف سارة", "host": "127.0.0.1",
                           "port": sink.port})
    started = time.time()
    transfer, sent = client.send_file(conn, big)
    elapsed = time.time() - started
    size = os.path.getsize(big)
    # The sink reads on its own thread: wait until the last frame has landed.
    wait_for(lambda: len(sink.chunks()) >= size, 10)
    starts = sink.of(core.FILE_START)
    check("a big send waits for the other side before streaming",
          elapsed >= 1.4 and starts and starts[0].get("have") == 0, (round(elapsed, 2), starts))
    check("with no answer the whole file still goes over",
          sent == size and len(sink.chunks()) == size, (sent, len(sink.chunks()), size))
    check("the end frame carries the transfer id",
          sink.of(core.FILE_END) and transfer in [code for code in []]
          or sink.frames[-1][0] == core.FILE_END and sink.frames[-1][1].decode() == transfer,
          sink.frames[-1][0] if sink.frames else None)
    sink.close()

    # ---- 8. our own send, resumed after the phone's answer ---------------
    sink = PhoneSink(answer=lambda meta: 1_000_000)
    conn = client.connect({"id": "phone0002", "name": "هاتف سارة", "host": "127.0.0.1",
                           "port": sink.port})
    transfer, sent = client.send_file(conn, big)
    wait_for(lambda: len(sink.chunks()) >= size - 1_000_000, 10)
    starts = sink.of(core.FILE_START)
    check("the phone's answer comes back as an explicit second start",
          len(starts) == 2 and starts[1].get("have") == 1_000_000, starts)
    check("the stream starts where the phone said",
          sent == size - 1_000_000, (sent, size))
    check("both starts carry the same transfer id",
          len(starts) == 2 and starts[0].get("id") == starts[1].get("id") == transfer, starts)
    sink.close()
    client.running = False
    try:
        client.server.close()
    except OSError:
        pass

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
