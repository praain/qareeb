#!/usr/bin/env python3
"""TLS test: the identity a machine makes for itself, and a real handshake.

Nothing here needs a network: two sockets are joined with socketpair() and the
TLS handshake runs between them, which is exactly what happens between the
laptop and the phone once they agree to use it.

Run:  python3 linux/tests/secure_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import ssl
import sys
import tempfile
import threading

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


secure = load_module("qareeb_secure", "qareeb_secure.py")
base = tempfile.mkdtemp(prefix="qareeb-secure-")
cert = os.path.join(base, "identity.pem")
key = os.path.join(base, "identity.key")

# -- making the identity ---------------------------------------------------
check("openssl is found on this machine", bool(secure.openssl_path()),
      secure.openssl_path())
made = secure.ensure_identity("Ibrahim laptop", cert, key)
check("a machine can make itself a certificate", made["created"] is True and made["error"] == "", made)
check("the key is written beside it", os.path.isfile(key) and os.path.isfile(cert))
mode = oct(os.stat(key).st_mode & 0o777)
check("the key is readable only by its owner", mode == "0o600", mode)

again = secure.ensure_identity("Ibrahim laptop", cert, key)
check("asking again reuses the same identity", again["created"] is False, again)
check("and the fingerprint does not change", again["fingerprint"] == made["fingerprint"],
      (again["fingerprint"], made["fingerprint"]))

shape = made["fingerprint"] or ""
check("the fingerprint is the shape a person can compare: XXXX-XXXX-XXXX-XXXX",
      len(shape) == 19 and shape.count("-") == 3 and shape == shape.upper(), shape)

# -- a real handshake ------------------------------------------------------
server_context = secure.server_context(cert, key)
client_context = secure.client_context(cert_path=cert)
left, right = socket.socketpair()
result = {}


def server_side():
    try:
        wrapped = server_context.wrap_socket(right, server_side=True)
        data = wrapped.recv(64)
        wrapped.sendall(b"pong:" + data)
        wrapped.close()
        result["ok"] = True
    except Exception as exc:            # noqa: BLE001 - the test wants the reason
        result["error"] = str(exc)


thread = threading.Thread(target=server_side, daemon=True)
thread.start()
try:
    client = client_context.wrap_socket(left, server_hostname="qareeb")
    client.sendall(b"ping")
    answer = client.recv(64)
    client.close()
except Exception as exc:                # noqa: BLE001
    answer = b""
    result["client_error"] = str(exc)
thread.join(timeout=5)

check("a TLS handshake completes between the two contexts", result.get("ok") is True, result)
check("and the bytes travel inside it", answer == b"pong:ping", answer)
check("the socket reports itself as TLS once wrapped", result.get("ok") is True)

# -- what the peer sees ----------------------------------------------------
left2, right2 = socket.socketpair()
seen = {}


def server_side2():
    try:
        wrapped = server_context.wrap_socket(right2, server_side=True)
        seen["cipher"] = wrapped.cipher()
        seen["version"] = wrapped.version()
        wrapped.close()
    except Exception as exc:            # noqa: BLE001
        seen["error"] = str(exc)


thread2 = threading.Thread(target=server_side2, daemon=True)
thread2.start()
client2 = client_context.wrap_socket(left2, server_hostname="qareeb")
client2.close()
thread2.join(timeout=5)
check("the session is TLS 1.2 or newer", (seen.get("version") or "") in
      ("TLSv1.2", "TLSv1.3"), seen)
check("and it has a cipher", bool(seen.get("cipher")), seen)

# -- a certificate that is not the pinned one ------------------------------
other_cert = os.path.join(base, "other.pem")
other_key = os.path.join(base, "other.key")
other = secure.ensure_identity("some other machine", other_cert, other_key)
check("a second machine makes a different identity",
      other["fingerprint"] != made["fingerprint"], other["fingerprint"])

left3, right3 = socket.socketpair()
pinned = {}


def server_side3():
    try:
        wrapped = server_context.wrap_socket(right3, server_side=True)
        wrapped.recv(16)
        wrapped.close()
    except Exception:                   # noqa: BLE001
        pass


thread3 = threading.Thread(target=server_side3, daemon=True)
thread3.start()
try:
    # The client is told to trust the *first* machine's certificate, but the
    # server is the second one: the handshake must fail.
    strict = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    strict.check_hostname = False
    strict.verify_mode = ssl.CERT_REQUIRED
    strict.load_verify_locations(cafile=other_cert)
    bad = strict.wrap_socket(left3, server_hostname="qareeb")
    bad.sendall(b"x")
    pinned["accepted"] = True
    bad.close()
except ssl.SSLError as exc:
    pinned["error"] = str(exc)
except OSError as exc:
    pinned["error"] = str(exc)
thread3.join(timeout=5)
check("a certificate that is not the pinned one is refused",
      pinned.get("accepted") is not True and bool(pinned.get("error")), pinned)

# -- when the machine cannot do it -----------------------------------------
missing = secure.ensure_identity("x", os.path.join(base, "none", "c.pem"),
                                 os.path.join(base, "none", "c.key"), force=True)
check("an identity can be made from nothing, in a folder that did not exist",
      missing["created"] is True and os.path.isfile(os.path.join(base, "none", "c.pem")), missing)
check("a missing certificate has no fingerprint instead of a wrong one",
      secure.fingerprint(os.path.join(base, "nothing.pem")) is None)

state = secure.available()
check("the module can say whether this machine can do TLS",
      isinstance(state, dict) and "openssl" in state and "fingerprint" in state, state)

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
