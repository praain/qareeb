#!/usr/bin/env python3
"""Administrative signatures test: which commands are signed, and what is refused.

The decision this proves: the commands that change a device or read its files
are signed with the pairing key, messages and calls are not, and while the other
side does not sign yet an unsigned command is accepted and recorded rather than
breaking the phone that is still on the old build. A wrongly signed command is
refused even then.

Two real nodes, real TLS, real frames. Every case is a fresh pair of nodes so
one case's counters cannot answer for another's.

Run:  python3 linux/tests/admin_sig_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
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


def load_module(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(LINUX, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = load_module("qareeb", "qareeb.py")
secure = load_module("qareeb_secure", "qareeb_secure.py")

base = tempfile.mkdtemp(prefix="qareeb-admin-sig-")
laptop_ident = secure.ensure_identity("laptop", os.path.join(base, "laptop.pem"),
                                      os.path.join(base, "laptop.key"))
phone_ident = secure.ensure_identity("phone", os.path.join(base, "phone.pem"),
                                     os.path.join(base, "phone.key"))

nodes = []


class Recorder(object):
    """Everything a node was told, so a check can wait for the one event it needs."""

    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def __call__(self, event):
        with self.lock:
            self.events.append(dict(event))

    def wait(self, kind, timeout=5.0, match=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                for event in self.events:
                    if event.get("kind") == kind and (match is None or match(event)):
                        return event
            time.sleep(0.02)
        return None

    def count(self, kind):
        with self.lock:
            return len([event for event in self.events if event.get("kind") == kind])


def make_pair(tag, require_sig=False, key=None):
    """A phone and a laptop that are connected, with a recorder on the phone."""
    phone = core.Client("id-phone-" + tag, "phone " + tag, os.path.join(base, "recv-" + tag),
                        quiet=True)
    phone.enable_tls(secure, phone_ident)
    phone.require_sig = bool(require_sig)
    recorder = Recorder()
    phone.listener = recorder
    phone.port = phone.start_server(0)
    laptop = core.Client("id-laptop-" + tag, "laptop " + tag, os.path.join(base, "out-" + tag),
                         quiet=True)
    laptop.enable_tls(secure, laptop_ident)
    laptop.port = laptop.start_server(0)
    nodes.extend([phone, laptop])
    time.sleep(0.25)
    conn = laptop.connect({"host": "127.0.0.1", "port": phone.port, "id": phone.my_id})
    if key:
        phone.set_pair_key(laptop.my_id, key)
        laptop.set_pair_key(phone.my_id, key)
    return phone, laptop, conn, recorder


# -- 1. unsigned, during the transition ------------------------------------
phone, laptop, conn, rec = make_pair("unsigned")
laptop.send_control(conn, core.TRUST_REPLY, {"granted": True, "token": "tok-1"})
got = rec.wait("trust-reply")
check("an unsigned administrative command is still acted on while the transition lasts",
      bool(got) and got.get("granted") is True, got)
check("and it is counted as unsigned", phone.sign_stats["unsigned"] == 1, phone.sign_stats)
check("and the device is named as unsigned", phone.admin_peers.get(laptop.my_id, {}).get("why")
      == "unsigned", phone.admin_peers)
check("the window is told the device is unsigned",
      bool(rec.wait("admin-sign", 2.0, lambda e: e.get("signed") is False)))

# -- 2. unsigned, with the signature required ------------------------------
phone2, laptop2, conn2, rec2 = make_pair("required", require_sig=True)
laptop2.send_control(conn2, core.TRUST_REPLY, {"granted": True, "token": "tok-2"})
refused = rec2.wait("admin-refused")
check("with the signature required, an unsigned command is refused", bool(refused), refused)
check("and it never reaches the window as a granted pairing",
      rec2.wait("trust-reply", 0.8) is None)
check("and the reason says why", "signature" in str((refused or {}).get("why")),
      (refused or {}).get("why"))
check("the refusal is counted", phone2.sign_stats["refused"] == 1, phone2.sign_stats)

# -- 3. signed, and signed on the way out without the caller doing anything --
key = secure.new_pair_key()
phone3, laptop3, conn3, rec3 = make_pair("signed", key=key)
laptop3.send_control(conn3, core.TRUST_REPLY, {"granted": True, "token": "tok-3"})
signed = rec3.wait("trust-reply")
check("a signed administrative command is acted on", bool(signed) and signed.get("granted") is True,
      signed)
check("the sender signed it without the caller touching the payload",
      phone3.sign_stats["signed"] == 1, phone3.sign_stats)
check("and the device is recorded as signed",
      phone3.admin_peers.get(laptop3.my_id, {}).get("signed") is True, phone3.admin_peers)

# -- 4. the same command with a tampered signature -------------------------
forged = dict(secure.sign(key, "TRUST_REPLY", {"granted": True, "token": "forged"}))
forged["sig"] = ("0" * 8) + forged["sig"][8:]
conn3.send(core.TRUST_REPLY, json.dumps(forged).encode("utf-8"))
bad = rec3.wait("admin-refused", 3.0, lambda e: e.get("frame") == "TRUST_REPLY")
check("a signature that does not check out is refused even during the transition",
      bool(bad), bad)
check("and it is not counted as a signed command", phone3.sign_stats["signed"] == 1,
      phone3.sign_stats)

# -- 5. a captured command sent a second time ------------------------------
phone5, laptop5, conn5, rec5 = make_pair("replay", key=key)
body = dict({"granted": True, "token": "tok-5"})
body.update(secure.sign(key, "TRUST_REPLY", {"granted": True, "token": "tok-5"}))
conn5.send(core.TRUST_REPLY, json.dumps(body).encode("utf-8"))
first = rec5.wait("trust-reply")
check("a signed command is accepted the first time", bool(first), first)
rec5.events.clear()
conn5.send(core.TRUST_REPLY, json.dumps(body).encode("utf-8"))
replay = rec5.wait("admin-refused", 3.0)
check("the same signed command a second time is refused", bool(replay), replay)
check("and the reason is a replay", "replay" in str((replay or {}).get("why")),
      (replay or {}).get("why"))

# -- 6. a signature made with the wrong key -------------------------------
phone6, laptop6, conn6, rec6 = make_pair("wrongkey", key=key)
other = dict({"granted": True, "token": "tok-6"})
other.update(secure.sign(secure.new_pair_key(), "TRUST_REPLY",
                         {"granted": True, "token": "tok-6"}))
conn6.send(core.TRUST_REPLY, json.dumps(other).encode("utf-8"))
wrong = rec6.wait("admin-refused", 3.0)
check("a command signed with a different key is refused", bool(wrong), wrong)
check("and the reason is the signature", "signature" in str((wrong or {}).get("why")),
      (wrong or {}).get("why"))

# -- 7. an old command replayed much later --------------------------------
phone7, laptop7, conn7, rec7 = make_pair("stale", key=key)
old_ts = int(time.time()) - 600
stale = dict({"granted": True, "token": "tok-7"})
stale.update(secure.sign(key, "TRUST_REPLY", {"granted": True, "token": "tok-7"}, ts=old_ts))
conn7.send(core.TRUST_REPLY, json.dumps(stale).encode("utf-8"))
late = rec7.wait("admin-refused", 3.0)
check("a signed command from ten minutes ago is refused", bool(late), late)
check("and the reason is the age", "stale" in str((late or {}).get("why")),
      (late or {}).get("why"))

# -- 8. messages are not administrative -----------------------------------
phone8, laptop8, conn8, rec8 = make_pair("text", key=key)
laptop8.send_text(conn8, "السلام عليكم")
msg = rec8.wait("text")
check("a message still arrives with a key set", bool(msg) and "السلام" in msg.get("text", ""), msg)
check("and it is not counted as an administrative command",
      phone8.sign_stats == {"signed": 0, "unsigned": 0, "refused": 0, "unchecked": 0},
      phone8.sign_stats)

# -- 9. writing a file to the phone is administrative ----------------------
phone9, laptop9, conn9, rec9 = make_pair("file-refused", require_sig=True)
payload = os.path.join(base, "note.txt")
with open(payload, "w", encoding="utf-8") as handle:
    handle.write("hello from the laptop\n")
laptop9.send_file(conn9, payload, "note.txt")
refused_file = rec9.wait("admin-refused", 5.0, lambda e: e.get("frame") == "FILE_START")
check("with the signature required, an unsigned file write is refused",
      bool(refused_file), refused_file)
landed = os.path.join(phone9.recv_dir, "note.txt")
check("and nothing was written on the phone", not os.path.exists(landed), landed)

phone10, laptop10, conn10, rec10 = make_pair("file-signed", key=key)
laptop10.send_file(conn10, payload, "note.txt")
started = rec10.wait("file-start", 5.0)
check("the same write with a key set goes through", bool(started), started)
landed10 = os.path.join(phone10.recv_dir, "note.txt")
deadline = time.time() + 5
while time.time() < deadline and not os.path.exists(landed10):
    time.sleep(0.05)
check("and the file really is on the phone's disk", os.path.exists(landed10), landed10)
check("the write counted as a signed administrative command",
      phone10.sign_stats["signed"] >= 1, phone10.sign_stats)

# -- 10. the picture the window reads -------------------------------------
picture = phone10.sign_state()
check("the signing picture names the device", laptop10.my_id in picture.get("peers", {}),
      picture.get("peers"))
check("and carries the counters", picture.get("stats", {}).get("signed", 0) >= 1, picture)

for node in nodes:
    try:
        node.close()
    except Exception:
        pass

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
