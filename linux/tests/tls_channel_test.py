#!/usr/bin/env python3
"""TLS on the channel itself: HELLO in the clear, then the rest inside TLS.

Two real nodes in one process: one listening, one connecting. Both have their
own identity, both advertise "tls" in HELLO, so the client announces TLS_START
and the two wrap the same socket and keep talking with the same frames inside.

What is checked: the channel really is a TLS socket on both ends, the frames
still arrive after wrapping, a node without an identity keeps working in the
clear (an older build), and a node that requires TLS refuses a peer that cannot
do it.

Run:  python3 linux/tests/tls_channel_test.py
"""

import importlib.machinery
import importlib.util
import os
import socket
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

base = tempfile.mkdtemp(prefix="qareeb-tls-")
ident_a = secure.ensure_identity("laptop", os.path.join(base, "a.pem"), os.path.join(base, "a.key"))
ident_b = secure.ensure_identity("phone", os.path.join(base, "b.pem"), os.path.join(base, "b.key"))
check("two identities were made for the test",
      ident_a["created"] and ident_b["created"], (ident_a, ident_b))

recv_a = os.path.join(base, "recv-a")
recv_b = os.path.join(base, "recv-b")
os.makedirs(recv_a)
os.makedirs(recv_b)


def make_node(name, identity, tls=True, require=False):
    node = core.Client("id-" + name, name, os.path.join(base, "recv-" + name), quiet=True)
    if tls:
        node.enable_tls(secure, identity, require=require)
    node.port = node.start_server(0)
    return node


# -- both sides can do TLS --------------------------------------------------
phone = make_node("phone", ident_b)
laptop = make_node("laptop", ident_a)
got = []
phone.listener = lambda event: got.append(event)
time.sleep(0.3)

conn = laptop.connect({"host": "127.0.0.1", "port": phone.port, "id": "id-phone"})
check("the connecting side wrapped its socket in TLS", conn.tls is True, conn.tls)
check("and the socket really is an SSL socket", isinstance(conn.sock, ssl.SSLSocket),
      type(conn.sock))
check("the session is TLS 1.2 or newer", (conn.sock.version() or "") in ("TLSv1.2", "TLSv1.3"),
      conn.sock.version())
check("the other side's fingerprint came through HELLO and was checked",
      conn.peer_tls_fingerprint == ident_b["fingerprint"],
      (conn.peer_tls_fingerprint, ident_b["fingerprint"]))

deadline = time.time() + 5
server_conn = None
while time.time() < deadline and server_conn is None:
    with phone.lock:
        server_conn = next(iter(phone.conns.values()), None)
    time.sleep(0.05)
check("the listening side accepted the connection", server_conn is not None)
check("the accepting side wrapped its socket too",
      bool(server_conn) and server_conn.tls is True and isinstance(server_conn.sock, ssl.SSLSocket),
      getattr(server_conn, "tls", None))

# -- frames still travel ----------------------------------------------------
laptop.send_text(conn, "hello over tls")
deadline = time.time() + 5
message = None
while time.time() < deadline and message is None:
    message = next((event for event in got if event.get("kind") == "text"), None)
    time.sleep(0.05)
check("a message still arrives after the channel was wrapped",
      bool(message) and message.get("text") == "hello over tls", got[-3:])

# -- an old build, no identity: plain text, still working -------------------
plain = make_node("plain", ident_a, tls=False)
laptop2 = make_node("laptop2", ident_a)
time.sleep(0.2)
conn2 = laptop2.connect({"host": "127.0.0.1", "port": plain.port, "id": "id-plain"})
check("a peer that offers no TLS keeps a plain channel", conn2.tls is False, conn2.tls)
check("and it is not an SSL socket", not isinstance(conn2.sock, ssl.SSLSocket))

# -- a node that requires TLS refuses a peer that cannot --------------------
strict = make_node("strict", ident_a, require=True)
laptop3 = make_node("laptop3", ident_a, tls=False)
time.sleep(0.2)
refused = False
try:
    plain_conn = laptop3.connect({"host": "127.0.0.1", "port": strict.port, "id": "id-strict"})
    # The peer that requires encryption hangs up: the link dies instead of
    # carrying a plain conversation.
    deadline = time.time() + 3
    while time.time() < deadline and not plain_conn.closed:
        try:
            plain_conn.sock.settimeout(0.2)
            if plain_conn.recv() is None:
                break
        except OSError:
            break
        time.sleep(0.05)
    refused = plain_conn.closed or plain_conn.recv() is None
except (core.ProtocolError, OSError):
    refused = True
check("a node that requires encryption drops a peer that cannot do it", refused)

for node in (phone, laptop, plain, laptop2, strict, laptop3):
    try:
        node.close() if hasattr(node, "close") else None
    except Exception:
        pass

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
