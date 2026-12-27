#!/usr/bin/env python3
"""A paired phone always has a session to send over.

A text sent from the phone failed on the phone itself, before anything reached the
desktop, because the phone only dials when a device is tapped: between taps it has
no open session, and `sendText` gives up. The desktop therefore keeps a session
with a paired phone and opens a new one when it drops.

This seeds a paired phone in the registry, starts the real window, and watches the
phone's side: it has to be dialled, dialled again after the session is cut, and a
text sent over that second session has to reach the window.

Run:  python3 linux/tests/keepalive_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = load("qareeb", os.path.join(LINUX, "qareeb.py"))
source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()

check("the desktop keeps a session with a paired phone",
      "def keepalive_once" in source and "threading.Thread(target=self._keepalive_loop" in source)
check("and only dials a device that was paired",
      'if not row.get("trusted"):' in source and "KEEPALIVE_FRESH" in source)
check("a dropped session is retried, not hammered",
      "KEEPALIVE_FIRST_GAP" in source and "KEEPALIVE_MAX_GAP" in source
      and 'slot["gap"] = min(KEEPALIVE_MAX_GAP' in source)
check("the port a phone listens on is kept from its HELLO",
      "conn.peer_port = int(hello.get(\"port\") or 0)" in open(
          os.path.join(LINUX, "qareeb.py"), encoding="utf-8").read())

base = tempfile.mkdtemp(prefix="qareeb-keep-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))

# The phone: a server the desktop can dial, and a record of what it saw.
phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
seen = []
phone.listener = lambda event: seen.append((time.time(), event.get("kind"), event.get("name")))
time.sleep(0.3)

# A paired phone in the registry, the way a device that was pinned once is stored.
with open(os.path.join(home, ".config", "qareeb", "devices.json"), "w", encoding="utf-8") as fh:
    json.dump({"version": 1, "devices": [{
        "id": "dev-phone", "name": "Pixel 8", "ip": "127.0.0.1", "port": phone.port,
        "trusted": True, "fingerprint": "AB12-CD34-EF56-7890",
        "first_seen": time.time() - 60, "last_seen": time.time(),
    }]}, fh)

def free_port():
    import socket
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    got = probe.getsockname()[1]
    probe.close()
    return got


gui_port = free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(gui_port), "--name", "Ibrahim laptop",
                        "--keepalive-tick", "1", "--keepalive-gap", "2"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
try:
    deadline = time.time() + 20
    while time.time() < deadline and not [e for e in seen if e[1] == "connected"]:
        time.sleep(0.3)
    first = [e for e in seen if e[1] == "connected"]
    check("the desktop opens a session with the paired phone on its own", bool(first), seen)
    check("and it is the desktop that dialled", first and first[0][2] == "Ibrahim laptop", first)

    # The session drops: the desktop has to open a new one without being asked.
    conn = list(phone.conns.values())[0]
    conn.close()
    phone.conns.clear()
    deadline = time.time() + 25
    while time.time() < deadline and len([e for e in seen if e[1] == "connected"]) < 2:
        time.sleep(0.3)
    again = [e for e in seen if e[1] == "connected"]
    check("it opens a new session after the old one drops", len(again) >= 2, again)

    # And that session carries a text: the phone sends the way it really does.
    session = list(phone.conns.values())[0]
    phone.send_text(session, "رسالة على الجلسة اللي الابتوب فتحها", msg_id="k1")

    def state():
        with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % gui_port, timeout=10) as r:
            return json.loads(r.read().decode())

    deadline = time.time() + 10
    got = []
    while time.time() < deadline and not got:
        got = [m for m in (state().get("chats") or {}).get("dev-phone", [])
               if m.get("kind") == "text" and m.get("id") == "k1"]
        time.sleep(0.3)
    check("a text sent over the session the desktop opened arrives", bool(got), got)
    check("the state says how many sessions it opened",
          state().get("keepalive", {}).get("dials", 0) >= 1, state().get("keepalive"))

    # It must not redial while the session is healthy.
    dials = state().get("keepalive", {}).get("dials", 0)
    time.sleep(6)
    check("it does not redial while the session is up",
          len([e for e in seen if e[1] == "connected"]) == len(again), seen)
    check("and the dial counter did not move", state().get("keepalive", {}).get("dials", 0) == dials,
          state().get("keepalive"))
finally:
    gui.terminate()
    phone.running = False
    try:
        phone.server.close()
    except OSError:
        pass

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
