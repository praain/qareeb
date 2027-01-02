#!/usr/bin/env python3
"""qareeb - the Qareeb (قريب) client for Linux desktops.

Speaks the same protocol as the Android app in this repository:

  * discovery   - the UDP beacon the app broadcasts on port 47821
                  ({"id": ..., "name": ..., "port": ...}) plus optional mDNS
                  lookup through avahi-browse when it is installed
  * transport   - the app's framed TCP protocol, version 1:
                  "QRB1" (4) | type (1) | flags (1) | length (4, big endian) | payload
  * frames      - HELLO, TEXT, FILE_START, FILE_CHUNK, FILE_END, FILE_REJECT,
                  CALL_INVITE, CALL_ACCEPT, CALL_DECLINE, CALL_END, CALL_SDP,
                  CALL_ICE

Only the Python 3 standard library is used, so there is nothing to compile and
nothing to install beyond python3 (which every Debian or Parrot install has).

  qareeb devices                 list the devices on the local network
  qareeb chat                    console: receive messages and files, send to a device
  qareeb serve                   headless: receive only
  qareeb send "text" --to NAME   send one message
  qareeb file ./photo.jpg --to NAME   send one file
"""

import argparse
import ftplib
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

VERSION = "0.2.0"
# What this build says it is, in HELLO and in the beacon, the same way the phone does.
APP_NAME = "qareeb-gui " + VERSION
CAPS = ("resume", "ftp", "files", "calls", "ice-restart", "transfer-queue", "tls")

# ---------------------------------------------------------------- wire format

MAGIC = b"QRB1"
HEADER_SIZE = 10
MAX_PAYLOAD = 1024 * 1024
CHUNK_SIZE = 32 * 1024
BEACON_PORT = 47821
SERVICE_TYPE = "_qareeb._tcp"

# A resumable transfer only pauses for the other side's RECEIPT on a big file.
# docs/file-resume.md is the shared spec; the offset travels inside FILE_START.
RESUME_WAIT_BYTES = 4 * 1024 * 1024
RESUME_WAIT_SECONDS = 1.5

HELLO = 1
TEXT = 2
FILE_START = 3
FILE_CHUNK = 4
FILE_END = 5
RECEIPT = 6
BYE = 7
CALL_INVITE = 8
CALL_ACCEPT = 9
CALL_DECLINE = 10
CALL_END = 11
FILE_REJECT = 12
CALL_SDP = 13
CALL_ICE = 14
TRUST_REQUEST = 15
TRUST_REPLY = 16
LIST_DIR = 17
LIST_RESULT = 18
PULL = 19
TLS_START = 20

# The frames that carry authority over the other device, or over its files.
# These are the ones a pairing key signs: a message and a call say something,
# these ones do something. Kept here, next to the numbers, so a new frame that
# changes state is added in one place instead of being remembered everywhere.
ADMIN_FRAMES = frozenset((TRUST_REQUEST, TRUST_REPLY, LIST_DIR, PULL, FILE_START))
# The fields a signature adds to an administrative payload.
SIGN_FIELDS = ("sig", "ts", "nonce")

FRAME_NAMES = {
    HELLO: "HELLO", TEXT: "TEXT", FILE_START: "FILE_START", FILE_CHUNK: "FILE_CHUNK",
    FILE_END: "FILE_END", RECEIPT: "RECEIPT", BYE: "BYE", CALL_INVITE: "CALL_INVITE",
    CALL_ACCEPT: "CALL_ACCEPT", CALL_DECLINE: "CALL_DECLINE", CALL_END: "CALL_END",
    FILE_REJECT: "FILE_REJECT", CALL_SDP: "CALL_SDP", CALL_ICE: "CALL_ICE",
    TRUST_REQUEST: "TRUST_REQUEST", TRUST_REPLY: "TRUST_REPLY", LIST_DIR: "LIST_DIR",
    LIST_RESULT: "LIST_RESULT", PULL: "PULL", TLS_START: "TLS_START",
}


def frame_name(code):
    return FRAME_NAMES.get(code, "type %d" % code)


def peer_cert_fingerprint(tls_sock):
    """The fingerprint of the certificate the other side presented, in our shape."""
    try:
        der = tls_sock.getpeercert(binary_form=True)
    except (AttributeError, ValueError):
        return ""
    if not der:
        return ""
    digest = hashlib.sha256(der).hexdigest().upper()
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4))


class ProtocolError(Exception):
    pass


def recv_exact(sock, n):
    """Read exactly n bytes, or return None when the peer closed the stream."""
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except (OSError, socket.timeout):
            return None
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


class Conn:
    """One TCP session with a peer, framed exactly like the app's FrameReader/FrameWriter."""

    def __init__(self, sock, host, port):
        self.sock = sock
        self.host = host
        self.port = port
        self.peer_id = ""
        self.peer_name = ""
        # What the device announced about itself in HELLO (0.2.11 sends app/type/caps).
        self.peer_app = ""
        self.peer_type = ""
        self.peer_caps = []
        # The fingerprint the other side pinned, and whether this socket is wrapped.
        self.peer_tls_fingerprint = ""
        self.peer_tls_seen = ""
        # The port the other side listens on, from its HELLO. Without it an inbound
        # session leaves no address to dial back, so the desktop could not reconnect
        # to a phone that had gone quiet.
        self.peer_port = 0
        self.tls = False
        self.wlock = threading.Lock()
        self.closed = False
        self.connected_at = time.time()
        self.last_rx = None
        self.rtt_ms = 0
        # Whether the last administrative frame from this device carried a
        # signature that checked out (None: none arrived yet).
        self.admin_signed = None
        # Set by the client: signs the frames that carry authority.
        self.signer = None
        # The receiver's answer to a resume offer: {transfer id: bytes on disk}.
        self.receipts = {}
        self.receipt_cond = threading.Condition()

    def note_receipt(self, transfer_id, have):
        with self.receipt_cond:
            self.receipts[str(transfer_id)] = int(have)
            self.receipt_cond.notify_all()

    def wait_receipt(self, transfer_id, timeout=RESUME_WAIT_SECONDS):
        """Wait for the receiver's RECEIPT for this transfer; None if it never comes."""
        deadline = time.time() + max(0.0, timeout)
        with self.receipt_cond:
            while True:
                if str(transfer_id) in self.receipts:
                    return self.receipts.pop(str(transfer_id))
                left = deadline - time.time()
                if left <= 0:
                    return None
                self.receipt_cond.wait(left)

    def send(self, ftype, payload=b""):
        if len(payload) > MAX_PAYLOAD:
            raise ProtocolError("payload of %d bytes is over the 1 MB frame limit" % len(payload))
        header = MAGIC + bytes((ftype & 0xFF, 0)) + len(payload).to_bytes(4, "big")
        with self.wlock:
            self.sock.sendall(header + payload)

    def send_json(self, ftype, obj):
        if self.signer is not None and ftype in ADMIN_FRAMES:
            obj = self.signer(ftype, obj)
        self.send(ftype, json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))

    def recv(self):
        header = recv_exact(self.sock, HEADER_SIZE)
        if header is None:
            return None
        if header[:4] != MAGIC:
            raise ProtocolError("not a Qareeb stream")
        ftype = header[4]
        length = int.from_bytes(header[6:10], "big")
        if length > MAX_PAYLOAD:
            raise ProtocolError("frame of %d bytes is over the 1 MB limit" % length)
        payload = recv_exact(self.sock, length) if length else b""
        if payload is None:
            return None
        return ftype, payload

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def handshake(conn, my_id, my_name, my_port, expect_id=None, token=None, caps=None,
              tls_fingerprint=""):
    """Same exchange as Lan.handshake(): both sides write HELLO, then read one.

    A paired device adds the token the phone gave it once; that token, not the
    device id, is what the phone accepts as permission. `tls_fingerprint` is what
    the other side pins when the channel is wrapped afterwards.
    """
    hello = {"id": my_id, "name": my_name, "port": my_port,
             "app": APP_NAME, "type": "desktop", "caps": list(caps or CAPS)}
    if tls_fingerprint:
        hello["tlsfp"] = tls_fingerprint
    if token:
        hello["token"] = token
    conn.send_json(HELLO, hello)
    frame = conn.recv()
    if frame is None:
        raise ProtocolError("the device closed the connection during the handshake")
    ftype, payload = frame
    if ftype != HELLO:
        raise ProtocolError("expected HELLO, got %s" % frame_name(ftype))
    try:
        hello = json.loads(payload.decode("utf-8", "replace") or "{}")
    except ValueError:
        raise ProtocolError("malformed HELLO")
    peer_id = str(hello.get("id") or "")
    if not peer_id:
        raise ProtocolError("HELLO without a device id")
    if expect_id and peer_id != expect_id:
        raise ProtocolError("a different device answered (%s)" % peer_id[:8])
    conn.peer_id = peer_id
    conn.peer_name = str(hello.get("name") or peer_id)
    # What the device says about itself, when it says anything: the phone sends
    # these in HELLO from 0.2.11 on, an older build sends none and nothing is made up.
    conn.peer_app = str(hello.get("app") or "")
    conn.peer_type = str(hello.get("type") or "")
    caps = hello.get("caps")
    conn.peer_caps = [str(item) for item in caps] if isinstance(caps, list) else []
    conn.peer_tls_fingerprint = str(hello.get("tlsfp") or "")
    try:
        conn.peer_port = int(hello.get("port") or 0)
    except (TypeError, ValueError):
        conn.peer_port = 0
    return conn


def safe_name(name):
    cleaned = re.sub(r"[\\/:*?\"<>|\s]+", "_", name or "").strip()
    return (cleaned or "file")[:60]


def local_name(name):
    """A name to write on this laptop, keeping the phone's name as it was.

    `safe_name` turns every space into an underscore, which is right for a name
    built from a path but wrong for a file arriving from the phone: a photo called
    "IMG 1.jpg" landed here as "IMG_1.jpg", and a folder called "صور العيد" as
    "صور_العيد". Spaces and Arabic letters are perfectly good on Linux; only the
    things that change which folder a name means are replaced.
    """
    cleaned = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", str(name or "")).strip()
    cleaned = cleaned.lstrip(".") or cleaned
    return (cleaned or "file")[:120]


def human(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024.0
    return "%.1f GB" % value


# ------------------------------------------------- resumable transfers
# docs/file-resume.md, the same spec the phone follows. No new frame type: the
# offset rides inside FILE_START and comes back inside RECEIPT (6), which both
# sides already know and older builds ignore. The rule that keeps this safe is
# that the offset declared in FILE_START is the truth on disk - the receiver cuts
# its partial to it before writing anything - so a lost RECEIPT costs the partial
# and never the file.
def part_paths(final_path):
    """The partial file and its state file, beside the name the file will take."""
    part = final_path + ".part"
    return part, part + ".json"


def read_part_state(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_part_state(path, data):
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
    except OSError:
        pass


def find_partial(folder, name, size):
    """An unfinished transfer of this same file already in this folder, if any.

    Returns the final path the partial belongs to, so a second attempt writes into
    the same name and resumes instead of starting a new one beside it.
    """
    try:
        entries = os.listdir(folder)
    except OSError:
        return None
    for entry in entries:
        if not entry.endswith(".part"):
            continue
        part = os.path.join(folder, entry)
        known = read_part_state(part + ".json")
        if known and known.get("name") == name and int(known.get("size") or -1) == int(size or 0):
            return part[:-len(".part")]
    return None


def free_path(path):
    """name.ext, then name (2).ext - a finished file is never overwritten."""
    if not os.path.exists(path):
        return path
    folder, base = os.path.split(path)
    stem, dot, suffix = base.rpartition(".")
    if not dot:
        stem, suffix = base, ""
    counter = 2
    while True:
        tail = ("%s (%d)" % (stem, counter)) + (("." + suffix) if suffix else "")
        candidate = os.path.join(folder, tail)
        if not os.path.exists(candidate):
            return candidate
        counter += 1


# ------------------------------------------------------------------- identity

CONFIG_DIR = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "qareeb", "config.json")


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except OSError as exc:
        warn("could not save the settings file %s (%s)" % (CONFIG_PATH, exc))


def default_name():
    host = socket.gethostname().split(".")[0].strip()
    return host or "linux"


def identity(args):
    """Stable device id plus the name the phone will show in its device list."""
    cfg = load_config()
    changed = False
    if not cfg.get("id"):
        cfg["id"] = uuid.uuid4().hex
        changed = True
    name = (getattr(args, "name", None) or cfg.get("name") or default_name()).strip()
    if name != cfg.get("name"):
        cfg["name"] = name
        changed = True
    if changed:
        save_config(cfg)
    return cfg["id"], name


def receive_dir(args):
    chosen = getattr(args, "dir", None) or load_config().get("receive_dir")
    if not chosen:
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        chosen = os.path.join(downloads if os.path.isdir(downloads) else os.path.expanduser("~"), "qareeb")
    return os.path.abspath(os.path.expanduser(chosen))


# ------------------------------------------------------------------ discovery

def parse_avahi(text):
    """Read `avahi-browse -rtp _qareeb._tcp` output into peer dicts."""
    peers = []
    for line in text.splitlines():
        if not line.startswith("="):
            continue
        parts = line.split(";")
        if len(parts) < 10:
            continue
        service_name, host_name, address, port_text = parts[3], parts[6], parts[7], parts[8]
        try:
            port = int(port_text)
        except ValueError:
            continue
        if not address or port <= 0:
            continue
        txt = ";".join(parts[9:])
        attrs = {}
        for match in re.finditer(r'"([^"]+)"="([^"]*)"', txt):
            attrs[match.group(1)] = match.group(2)
        for match in re.finditer(r'"([^"=]+)=([^"]*)"', txt):
            attrs.setdefault(match.group(1), match.group(2))
        device_id = attrs.get("id", "")
        if not device_id:
            continue
        peers.append({
            "id": device_id,
            "name": attrs.get("name") or service_name,
            "host": address,
            "port": port,
            "source": "mdns",
        })
    return peers


def browse_mdns(timeout=3.0):
    """Best-effort mDNS lookup. Needs avahi-utils; returns [] when it is missing."""
    exe = shutil.which("avahi-browse")
    if not exe:
        return []
    try:
        done = subprocess.run([exe, "-rtp", SERVICE_TYPE], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_avahi(done.stdout or "")


BEACON_INTERVAL = 3.0


def beacon_quality(peer, now=None):
    """How much of a device's beacon stream is missing.

    The phone numbers its beacons, so the hole between two numbers is exactly the
    frames that did not arrive. A build that sends no numbers is measured by the
    time between the first and last beacon instead, and the answer says it is an
    estimate rather than a count. Fewer than three beacons is not a measurement,
    so the loss stays None instead of being invented.
    """
    now = time.time() if now is None else now
    frames = int(peer.get("beacons") or 0)
    first_seq = int(peer.get("first_seq") or 0)
    last_seq = int(peer.get("last_seq") or 0)
    out = {"beacons": frames, "loss_pct": None, "loss_exact": False,
           "beacon_interval_s": BEACON_INTERVAL}
    if frames < 3:
        return out
    if first_seq and last_seq >= first_seq:
        expected = last_seq - first_seq + 1
        out["loss_exact"] = True
    else:
        span = max(0.0, now - float(peer.get("first_beacon") or now))
        expected = max(frames, int(round(span / BEACON_INTERVAL)) + 1)
    missing = max(0, expected - frames)
    out["loss_pct"] = round(100.0 * missing / expected, 1) if expected else None
    return out


class Discovery:
    """Keeps a live list of Qareeb devices seen on the local network."""

    def __init__(self, my_id, my_name, my_port, beacon_port=BEACON_PORT, bind_port=None,
                 quiet=False, ftp_port=0):
        self.my_id = my_id
        self.my_name = my_name
        self.my_port = my_port
        self.ftp_port = ftp_port
        self.beacon_port = beacon_port
        self.bind_port = beacon_port if bind_port is None else bind_port
        self.quiet = quiet
        self.peers = {}
        self.lock = threading.Lock()
        self.sock = None
        self.running = False
        self.seq = 0

    def start(self):
        if self.running:
            return
        self.running = True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.bind_port))
            self.sock = sock
        except OSError as exc:
            self.sock = None
            if not self.quiet:
                warn("cannot listen on UDP %d (%s); discovery is broadcast-only" % (self.bind_port, exc))
        threading.Thread(target=self._listen_loop, daemon=True).start()
        threading.Thread(target=self._broadcast_loop, daemon=True).start()

    def stop(self):
        self.running = False
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _listen_loop(self):
        sock = self.sock
        if sock is None:
            return
        while self.running:
            try:
                data, addr = sock.recvfrom(4096)
            except OSError:
                return
            try:
                beacon = json.loads(data.decode("utf-8", "replace"))
                device_id = str(beacon.get("id") or "")
                port = int(beacon.get("port") or 0)
            except (ValueError, AttributeError):
                continue
            if not device_id or port <= 0 or device_id == self.my_id:
                continue
            caps = beacon.get("caps")
            self.seen(device_id, str(beacon.get("name") or device_id), addr[0], port, "beacon",
                      ftp=int(beacon.get("ftp") or 0), seq=int(beacon.get("seq") or 0),
                      app=str(beacon.get("app") or ""),
                      kind=str(beacon.get("type") or ""),
                      caps=[str(item) for item in caps] if isinstance(caps, list) else None)

    def _broadcast_loop(self):
        sock = self.sock
        if sock is None:
            return
        while self.running:
            self.seq += 1
            beacon = {"id": self.my_id, "name": self.my_name, "port": self.my_port,
                      "seq": self.seq, "app": APP_NAME, "type": "desktop",
                      "caps": list(CAPS)}
            if self.ftp_port:
                beacon["ftp"] = self.ftp_port
            payload = json.dumps(beacon, ensure_ascii=False).encode("utf-8")
            try:
                sock.sendto(payload, ("255.255.255.255", self.beacon_port))
            except OSError:
                pass
            time.sleep(3.0)

    def seen(self, device_id, name, host, port, source, ftp=0, seq=0,
             app="", kind="", caps=None):
        """One beacon (or one connection) from a device, and what it says about the link.

        The phone broadcasts every three seconds and counts its frames. When the
        count arrives, the gap between the numbers is the loss: a beacon that
        never made it leaves a hole. A build that sends no count is measured by
        time instead, which is an estimate and is marked as one. The phone counts
        from 1 again every time the app restarts, so a number that goes backwards
        starts a fresh window instead of reading as a huge loss.
        """
        now = time.time()
        with self.lock:
            previous = self.peers.get(device_id) or {}
            frames = int(previous.get("beacons") or 0) + 1
            first_at = previous.get("first_beacon") or now
            first_seq = previous.get("first_seq") or 0
            last_seq = previous.get("last_seq") or 0
            if seq and last_seq and seq < last_seq:
                frames = 1
                first_at = now
                first_seq = seq
                last_seq = seq
            elif seq:
                first_seq = first_seq or seq
                last_seq = seq
            self.peers[device_id] = {
                "id": device_id,
                "name": name,
                "host": host,
                "port": port,
                "source": source,
                "ftp": ftp or previous.get("ftp", 0),
                "last_seen": now,
                "first_beacon": first_at,
                "beacons": frames,
                "first_seq": first_seq,
                "last_seq": last_seq,
                # What the device says it is, from 0.2.13 on. An older build says
                # nothing and the previous answer is kept rather than blanked.
                "app": app or previous.get("app", ""),
                "type": kind or previous.get("type", ""),
                "caps": list(caps) if caps else previous.get("caps", []),
            }

    def snapshot(self, max_age=12.0):
        now = time.time()
        with self.lock:
            fresh = []
            for peer in self.peers.values():
                if now - peer["last_seen"] > max_age:
                    continue
                row = dict(peer)
                row.update(beacon_quality(peer, now))
                fresh.append(row)
        return sorted(fresh, key=lambda p: p["name"].lower())

    def find(self, target, timeout=8.0):
        """Match a peer by name, id, id prefix, or ip[:port]."""
        target = (target or "").strip()
        if not target:
            raise LookupError("no device given")
        deadline = time.time() + timeout
        last_mdns = 0.0
        while True:
            for peer in self.snapshot():
                if peer_matches(peer, target):
                    return peer
            if time.time() >= last_mdns:
                last_mdns = time.time() + 60
                for peer in browse_mdns(2.0):
                    if peer["id"] != self.my_id:
                        self.seen(peer["id"], peer["name"], peer["host"], peer["port"], peer["source"])
            if time.time() > deadline:
                break
            time.sleep(0.4)
        raise LookupError('no device called "%s" answered in %d seconds' % (target, int(timeout)))


def peer_matches(peer, target):
    lowered = target.lower()
    if lowered in (peer["id"].lower(), peer["name"].lower()):
        return True
    if len(lowered) >= 4 and peer["id"].lower().startswith(lowered):
        return True
    if peer["host"] == target:
        return True
    if ":" in target:
        host, _, port = target.rpartition(":")
        if host == peer["host"] and port.isdigit() and int(port) == peer["port"]:
            return True
    return lowered in peer["name"].lower()


# -------------------------------------------------------------------- console

PRINT_LOCK = threading.Lock()
PROMPT = {"text": "", "active": False}


def clear_line():
    return "\r\033[K" if sys.stdout.isatty() else ""


def out_lock_print(line, keep_prompt=True):
    with PRINT_LOCK:
        sys.stdout.write(clear_line() + line + "\n")
        if keep_prompt and PROMPT["active"]:
            sys.stdout.write(PROMPT["text"])
        sys.stdout.flush()


def say(line):
    out_lock_print(line)


def warn(line):
    out_lock_print("! " + line)


def fail(line):
    out_lock_print("x " + line)


def set_prompt(text, active=True):
    with PRINT_LOCK:
        PROMPT["text"] = text
        PROMPT["active"] = active and sys.stdout.isatty()
        if PROMPT["active"]:
            sys.stdout.write(clear_line() + text)
            sys.stdout.flush()


# --------------------------------------------------------------------- client

class Client:
    """A Qareeb node: a TCP server the phone can connect to, plus outgoing sessions."""

    def __init__(self, my_id, my_name, recv_dir, max_file_mb=2048, quiet=False):
        self.my_id = my_id
        self.my_name = my_name
        self.recv_dir = recv_dir
        self.max_file_bytes = int(max_file_mb) * 1024 * 1024 if max_file_mb else 0
        self.quiet = quiet
        self.port = 0
        self.server = None
        self.conns = {}
        self.lock = threading.Lock()
        self.current = None
        self.running = True
        self.listener = None
        # The console has no audio, so it declines calls; the desktop window sets this
        # and answers the signalling itself.
        self.calls_enabled = False
        # Paired-device tokens, by phone device id: the phone gave us one and we
        # present it in HELLO from then on.
        self.tokens = {}
        # Where a pulled file should be written, when the desktop asked for one.
        self.file_sink = None
        # TLS: set by the window once it has an identity. When it is set, the two
        # sides wrap the channel after HELLO if both of them advertised "tls".
        self.secure = None
        self.identity = None
        self.require_tls = False
        # Fingerprints approved at pairing, by device id: the certificate a
        # device may present from now on. Anything else is refused.
        self.pinned = {}
        # Pairing keys, by device id: what that device's administrative commands
        # are signed with, and what ours are signed with.
        self.pair_keys = {}
        # Nonces already accepted, by device id, so a captured command cannot be
        # sent a second time.
        self.seen_nonces = {}
        # Off during the transition: an unsigned administrative command is acted
        # on and recorded. Turned on, it is refused.
        self.require_sig = False
        # Events the window could not take, and the last reason. A silent drop here is
        # what makes "the message never arrived" impossible to diagnose.
        self.event_errors = 0
        self.last_event_error = ""
        self.sign_stats = {"signed": 0, "unsigned": 0, "refused": 0, "unchecked": 0}
        self.admin_peers = {}

    # -- the secure channel -------------------------------------------------

    def enable_tls(self, secure_module, identity, require=False):
        """Give this node an identity; from now on it offers TLS in HELLO."""
        self.secure = secure_module
        self.identity = identity or {}
        self.require_tls = bool(require)

    def tls_caps(self):
        """What we announce. "tls" is only there when this node can actually do it."""
        caps = list(CAPS)
        if not (self.secure and (self.identity or {}).get("cert")):
            caps = [item for item in caps if item != "tls"]
        return caps

    def _wrap_client_tls(self, conn, peer_fingerprint=""):
        """Client side of STARTTLS: announce, then wrap, then check the fingerprint."""
        context = self.secure.client_context(cert_path=self.identity.get("cert"))
        conn.send(TLS_START, b"")
        wrapped = context.wrap_socket(conn.sock, server_hostname="qareeb")
        conn.sock = wrapped
        conn.tls = True
        seen = peer_cert_fingerprint(wrapped)
        conn.peer_tls_seen = seen
        if peer_fingerprint and seen and seen != peer_fingerprint:
            conn.close()
            raise ProtocolError("the certificate is not the one this device announced")
        pinned = self.pinned.get(conn.peer_id or "")
        if pinned and seen and seen != pinned:
            conn.close()
            raise ProtocolError("this device's certificate is not the one approved at pairing")
        return conn

    def _wrap_server_tls(self, conn):
        """Server side of STARTTLS: wait for the announcement, then wrap."""
        conn.sock.settimeout(5)
        frame = conn.recv()
        if frame is None or frame[0] != TLS_START:
            raise ProtocolError("expected TLS_START, got %s"
                                % (frame_name(frame[0]) if frame else "nothing"))
        conn.sock.settimeout(None)
        context = self.secure.server_context(self.identity.get("cert"), self.identity.get("key"))
        conn.sock = context.wrap_socket(conn.sock, server_side=True)
        conn.tls = True
        seen = peer_cert_fingerprint(conn.sock)
        conn.peer_tls_seen = seen
        pinned = self.pinned.get(conn.peer_id or "")
        if pinned and seen and seen != pinned:
            conn.close()
            raise ProtocolError("this device's certificate is not the one approved at pairing")
        return conn

    # -- signed administrative commands ------------------------------------

    def set_pair_key(self, peer_id, key):
        """Remember the key a device handed over when it was paired."""
        if peer_id and key:
            self.pair_keys[str(peer_id)] = str(key)
        return self.pair_keys.get(str(peer_id), "")

    def _signer(self, conn):
        """The function this connection uses to sign what it sends.

        Only the frames that carry authority are signed. A message or a call
        changes nothing on the other device, and signing every frame would put a
        hash in the middle of call signalling for no gain.
        """
        def sign(ftype, obj):
            if ftype not in ADMIN_FRAMES or self.secure is None:
                return obj
            key = self.pair_keys.get(conn.peer_id or "")
            if not key:
                return obj
            body = dict(obj or {})
            body.update(self.secure.sign(key, frame_name(ftype), obj or {}))
            return body
        return sign

    def check_admin(self, conn, ftype, body):
        """Whether one administrative frame may be acted on: (allowed, why).

        Three answers, not two. A correctly signed frame is acted on. A frame
        whose signature does not check out is refused even during the
        transition, because an unsigned command is merely older software while a
        wrongly signed one is a bug or an attempt. An unsigned frame is acted on
        only while this node is not requiring signatures, and either way it is
        counted and named on the device, so the window can say which device is
        still talking without one.
        """
        action = frame_name(ftype)
        peer = conn.peer_id or ""
        body = body or {}
        sig = str(body.get("sig") or "")
        nonce = str(body.get("nonce") or "")
        key = self.pair_keys.get(peer, "")
        record = self.admin_peers.setdefault(peer, {"signed": False, "why": "", "at": 0})
        now = int(time.time())

        was = (record.get("signed"), record.get("why"))

        def answer(ok, why, signed):
            record.update({"signed": signed, "why": why, "at": now})
            conn.admin_signed = signed
            # Only the changes are worth telling the window about: a device that
            # sends forty unsigned listings is one fact, not forty.
            if (signed, why) != was:
                self.notify({"kind": "admin-sign", "peer": peer, "name": conn.peer_name,
                             "frame": action, "signed": signed, "why": why,
                             "required": bool(self.require_sig)})
            return ok, why

        if self.secure is None:
            self.sign_stats["unchecked"] += 1
            return answer(True, "no signature support", False)
        if not sig:
            if self.require_sig:
                self.sign_stats["refused"] += 1
                return answer(False, "unsigned, and this node requires a signature", False)
            self.sign_stats["unsigned"] += 1
            return answer(True, "unsigned", False)
        if not key:
            # Nothing to check it against: this device was never paired with a key.
            if self.require_sig:
                self.sign_stats["refused"] += 1
                return answer(False, "signed, but there is no pairing key for it", False)
            self.sign_stats["unchecked"] += 1
            return answer(True, "no pairing key to check the signature with", False)
        clean = {name: value for name, value in body.items() if name not in SIGN_FIELDS}
        seen = self.seen_nonces.setdefault(peer, set())
        ok, why = self.secure.verify(key, action, clean, sig, body.get("ts"), nonce, seen)
        if ok:
            self.sign_stats["signed"] += 1
            return answer(True, "ok", True)
        self.sign_stats["refused"] += 1
        return answer(False, why, False)

    def sign_state(self):
        """What the window's device tab says about signatures."""
        return {"require_sig": bool(self.require_sig), "stats": dict(self.sign_stats),
                "peers": {peer: dict(record) for peer, record in self.admin_peers.items()},
                "keys": sorted(self.pair_keys)}

    def notify(self, event):
        """Hand an event to whoever is watching (the desktop window, the console)."""
        listener = self.listener
        if listener is not None:
            try:
                listener(event)
            except Exception as exc:
                # A message that the window fails to take used to disappear without a
                # trace - the socket had it, the chat list never showed it, and nothing
                # said why. Count it and say it out loud instead.
                self.event_errors += 1
                self.last_event_error = "%s: %s" % (event.get("kind"), exc)
                warn("the window could not take %s: %s" % (event.get("kind"), exc))

    # -- server ------------------------------------------------------------

    def start_server(self, port=0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.listen(8)
        self.server = sock
        self.port = sock.getsockname()[1]
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.port

    def _accept_loop(self):
        while self.running:
            try:
                sock, addr = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock, addr), daemon=True).start()

    def _serve(self, sock, addr):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn = Conn(sock, addr[0], addr[1])
        started = time.time()
        try:
            handshake(conn, self.my_id, self.my_name, self.port,
                      caps=self.tls_caps(),
                      tls_fingerprint=(self.identity or {}).get("fingerprint") or "")
            if self.secure and self.identity and "tls" in (conn.peer_caps or []):
                self._wrap_server_tls(conn)
            elif self.require_tls:
                raise ProtocolError("this device requires an encrypted channel")
        except ProtocolError as exc:
            if not self.quiet:
                warn("%s tried to connect but %s" % (addr[0], exc))
            conn.close()
            return
        conn.rtt_ms = max(1, int((time.time() - started) * 1000))
        self.register(conn)
        if not self.quiet:
            say("%s connected from %s" % (conn.peer_name, addr[0]))
        self.notify({"kind": "connected", "peer": conn.peer_id, "name": conn.peer_name})
        self._read_loop(conn)

    # -- sessions ----------------------------------------------------------

    def register(self, conn):
        conn.signer = self._signer(conn)
        with self.lock:
            previous = self.conns.get(conn.peer_id)
            self.conns[conn.peer_id] = conn
        if previous is not None and previous is not conn:
            previous.close()

    def connect(self, peer):
        sock = socket.create_connection((peer["host"], peer["port"]), timeout=5)
        sock.settimeout(None)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn = Conn(sock, peer["host"], peer["port"])
        started = time.time()
        handshake(conn, self.my_id, self.my_name, self.port,
                  expect_id=peer.get("id") or None,
                  token=self.tokens.get(peer.get("id") or ""),
                  caps=self.tls_caps(),
                  tls_fingerprint=(self.identity or {}).get("fingerprint") or "")
        if self.secure and self.identity and "tls" in (conn.peer_caps or []):
            self._wrap_client_tls(conn, conn.peer_tls_fingerprint)
        elif self.require_tls:
            conn.close()
            raise ProtocolError("this device requires an encrypted channel")
        conn.rtt_ms = max(1, int((time.time() - started) * 1000))
        self.register(conn)
        self.notify({"kind": "connected", "peer": conn.peer_id, "name": conn.peer_name})
        if not self.quiet:
            say("connected to %s (%s:%d)" % (conn.peer_name, peer["host"], peer["port"]))
        threading.Thread(target=self._read_loop, args=(conn,), daemon=True).start()
        return conn

    def by_target(self, target):
        with self.lock:
            conns = list(self.conns.values())
        if not target:
            live = [c for c in conns if not c.closed]
            return live[0] if len(live) == 1 else None
        for conn in conns:
            if peer_matches({"id": conn.peer_id, "name": conn.peer_name,
                             "host": conn.host, "port": conn.port}, target):
                return conn
        return None

    # -- incoming frames ---------------------------------------------------

    def _read_loop(self, conn):
        handle = None
        incoming_name = ""
        incoming_path = ""
        incoming_id = ""
        incoming_size = 0
        received = 0
        rejecting = False
        skip = 0
        part_state = {}
        part = ""
        declared = 0
        on_disk = 0
        same = False
        pending = False

        progress_at = [0.0]

        def report_progress():
            """Say how much has arrived, without drowning the window in events.

            A video pulled from the phone used to show 0% for a minute and then
            "done": the count only changed at the end, so the panel looked stuck.
            """
            now = time.time()
            if now - progress_at[0] < 0.25:
                return
            progress_at[0] = now
            self.notify({"kind": "file-progress", "peer": conn.peer_id,
                         "name": incoming_name, "received": received,
                         "size": incoming_size})

        def begin_stream():
            """Cut the partial to the declared offset at the first byte, not before.

            Cutting when FILE_START arrives would destroy the very partial the
            RECEIPT just offered: the sender probes with have 0, hears M, and only
            then declares have M. So the cut waits for the first chunk, or for
            FILE_END when there is nothing left to send.
            """
            nonlocal handle, skip, pending
            if not pending:
                return
            keep = min(declared, on_disk) if same else 0
            handle = open(part, "r+b" if os.path.exists(part) else "w+b")
            handle.truncate(keep)
            handle.seek(keep)
            skip = declared - keep
            pending = False
            part_state.update({"bytes": keep, "updated": int(time.time())})
            write_part_state(part + ".json", part_state)

        try:
            while True:
                frame = conn.recv()
                if frame is None:
                    break
                ftype, payload = frame
                conn.last_rx = time.time()
                if ftype in ADMIN_FRAMES:
                    try:
                        admin_body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        admin_body = {}
                    allowed, why = self.check_admin(conn, ftype, admin_body)
                    if not allowed:
                        if ftype == FILE_START:
                            # Chunks that follow a refused FILE_START land on
                            # nothing, which is what dropping them means.
                            rejecting = True
                        if not self.quiet:
                            warn("%s: %s refused (%s)"
                                 % (conn.peer_name, frame_name(ftype), why))
                        self.notify({"kind": "admin-refused", "peer": conn.peer_id,
                                     "name": conn.peer_name, "frame": frame_name(ftype),
                                     "why": why})
                        continue
                    if not self.quiet and why != "ok":
                        say("%s: %s %s" % (conn.peer_name, frame_name(ftype), why))
                if ftype == TEXT:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    text = str(body.get("text") or "")
                    # The phone stamps every message with an id (m1, m2, ...). It was
                    # being thrown away here, so a resend after a reconnect looked like
                    # a new message and the desktop could not say what it had received.
                    msg_id = str(body.get("id") or "")
                    say("[%s] %s%s" % (conn.peer_name, text, (" (%s)" % msg_id) if msg_id else ""))
                    self.notify({"kind": "text", "peer": conn.peer_id, "name": conn.peer_name,
                                 "id": msg_id,
                                 "text": text, "ts": int(body.get("ts") or time.time() * 1000)})
                elif ftype == FILE_START:
                    try:
                        meta = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        meta = {}
                    incoming_id = str(meta.get("id") or "")
                    incoming_name = str(meta.get("name") or "file")
                    incoming_size = int(meta.get("size") or 0)
                    incoming_mime = str(meta.get("mime") or "application/octet-stream")
                    # Where the sender says the stream starts. It is the truth on disk:
                    # the partial is cut to it before a single byte is written, so a
                    # lost RECEIPT costs the partial and never the file.
                    want = max(0, min(int(meta.get("have") or 0), incoming_size))
                    skip = 0
                    received = 0
                    rejecting = False
                    if self.max_file_bytes and incoming_size > self.max_file_bytes:
                        rejecting = True
                        conn.send_json(FILE_REJECT, {"id": incoming_id, "error": "too_large"})
                        warn("%s offered %s (%s), over the %s limit - rejected"
                             % (conn.peer_name, incoming_name, human(incoming_size),
                                human(self.max_file_bytes)))
                    else:
                        os.makedirs(self.recv_dir, exist_ok=True)
                        target = None
                        if self.file_sink is not None:
                            try:
                                target = self.file_sink(conn.peer_id, incoming_name, incoming_size)
                            except Exception:
                                target = None
                        incoming_path = target or os.path.join(self.recv_dir, safe_name(incoming_name))
                        if handle is not None:
                            handle.close()
                            handle = None
                        part, state = part_paths(incoming_path)
                        known = read_part_state(state)
                        on_disk = os.path.getsize(part) if os.path.exists(part) else 0
                        # The same file only when the id comes back, or when the name
                        # returns with the same size. Anything else starts from zero.
                        same = on_disk > 0 and (
                            (known.get("id") and str(known.get("id")) == incoming_id)
                            or (incoming_size > 0 and int(known.get("size") or -1) == incoming_size))
                        mine = min(incoming_size, on_disk) if same else 0
                        if mine > 0 and mine != want:
                            conn.send_json(RECEIPT, {"id": incoming_id, "have": mine})
                            say("%s is resuming %s at %s; this side has %s"
                                % (conn.peer_name, incoming_name, human(want), human(mine)))
                        declared = want
                        pending = True
                        skip = 0
                        part_state = {"name": incoming_name, "size": incoming_size,
                                      "bytes": min(want, on_disk) if same else 0,
                                      "id": incoming_id, "mime": incoming_mime,
                                      "updated": int(time.time())}
                        write_part_state(state, part_state)
                        say("%s is sending %s (%s)%s" % (
                            conn.peer_name, incoming_name, human(incoming_size),
                            (" from %s" % human(want)) if want else ""))
                        self.notify({"kind": "file-start", "peer": conn.peer_id,
                                     "name": incoming_name, "size": incoming_size,
                                     "have": want})
                elif ftype == FILE_CHUNK:
                    if pending:
                        begin_stream()
                    if handle is not None:
                        data = payload
                        if skip > 0:
                            drop = min(skip, len(data))
                            skip -= drop
                            data = data[drop:]
                        if data:
                            handle.write(data)
                            received += len(data)
                            report_progress()
                elif ftype == FILE_END:
                    if pending:
                        begin_stream()
                    if handle is not None:
                        handle.close()
                        handle = None
                        part, state = part_paths(incoming_path)
                        got = os.path.getsize(part) if os.path.exists(part) else 0
                        if got >= incoming_size:
                            final = free_path(incoming_path)
                            try:
                                os.replace(part, final)
                            except OSError as exc:
                                fail("could not finish %s (%s)" % (incoming_name, exc))
                                final = ""
                            try:
                                os.remove(state)
                            except OSError:
                                pass
                            if final:
                                say("saved %s from %s -> %s"
                                    % (incoming_name, conn.peer_name, final))
                                self.notify({"kind": "file", "peer": conn.peer_id,
                                             "name": incoming_name, "path": final, "size": got})
                        else:
                            part_state.update({"bytes": got, "updated": int(time.time())})
                            write_part_state(state, part_state)
                            warn("incomplete: %s kept at %s (%s of %s), the next attempt resumes it"
                                 % (incoming_name, part, human(got), human(incoming_size)))
                            self.notify({"kind": "file-incomplete", "peer": conn.peer_id,
                                         "name": incoming_name, "path": part,
                                         "size": incoming_size, "have": got})
                    if rejecting:
                        rejecting = False
                elif ftype == RECEIPT:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    receipt_id = str(body.get("id") or "")
                    have = int(body.get("have") or 0)
                    conn.note_receipt(receipt_id, have)
                    self.notify({"kind": "receipt", "peer": conn.peer_id,
                                 "id": receipt_id, "have": have})
                elif ftype == FILE_REJECT:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    fail("%s refused the file (id %s)" % (conn.peer_name, body.get("id", "")))
                    self.notify({"kind": "file-reject", "peer": conn.peer_id,
                                 "id": str(body.get("id") or ""),
                                 "path": str(body.get("path") or ""),
                                 "error": str(body.get("error") or "")})
                elif ftype == TRUST_REPLY:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    self.notify({"kind": "trust-reply", "peer": conn.peer_id,
                                 "granted": bool(body.get("granted")),
                                 "token": str(body.get("token") or "")})
                elif ftype == LIST_RESULT:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    self.notify({"kind": "list-result", "peer": conn.peer_id,
                                 "path": str(body.get("path") or ""),
                                 "entries": body.get("entries") or [],
                                 "error": str(body.get("error") or "")})
                elif ftype == CALL_INVITE:
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    if not self.calls_enabled:
                        conn.send_json(CALL_DECLINE, {})
                        say("%s is calling - declined, this console has no audio "
                            "(qareeb-gui answers calls)" % conn.peer_name)
                    else:
                        self.notify({"kind": "call-invite", "peer": conn.peer_id,
                                     "name": conn.peer_name,
                                     "video": bool(body.get("video"))})
                elif ftype == CALL_ACCEPT:
                    self.notify({"kind": "call-accepted", "peer": conn.peer_id,
                                 "name": conn.peer_name})
                elif ftype == CALL_DECLINE:
                    self.notify({"kind": "call-declined", "peer": conn.peer_id,
                                 "name": conn.peer_name})
                elif ftype == CALL_END:
                    self.notify({"kind": "call-ended", "peer": conn.peer_id,
                                 "name": conn.peer_name})
                elif ftype in (CALL_SDP, CALL_ICE):
                    try:
                        body = json.loads(payload.decode("utf-8", "replace") or "{}")
                    except ValueError:
                        body = {}
                    if ftype == CALL_SDP:
                        self.notify({"kind": "call-sdp", "peer": conn.peer_id,
                                     "name": conn.peer_name,
                                     "type": str(body.get("type") or "offer"),
                                     "sdp": str(body.get("sdp") or "")})
                    else:
                        self.notify({"kind": "call-ice", "peer": conn.peer_id,
                                     "name": conn.peer_name,
                                     "mid": str(body.get("mid") or ""),
                                     "index": int(body.get("index") or 0),
                                     "candidate": str(body.get("candidate") or "")})
                # HELLO and BYE need no action.
        except (ProtocolError, OSError) as exc:
            if not self.quiet:
                warn("connection with %s dropped (%s)" % (conn.peer_name, exc))
        finally:
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
                part, state = part_paths(incoming_path)
                got = os.path.getsize(part) if os.path.exists(part) else 0
                if got < incoming_size:
                    part_state.update({"bytes": got, "updated": int(time.time())})
                    write_part_state(state, part_state)
                    warn("incomplete file kept at %s (%s of %s), the next attempt resumes it"
                         % (part, human(got), human(incoming_size)))
            with self.lock:
                if self.conns.get(conn.peer_id) is conn:
                    del self.conns[conn.peer_id]
            conn.close()
            self.notify({"kind": "disconnected", "peer": conn.peer_id, "name": conn.peer_name})
            if not self.quiet:
                say("%s disconnected" % conn.peer_name)

    # -- outgoing ----------------------------------------------------------

    def send_text(self, conn, text, msg_id=None):
        conn.send_json(TEXT, {
            "id": msg_id or "m%d" % int(time.time() * 1000),
            "text": text,
            "ts": int(time.time() * 1000),
        })

    def send_control(self, conn, ftype, obj=None):
        """One signalling frame (call setup) on the session that is already open."""
        try:
            conn.send_json(ftype, obj or {})
            return True
        except (OSError, ProtocolError):
            return False

    def send_file(self, conn, path, display_name=None, resume=True):
        size = os.path.getsize(path)
        if self.max_file_bytes and size > self.max_file_bytes:
            raise ValueError("file is %s, over the %s limit" % (human(size), human(self.max_file_bytes)))
        transfer_id = "t" + uuid.uuid4().hex[:12]
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        name = display_name or os.path.basename(path)
        start = 0
        conn.send_json(FILE_START, {"id": transfer_id, "name": name, "size": size,
                                    "mime": mime, "have": 0})
        if resume and size > RESUME_WAIT_BYTES:
            # Only a big file is worth a pause: the other side answers with what it
            # really holds, and we say again, explicitly, where the stream starts.
            have = conn.wait_receipt(transfer_id, RESUME_WAIT_SECONDS)
            if have and 0 < have <= size:
                conn.send_json(FILE_START, {"id": transfer_id, "name": name, "size": size,
                                            "mime": mime, "have": have})
                start = have
                say("resuming %s at %s of %s" % (name, human(have), human(size)))
        sent = 0
        with open(path, "rb") as handle:
            handle.seek(start)
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                conn.send(FILE_CHUNK, chunk)
                sent += len(chunk)
        conn.send(FILE_END, transfer_id.encode("utf-8"))
        return transfer_id, sent


# ------------------------------------------------------------------------ ftp

FTP_PORT = 2221
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def local_ip():
    """The address the phone should use to reach this laptop."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


class FtpServer:
    """A small FTP server so the phone can browse and swap files with the laptop.

    Plain FTP, no TLS: anyone on the same network can read the traffic. It serves one
    folder (the received-files folder by default) and nothing above it.
    """

    def __init__(self, root, port=FTP_PORT, user=None, password=None, quiet=False):
        self.root = os.path.abspath(os.path.expanduser(root))
        os.makedirs(self.root, exist_ok=True)
        self.port = port
        self.user = user
        self.password = password
        self.quiet = quiet
        self.sock = None
        self.running = False

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", self.port))
        sock.listen(16)
        self.sock = sock
        self.port = sock.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.port

    def stop(self):
        self.running = False
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _accept_loop(self):
        while self.running:
            try:
                sock, addr = self.sock.accept()
            except OSError:
                return
            session = FtpSession(self, sock, addr)
            threading.Thread(target=session.run, daemon=True).start()


class FtpSession:
    def __init__(self, server, sock, addr):
        self.server = server
        self.sock = sock
        self.addr = addr
        self.reader = sock.makefile("rb")
        self.cwd = "/"
        self.logged_in = False
        self.user = ""
        self.passive = None
        self.active = None
        self.rest = 0
        self.rename_from = None
        self.binary = True

    # -- plumbing ----------------------------------------------------------

    def reply(self, text):
        try:
            self.sock.sendall((text + "\r\n").encode("utf-8"))
        except OSError:
            raise ConnectionError("gone")

    def run(self):
        try:
            self.reply("220 Qareeb FTP ready")
            while True:
                line = self.reader.readline(4096)
                if not line:
                    return
                command = line.decode("utf-8", "replace").strip("\r\n")
                if not command:
                    continue
                word, _, argument = command.partition(" ")
                word = word.upper()
                if (self.server.user and not self.logged_in
                        and word not in ("USER", "PASS", "QUIT", "FEAT", "SYST", "NOOP", "OPTS")):
                    self.reply("530 log in first")
                    continue
                handler = getattr(self, "do_" + word, None)
                if handler is None:
                    self.reply("502 %s is not supported here" % word)
                    continue
                if handler(argument.strip()) == "quit":
                    return
        except (ConnectionError, OSError):
            return
        finally:
            self._close_passive()
            try:
                self.reader.close()
                self.sock.close()
            except OSError:
                pass

    def _close_passive(self):
        if self.passive is not None:
            try:
                self.passive.close()
            except OSError:
                pass
            self.passive = None

    def _path(self, argument):
        """Turn a client path into a real path inside the served folder."""
        name = argument.replace("\\", "/").strip()
        if not name or name == "-":
            name = "."
        if not name.startswith("/"):
            name = self.cwd.rstrip("/") + "/" + name
        parts = []
        for piece in name.split("/"):
            if piece in ("", "."):
                continue
            if piece == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(piece)
        real = os.path.realpath(os.path.join(self.server.root, *parts))
        root = os.path.realpath(self.server.root).rstrip(os.sep) + os.sep
        if real != root.rstrip(os.sep) and not real.startswith(root):
            raise PermissionError("outside the shared folder")
        return real

    def _data_socket(self):
        if self.passive is not None:
            listener, self.passive = self.passive, None
            listener.settimeout(20)
            try:
                sock, _ = listener.accept()
            finally:
                try:
                    listener.close()
                except OSError:
                    pass
            return sock
        if self.active is not None:
            sock = socket.create_connection(self.active, timeout=20)
            self.active = None
            return sock
        raise ConnectionError("no data connection: use PASV first")

    def _send_listing(self, argument, names_only):
        words = [word for word in argument.split() if not word.startswith("-")]
        argument = " ".join(words)
        target = self._path(argument)
        lines = []
        if os.path.isdir(target):
            for entry in sorted(os.listdir(target)):
                full = os.path.join(target, entry)
                lines.append(entry if names_only else self._list_line(entry, full))
        elif os.path.exists(target):
            name = os.path.basename(target)
            lines.append(name if names_only else self._list_line(name, target))
        else:
            self.reply("550 %s: no such file or folder" % argument)
            return
        self.reply("150 here comes the listing")
        sock = self._data_socket()
        try:
            sock.sendall(("\r\n".join(lines) + ("\r\n" if lines else "")).encode("utf-8"))
        finally:
            sock.close()
        self.reply("226 listing sent")

    @staticmethod
    def _list_line(name, full):
        try:
            stat = os.stat(full)
        except OSError:
            return "-rw-r--r--    1 qareeb qareeb        0 Jan 01 00:00 " + name
        stamp = time.localtime(stat.st_mtime)
        if os.path.isdir(full):
            rights = "drwxr-xr-x"
        else:
            rights = "-rw-r--r--"
        return "%s    1 qareeb qareeb %8d %s %02d %02d:%02d %s" % (
            rights, stat.st_size, MONTHS[stamp.tm_mon - 1], stamp.tm_mday, stamp.tm_hour,
            stamp.tm_min, name)

    # -- commands ----------------------------------------------------------

    def do_USER(self, argument):
        self.user = argument
        self.reply("331 password please")

    def do_PASS(self, argument):
        server = self.server
        if server.user and (self.user != server.user or argument != (server.password or "")):
            self.reply("530 wrong user or password")
            return
        self.logged_in = True
        self.reply("230 logged in, folder is %s" % server.root)

    def do_ACCT(self, argument):
        self.reply("230 logged in")

    def do_SYST(self, argument):
        self.reply("215 UNIX Type: L8")

    def do_FEAT(self, argument):
        self.reply("211-Features:")
        for feature in ("UTF8", "SIZE", "MDTM", "REST STREAM", "EPSV", "PASV"):
            self.reply(" " + feature)
        self.reply("211 End")

    def do_OPTS(self, argument):
        self.reply("200 ok")

    def do_PWD(self, argument):
        self.reply('257 "%s" is the current folder' % self.cwd)

    do_XPWD = do_PWD

    def do_CWD(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.isdir(target):
            self.reply("550 %s: no such folder" % argument)
            return
        relative = os.path.relpath(target, self.server.root).replace(os.sep, "/")
        self.cwd = "/" if relative == "." else "/" + relative
        self.reply("250 now in %s" % self.cwd)

    do_XCWD = do_CWD

    def do_CDUP(self, argument):
        self.do_CWD("..")

    do_XCUP = do_CDUP

    def do_TYPE(self, argument):
        self.binary = argument[:1].upper() != "A"
        self.reply("200 type set to %s" % ("I" if self.binary else "A"))

    def do_MODE(self, argument):
        self.reply("200 mode S")

    def do_STRU(self, argument):
        self.reply("200 structure F")

    def do_PASV(self, argument):
        self._close_passive()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind((self.sock.getsockname()[0], 0))
        listener.listen(1)
        self.passive = listener
        port = listener.getsockname()[1]
        host = self.sock.getsockname()[0].replace(".", ",")
        self.reply("227 Entering Passive Mode (%s,%d,%d)" % (host, port // 256, port % 256))

    def do_EPSV(self, argument):
        self._close_passive()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind((self.sock.getsockname()[0], 0))
        listener.listen(1)
        self.passive = listener
        self.reply("229 Entering Extended Passive Mode (|||%d|)" % listener.getsockname()[1])

    def do_PORT(self, argument):
        pieces = argument.split(",")
        if len(pieces) != 6:
            self.reply("501 bad PORT")
            return
        try:
            host = ".".join(pieces[:4])
            port = int(pieces[4]) * 256 + int(pieces[5])
        except ValueError:
            self.reply("501 bad PORT")
            return
        if host != self.addr[0]:
            self.reply("501 active mode must come back to your own address")
            return
        self._close_passive()
        self.active = (host, port)
        self.reply("200 active mode set")

    def do_LIST(self, argument):
        self._send_listing(argument, names_only=False)

    def do_NLST(self, argument):
        self._send_listing(argument, names_only=True)

    def do_SIZE(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.isfile(target):
            self.reply("550 %s: no such file" % argument)
            return
        self.reply("213 %d" % os.path.getsize(target))

    def do_MDTM(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.exists(target):
            self.reply("550 %s: no such file" % argument)
            return
        self.reply("213 " + time.strftime("%Y%m%d%H%M%S", time.gmtime(os.path.getmtime(target))))

    def do_REST(self, argument):
        try:
            self.rest = int(argument)
        except ValueError:
            self.reply("501 bad offset")
            return
        self.reply("350 restarting at %d" % self.rest)

    def do_RETR(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.isfile(target):
            self.reply("550 %s: no such file" % argument)
            return
        size = os.path.getsize(target)
        self.reply("150 sending %s (%d bytes)" % (os.path.basename(target), size))
        sock = self._data_socket()
        sent = 0
        try:
            with open(target, "rb") as handle:
                handle.seek(self.rest)
                while True:
                    chunk = handle.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    sock.sendall(chunk)
                    sent += len(chunk)
        except OSError as exc:
            self.reply("426 transfer failed: %s" % exc)
            return
        finally:
            self.rest = 0
            sock.close()
        self.reply("226 sent %d bytes" % sent)

    def do_STOR(self, argument):
        self._receive(argument, append=False)

    def do_APPE(self, argument):
        self._receive(argument, append=True)

    def _receive(self, argument, append):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if os.path.isdir(target):
            self.reply("550 %s is a folder" % argument)
            return
        mode = "ab" if append else "wb"
        self.reply("150 ready to receive %s" % os.path.basename(target))
        sock = self._data_socket()
        got = 0
        try:
            with open(target, mode) as handle:
                if not append and self.rest:
                    handle.seek(self.rest)
                while True:
                    chunk = sock.recv(CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    got += len(chunk)
        except OSError as exc:
            self.reply("426 transfer failed: %s" % exc)
            return
        finally:
            self.rest = 0
            sock.close()
        if not self.server.quiet:
            say("ftp: received %s (%s)" % (os.path.basename(target), human(os.path.getsize(target))))
        self.reply("226 stored %d bytes" % got)

    def do_DELE(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.isfile(target):
            self.reply("550 %s: no such file" % argument)
            return
        os.remove(target)
        self.reply("250 deleted")

    def do_MKD(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as exc:
            self.reply("550 cannot create: %s" % exc)
            return
        self.reply('257 "%s" created' % argument)

    do_XMKD = do_MKD

    def do_RMD(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if target == self.server.root:
            self.reply("550 cannot remove the shared folder")
            return
        try:
            os.rmdir(target)
        except OSError as exc:
            self.reply("550 cannot remove: %s" % exc)
            return
        self.reply("250 removed")

    do_XRMD = do_RMD

    def do_RNFR(self, argument):
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        if not os.path.exists(target):
            self.reply("550 %s: no such file" % argument)
            return
        self.rename_from = target
        self.reply("350 ready for the new name")

    def do_RNTO(self, argument):
        if not self.rename_from:
            self.reply("503 send RNFR first")
            return
        try:
            target = self._path(argument)
        except PermissionError:
            self.reply("550 outside the shared folder")
            return
        try:
            os.replace(self.rename_from, target)
        except OSError as exc:
            self.reply("550 cannot rename: %s" % exc)
            return
        self.rename_from = None
        self.reply("250 renamed")

    def do_NOOP(self, argument):
        self.reply("200 ok")

    def do_ABOR(self, argument):
        self.reply("226 aborted")

    def do_QUIT(self, argument):
        self.reply("221 bye")
        return "quit"


def ftp_client():
    """UTF-8 names for Arabic file names, on every Python we support."""
    try:
        return ftplib.FTP(encoding="utf-8")
    except TypeError:
        return ftplib.FTP()


def parse_login(value):
    """--login qareeb:1234, or just the PIN: the phone's FTP user is always qareeb."""
    if not value:
        return None, None
    if ":" in value:
        user, _, password = value.partition(":")
        return user, password
    return "qareeb", value


def ftp_login(client, user=None, password=None):
    if user:
        client.login(user, password or "")
    else:
        client.login()


def ftp_upload(host, path, remote_name=None, port=FTP_PORT, timeout=30, user=None, password=None):
    """Send one file to a Qareeb FTP server (the phone's, usually)."""
    with ftp_client() as client:
        client.connect(host, port, timeout=timeout)
        ftp_login(client, user, password)
        with open(path, "rb") as handle:
            client.storbinary("STOR " + (remote_name or os.path.basename(path)), handle)
        return os.path.getsize(path)


def ftp_download(host, remote_path, target_dir, port=FTP_PORT, timeout=30, user=None, password=None):
    """Fetch one file from a Qareeb FTP server, never over an older file of that name.

    Two folders on the phone can hold a file with the same name - IMG_0001.jpg in
    Camera and another in Downloads - and a download used to open the target with
    "wb", so the second one silently destroyed the first. Now a file that is
    already there with the same byte count is the same file and is left alone,
    and one with a different size gets a numbered name beside it. Pulling twice
    is therefore harmless, and pulling two different files loses neither.
    """
    os.makedirs(target_dir, exist_ok=True)
    name = os.path.basename(remote_path.rstrip("/")) or "download"
    local = os.path.join(target_dir, name)
    with ftp_client() as client:
        client.connect(host, port, timeout=timeout)
        ftp_login(client, user, password)
        remote_size = None
        try:
            remote_size = client.size(remote_path)
        except ftplib.all_errors:
            remote_size = None
        if os.path.isfile(local):
            if remote_size is not None and os.path.getsize(local) == remote_size:
                return local
            local = free_path(local)
        with open(local, "wb") as handle:
            client.retrbinary("RETR " + remote_path, handle.write)
    return local


def parse_list_line(line):
    """One unix-style LIST line as {name, dir, size}, or None if it is not one.

    The first character is the type: `d` for a folder, `-` for a file. That
    character is the whole reason this function exists - without it a folder and
    a file with the same name look identical, and everything inside the folder is
    unreachable from here.
    """
    parts = (line or "").split(None, 8)
    if len(parts) < 9:
        return None
    perms = parts[0]
    if not perms or perms[0] not in "-dlbcps":
        return None
    name = parts[8]
    if " -> " in name:          # a link says where it points; the name is before it
        name = name.split(" -> ")[0]
    if name in (".", ".."):
        return None
    try:
        size = int(parts[4])
    except ValueError:
        size = 0
    return {"name": name, "dir": perms[0] == "d", "size": size}


def ftp_join(path, name):
    """A path on the phone built from a folder and one name, with no way out.

    The name goes to the phone exactly as the phone spelled it. It is *not*
    passed through `safe_name`: that one makes a name safe for a local disk, and
    using it here renames the file on the way over - "IMG 2.jpg" becomes
    "IMG_2.jpg" and the server answers 550 for a file that is right there. Only
    what would change which folder is meant is refused: an empty name, "." or
    "..", and anything carrying a separator of its own.
    """
    raw = str(name)
    if raw.strip() in (".", "..", "") or "/" in raw or "\\" in raw or "\x00" in raw:
        return ""
    folder = str(path or "").strip("/")
    if not folder:
        return raw
    parts = [part for part in folder.split("/") if part and part not in (".", "..")]
    return "/".join(parts + [raw])


def ftp_entries(host, path="", port=FTP_PORT, timeout=10, user=None, password=None):
    """What is in one folder on the phone: name, size, and whether it is a folder.

    The phone's FTP used to serve one flat folder, so a list of names was the
    whole truth. Since the Android side started serving the folders the owner
    picked, the top level holds folders - and a listing that cannot tell a folder
    from a file makes everything inside them unreachable. LIST carries the type;
    when a server answers LIST with nothing parseable, the names still come back
    (as files) rather than the list coming back empty.
    """
    lines = []
    try:
        with ftp_client() as client:
            client.connect(host, port, timeout=timeout)
            ftp_login(client, user, password)
            client.retrlines(("LIST " + path).strip(), lines.append)
    except ftplib.error_perm:
        lines = []
    entries = []
    for line in lines:
        parsed = parse_list_line(line)
        if parsed:
            entries.append(parsed)
    if entries:
        return entries
    with ftp_client() as client:
        client.connect(host, port, timeout=timeout)
        ftp_login(client, user, password)
        names = client.nlst(path or "")
    return [{"name": os.path.basename(name.rstrip("/")), "dir": False, "size": 0}
            for name in names if os.path.basename(name.rstrip("/")) not in ("", ".", "..")]


def ftp_list(host, port=FTP_PORT, timeout=10, user=None, password=None, path=""):
    """The names in one folder, for the command line."""
    return [entry["name"] for entry in
            ftp_entries(host, path, port=port, timeout=timeout, user=user, password=password)]


def ftp_hint(exc, window=False):
    """Say what to do when the phone wants its PIN.

    The advice has to match where it is read. The command line has `--login`; the
    window has a field in its settings, and telling a window user to add a flag
    is advice they cannot follow.
    """
    text = str(exc)
    if text.startswith("530") or "530" in text:
        if window:
            return ("سيرفر الـFTP على الموبايل عايز تسجيل دخول: اكتب الـPIN من إعدادات "
                    "التطبيق في الإعدادات ← FTP الموبايل ← PIN")
        return "%s  -- the phone's FTP wants its login: add --login qareeb:<PIN from the phone's settings>" % text
    return text


def ftp_open(host, port=FTP_PORT, timeout=3):
    """True when something answers FTP on that host and port."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(timeout)
    try:
        probe.connect((host, port))
        banner = probe.recv(64)
        return banner.startswith(b"220")
    except OSError:
        return False
    finally:
        probe.close()


# ------------------------------------------------------------------- commands

def peer_line(peer):
    ftp = ("ftp %d" % peer["ftp"]) if peer.get("ftp") else "-"
    return "%-24s %-10s %-15s %5d  %-9s %s" % (
        peer["name"][:24], peer["id"][:8], peer["host"], peer["port"], ftp, peer.get("source", "beacon"))


def print_peers(peers):
    if not peers:
        say("no other Qareeb device answered. On the phone: open Qareeb, stay on the devices screen, "
            "and make sure both are on the same Wi-Fi.")
        return
    say("%-24s %-10s %-15s %5s  %-9s %s" % ("NAME", "ID", "ADDRESS", "PORT", "FTP", "SEEN BY"))
    for peer in peers:
        say(peer_line(peer))


def cmd_devices(args):
    my_id, my_name = identity(args)
    discovery = Discovery(my_id, my_name, 0, args.beacon_port, args.beacon_bind, quiet=args.quiet)
    discovery.start()
    say("looking for Qareeb devices for %d seconds..." % args.timeout)
    deadline = time.time() + args.timeout
    for peer in browse_mdns(2.0):
        if peer["id"] != my_id:
            discovery.seen(peer["id"], peer["name"], peer["host"], peer["port"], peer["source"])
    while time.time() < deadline:
        time.sleep(0.4)
    discovery.stop()
    peers = discovery.snapshot(max_age=max(args.timeout, 12) + 2)
    print_peers(peers)
    return 0 if peers else 1


def resolve_peer(discovery, target, timeout):
    for peer in discovery.snapshot():
        if peer_matches(peer, target):
            return peer
    host, sep, port = target.rpartition(":")
    if sep and host and port.isdigit():
        return {"id": "", "name": target, "host": host, "port": int(port), "source": "direct"}
    return discovery.find(target, timeout=timeout)


def cmd_send(args):
    my_id, my_name = identity(args)
    client = Client(my_id, my_name, receive_dir(args), args.max_file_mb, quiet=args.quiet)
    discovery = Discovery(my_id, my_name, 0, args.beacon_port, args.beacon_bind, quiet=args.quiet)
    discovery.start()
    try:
        peer = resolve_peer(discovery, args.to, args.timeout)
        via = getattr(args, "via", "auto")
        path = os.path.expanduser(args.path) if getattr(args, "path", None) else None
        if path and not os.path.isfile(path):
            fail("no such file: %s" % path)
            return 2
        sent_file = False
        if path and via in ("auto", "ftp"):
            if ftp_open(peer["host"], args.ftp_port):
                try:
                    user, password = parse_login(args.login)
                    size = ftp_upload(peer["host"], path, port=args.ftp_port, user=user, password=password)
                    say("sent %s (%s) to %s over FTP" % (os.path.basename(path), human(size), peer["name"]))
                    sent_file = True
                except ftplib.all_errors as exc:
                    if via == "ftp":
                        fail("FTP failed: %s" % ftp_hint(exc))
                        return 1
                    warn("FTP did not work (%s); using the Qareeb link instead" % ftp_hint(exc))
            elif via == "ftp":
                fail("nothing answers FTP on %s:%d" % (peer["host"], args.ftp_port))
                return 1
        if args.text is not None or (path and not sent_file):
            conn = client.connect(peer)
            if args.text is not None:
                client.send_text(conn, args.text)
                say("sent to %s" % conn.peer_name)
            if path and not sent_file:
                transfer_id, sent = client.send_file(conn, path)
                say("sent %s (%s) to %s" % (os.path.basename(path), human(sent), conn.peer_name))
            time.sleep(0.4)
            conn.close()
        return 0
    finally:
        discovery.stop()


def cmd_ftp(args):
    root = os.path.abspath(os.path.expanduser(args.dir)) if args.dir else receive_dir(args)
    server = FtpServer(root, args.ftp_port, args.ftp_user, args.ftp_password, args.quiet)
    try:
        port = server.start()
    except OSError as exc:
        fail("cannot listen on port %d: %s" % (args.ftp_port, exc))
        return 1
    say("Qareeb FTP serving %s" % root)
    say("from the phone or any file manager: ftp://%s:%d/" % (local_ip(), port))
    if args.ftp_user:
        say("login: %s with the password you set" % args.ftp_user)
    else:
        say("login: anonymous, any password")
    say("plain FTP, not encrypted - use it on networks you trust. Ctrl-C to stop.")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    server.stop()
    return 0


def cmd_put(args):
    my_id, my_name = identity(args)
    path = os.path.expanduser(args.path)
    if not os.path.isfile(path):
        fail("no such file: %s" % path)
        return 2
    discovery = Discovery(my_id, my_name, 0, args.beacon_port, args.beacon_bind, quiet=args.quiet)
    discovery.start()
    try:
        peer = resolve_peer(discovery, args.to, args.timeout)
        user, password = parse_login(args.login)
        size = ftp_upload(peer["host"], path, args.name, port=args.ftp_port, user=user, password=password)
        say("sent %s (%s) to %s over FTP" % (os.path.basename(path), human(size), peer["name"]))
        return 0
    except ftplib.all_errors as exc:
        fail("FTP to %s:%d failed: %s" % (peer["host"], args.ftp_port, ftp_hint(exc)))
        return 1
    finally:
        discovery.stop()


def cmd_get(args):
    my_id, my_name = identity(args)
    target_dir = os.path.expanduser(args.out) if args.out else receive_dir(args)
    discovery = Discovery(my_id, my_name, 0, args.beacon_port, args.beacon_bind, quiet=args.quiet)
    discovery.start()
    try:
        peer = resolve_peer(discovery, args.to, args.timeout)
        user, password = parse_login(args.login)
        local = ftp_download(peer["host"], args.path, target_dir, port=args.ftp_port,
                             user=user, password=password)
        say("saved %s (%s) from %s" % (local, human(os.path.getsize(local)), peer["name"]))
        return 0
    except ftplib.all_errors as exc:
        fail("FTP from %s:%d failed: %s" % (peer["host"], args.ftp_port, ftp_hint(exc)))
        return 1
    finally:
        discovery.stop()


def cmd_ls(args):
    my_id, my_name = identity(args)
    discovery = Discovery(my_id, my_name, 0, args.beacon_port, args.beacon_bind, quiet=args.quiet)
    discovery.start()
    try:
        peer = resolve_peer(discovery, args.to, args.timeout)
        user, password = parse_login(args.login)
        names = ftp_list(peer["host"], port=args.ftp_port, user=user, password=password)
        say("%d file(s) in %s's folder:" % (len(names), peer["name"]))
        for name in names:
            say("  " + name)
        return 0
    except ftplib.all_errors as exc:
        fail("FTP to %s:%d failed: %s" % (peer["host"], args.ftp_port, exc))
        return 1
    finally:
        discovery.stop()


def node_banner(client, discovery, recv, ftp_port=0):
    say("Qareeb Linux client %s" % VERSION)
    say("this device: %s  (id %s)" % (client.my_name, client.my_id[:8]))
    say("listening on TCP %d, beacon on UDP %d" % (client.port, discovery.beacon_port))
    say("files land in %s" % recv)
    if ftp_port:
        say("FTP for files: ftp://%s:%d/  (anonymous, this folder)" % (local_ip(), ftp_port))
    else:
        say("FTP is off for this run")


def run_node(args, interactive):
    my_id, my_name = identity(args)
    recv = receive_dir(args)
    client = Client(my_id, my_name, recv, args.max_file_mb, quiet=args.quiet)
    port = client.start_server(args.port)
    ftp_port = 0
    ftp_server = None
    if not args.no_ftp:
        ftp_server = FtpServer(recv, args.ftp_port, args.ftp_user, args.ftp_password, args.quiet)
        try:
            ftp_port = ftp_server.start()
        except OSError as exc:
            warn("port %d is busy (%s), running without FTP" % (args.ftp_port, exc))
            ftp_server = None
    discovery = Discovery(my_id, my_name, port, args.beacon_port, args.beacon_bind,
                          quiet=args.quiet, ftp_port=ftp_port)
    discovery.start()
    node_banner(client, discovery, recv, ftp_port)
    if interactive:
        say("type /help for the commands, /quit to exit")
        say("waiting for the phone to appear; then: /to <name> and type a message")
        interactive_loop(client, discovery, args)
    else:
        say("receiving. Ctrl-C to stop.")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    client.running = False
    if ftp_server is not None:
        ftp_server.stop()
    discovery.stop()
    return 0


def current_prompt(client):
    conn = client.current
    if conn is not None and not conn.closed:
        return "qareeb[%s]> " % conn.peer_name
    return "qareeb> "


def interactive_loop(client, discovery, args):
    set_prompt(current_prompt(client), active=sys.stdin.isatty())
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            say("bye")
            return
        line = line.strip()
        if not line:
            set_prompt(current_prompt(client))
            continue
        try:
            if line in ("/quit", "/exit", "/q"):
                say("bye")
                return
            if line in ("/help", "/h", "?"):
                say("/devices          list the devices on the network")
                say("/to <name|ip:port> connect to a device")
                say("/file <path>      send a file to the connected device")
                say("/name <text>      change the name the phone sees")
                say("/quit             leave")
                say("anything else is sent as a message")
            elif line in ("/devices", "/d"):
                if not discovery.snapshot():
                    say("listening for devices (about 4 seconds)...")
                    deadline = time.time() + 4.0
                    while time.time() < deadline and not discovery.snapshot():
                        time.sleep(0.2)
                for peer in browse_mdns(2.0):
                    if peer["id"] != client.my_id:
                        discovery.seen(peer["id"], peer["name"], peer["host"], peer["port"],
                                       peer["source"], ftp=peer.get("ftp", 0))
                print_peers(discovery.snapshot())
            elif line.startswith("/to "):
                target = line[4:].strip()
                conn = client.by_target(target)
                if conn is None:
                    peer = resolve_peer(discovery, target, args.timeout)
                    conn = client.connect(peer)
                client.current = conn
                say("now talking to %s" % conn.peer_name)
            elif line.startswith("/file "):
                path = os.path.expanduser(line[6:].strip())
                conn = client.current
                if conn is None or conn.closed:
                    fail("connect to a device first: /to <name>")
                elif not os.path.isfile(path):
                    fail("no such file: %s" % path)
                else:
                    transfer_id, sent = client.send_file(conn, path)
                    say("sent %s (%s)" % (os.path.basename(path), human(sent)))
            elif line.startswith("/name "):
                client.my_name = line[6:].strip() or client.my_name
                discovery.my_name = client.my_name
                cfg = load_config()
                cfg["name"] = client.my_name
                save_config(cfg)
                say("this device now shows as %s" % client.my_name)
            else:
                conn = client.current
                if conn is None or conn.closed:
                    conn = client.by_target("")
                    client.current = conn
                if conn is None:
                    fail("no device connected yet: /devices then /to <name>")
                else:
                    client.send_text(conn, line)
                    say("me: %s" % line)
        except LookupError as exc:
            fail(str(exc))
        except ProtocolError as exc:
            fail(str(exc))
        except OSError as exc:
            fail("network error: %s" % exc)
        except ValueError as exc:
            fail(str(exc))
        set_prompt(current_prompt(client))


# ----------------------------------------------------------------------- main

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--name", help="the name the phone shows for this laptop")
    common.add_argument("--dir", help="folder for received files (default: ~/Downloads/qareeb)")
    common.add_argument("--max-file-mb", type=int, default=2048,
                        help="refuse files bigger than this (default: 2048)")
    common.add_argument("--beacon-port", type=int, default=BEACON_PORT,
                        help="UDP discovery port (default: %d)" % BEACON_PORT)
    common.add_argument("--beacon-bind", type=int, default=None,
                        help="bind the discovery socket to another port (0 = any free port)")
    common.add_argument("--ftp-port", type=int, default=FTP_PORT,
                        help="FTP port for file transfers (default: %d)" % FTP_PORT)
    common.add_argument("--login", default=None,
                        help="login for the phone's FTP: qareeb:PIN, or just the PIN")
    common.add_argument("--ftp-user", default=None, help="username for the FTP server this client runs")
    common.add_argument("--ftp-password", default=None, help="password for the FTP server this client runs")
    common.add_argument("--no-ftp", action="store_true", help="do not run an FTP server")
    common.add_argument("--quiet", action="store_true", help="only print messages and files")

    parser = argparse.ArgumentParser(
        prog="qareeb",
        description="Qareeb (قريب) for Linux: messages and files with the phone over the local network. "
                    "Files travel over FTP on port %d when the phone offers it, and over the app's own "
                    "protocol otherwise." % FTP_PORT)
    parser.add_argument("--version", action="version", version="qareeb " + VERSION)
    sub = parser.add_subparsers(dest="command")
    parser.epilog = "commands: devices, chat, serve, send, file, ftp, put, get, ls"

    devices = sub.add_parser("devices", parents=[common], help="list the devices on the network")
    devices.add_argument("--timeout", type=int, default=6, help="seconds to listen (default: 6)")
    devices.set_defaults(func=cmd_devices)

    chat = sub.add_parser("chat", parents=[common], help="console: receive and send")
    chat.add_argument("--port", type=int, default=0, help="TCP port to listen on (default: any)")
    chat.add_argument("--timeout", type=int, default=8, help="seconds to look for a device")
    chat.set_defaults(func=lambda args: run_node(args, True))

    serve = sub.add_parser("serve", parents=[common], help="headless: receive only")
    serve.add_argument("--port", type=int, default=0, help="TCP port to listen on (default: any)")
    serve.add_argument("--timeout", type=int, default=0, help="stop after this many seconds (0 = run)")
    serve.set_defaults(func=cmd_serve)

    send = sub.add_parser("send", parents=[common], help="send one message or file")
    send.add_argument("text", nargs="?", help="the message")
    send.add_argument("--to", required=True, help="device name, id, or ip:port")
    send.add_argument("--file", dest="path", help="also send this file")
    send.add_argument("--timeout", type=int, default=8, help="seconds to look for the device")
    send.add_argument("--via", choices=("auto", "ftp", "qareeb"), default="auto",
                      help="file route: auto tries FTP first (default), qareeb forces the app's protocol")
    send.set_defaults(func=cmd_send)

    upload = sub.add_parser("file", parents=[common], help="send one file")
    upload.add_argument("path", help="the file to send")
    upload.add_argument("--to", required=True, help="device name, id, or ip:port")
    upload.add_argument("--timeout", type=int, default=8, help="seconds to look for the device")
    upload.add_argument("--via", choices=("auto", "ftp", "qareeb"), default="auto",
                        help="file route: auto tries FTP first (default), qareeb forces the app's protocol")
    upload.set_defaults(func=cmd_send, text=None)

    ftp = sub.add_parser("ftp", parents=[common], help="serve a folder over FTP (port 2221)")
    ftp.set_defaults(func=cmd_ftp)

    put = sub.add_parser("put", parents=[common], help="upload a file to the phone over FTP")
    put.add_argument("path", help="the file to send")
    put.add_argument("--to", required=True, help="device name, id, or ip:port")
    put.add_argument("--as", dest="name", help="store it under this name on the phone")
    put.add_argument("--timeout", type=int, default=8, help="seconds to look for the device")
    put.set_defaults(func=cmd_put)

    get = sub.add_parser("get", parents=[common], help="download a file from the phone over FTP")
    get.add_argument("path", help="the file to fetch, as the phone names it")
    get.add_argument("--to", required=True, help="device name, id, or ip:port")
    get.add_argument("--out", help="folder to save into (default: the receive folder)")
    get.add_argument("--timeout", type=int, default=8, help="seconds to look for the device")
    get.set_defaults(func=cmd_get)

    ls = sub.add_parser("ls", parents=[common], help="list the files in the phone's FTP folder")
    ls.add_argument("--to", required=True, help="device name, id, or ip:port")
    ls.add_argument("--timeout", type=int, default=8, help="seconds to look for the device")
    ls.set_defaults(func=cmd_ls)

    return parser


def cmd_serve(args):
    if args.timeout:
        timer = threading.Timer(args.timeout, lambda: os._exit(0))
        timer.daemon = True
        timer.start()
    return run_node(args, False)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    if not hasattr(args, "text"):
        args.text = None
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        return 130
    except LookupError as exc:
        fail(str(exc))
        return 1
    except (ProtocolError, OSError) as exc:
        fail(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
