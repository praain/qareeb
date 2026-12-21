#!/usr/bin/env python3
"""Pinning test: the certificate approved at pairing is the only one allowed.

Real nodes, real TLS. One node pins the other's fingerprint the way the window
does when the user approves pairing, and then a different node with the same
device id and a different certificate tries to connect. The connection has to be
refused, from both directions, and the approved one has to keep working.

Run:  python3 linux/tests/pinning_test.py
"""

import importlib.machinery
import importlib.util
import os
import ssl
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

base = tempfile.mkdtemp(prefix="qareeb-pin-")
laptop_ident = secure.ensure_identity("laptop", os.path.join(base, "laptop.pem"),
                                      os.path.join(base, "laptop.key"))
phone_ident = secure.ensure_identity("phone", os.path.join(base, "phone.pem"),
                                     os.path.join(base, "phone.key"))
impostor_ident = secure.ensure_identity("impostor", os.path.join(base, "imp.pem"),
                                        os.path.join(base, "imp.key"))
check("three identities, all different",
      len({laptop_ident["fingerprint"], phone_ident["fingerprint"],
           impostor_ident["fingerprint"]}) == 3)


def make_node(name, identity, device_id=None, quiet=True):
    node = core.Client(device_id or ("id-" + name), name, os.path.join(base, "recv-" + name),
                       quiet=quiet)
    node.enable_tls(secure, identity)
    node.port = node.start_server(0)
    return node


# -- the approved device ----------------------------------------------------
phone = make_node("phone", phone_ident, device_id="id-phone")
laptop = make_node("laptop", laptop_ident)
time.sleep(0.3)

conn = laptop.connect({"host": "127.0.0.1", "port": phone.port, "id": "id-phone"})
check("the first connection works before anything is pinned", conn.tls is True)
seen = conn.peer_tls_seen
check("the certificate the phone presented was read", seen == phone_ident["fingerprint"],
      (seen, phone_ident["fingerprint"]))

# This is what the window does when the user approves pairing.
laptop.pinned["id-phone"] = seen
check("the approved fingerprint is remembered", laptop.pinned.get("id-phone") == seen)

again = laptop.connect({"host": "127.0.0.1", "port": phone.port, "id": "id-phone"})
check("the same device, same certificate, is still accepted",
      again.tls is True and again.peer_tls_seen == seen)

# -- the same device id, a different certificate ---------------------------
impostor = make_node("phone", impostor_ident, device_id="id-phone")
time.sleep(0.3)
refused = ""
try:
    laptop.connect({"host": "127.0.0.1", "port": impostor.port, "id": "id-phone"})
except (core.ProtocolError, OSError) as exc:
    refused = str(exc)
check("a different certificate for the same device is refused", bool(refused), refused)
check("and the reason names the pairing", "pairing" in refused.lower(), refused)

# -- the other direction: the phone pins the laptop ------------------------
phone.pinned["id-laptop"] = laptop_ident["fingerprint"]
impostor_laptop = make_node("laptop", impostor_ident, device_id="id-laptop")
time.sleep(0.3)
refused_other = ""
try:
    other_conn = impostor_laptop.connect({"host": "127.0.0.1", "port": phone.port,
                                          "id": "id-phone"})
    # The phone hangs up on it: the link dies instead of carrying a session with
    # a device whose certificate is not the one approved at pairing.
    deadline = time.time() + 3
    while time.time() < deadline and not other_conn.closed:
        try:
            other_conn.sock.settimeout(0.2)
            if other_conn.recv() is None:
                refused_other = "closed by the phone"
                break
        except OSError:
            refused_other = "closed by the phone"
            break
        time.sleep(0.05)
except (core.ProtocolError, OSError) as exc:
    refused_other = str(exc)
check("a laptop whose certificate is not the pinned one is dropped by the phone",
      bool(refused_other), refused_other)

# -- a device with no pin yet is not blocked ------------------------------
fresh = make_node("fresh", laptop_ident, device_id="id-fresh")
time.sleep(0.3)
laptop3 = make_node("laptop3", laptop_ident)
conn3 = laptop3.connect({"host": "127.0.0.1", "port": fresh.port, "id": "id-fresh"})
check("a device that was never paired still connects", conn3.tls is True)

for node in (phone, laptop, impostor, impostor_laptop, fresh, laptop3):
    try:
        node.close()
    except Exception:
        pass

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
