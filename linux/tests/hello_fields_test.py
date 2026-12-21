#!/usr/bin/env python3
"""What a device says about itself, end to end.

Two real windows, two temporary homes. One sends a message to the other, which
is what makes them shake hands, and then the receiving side is asked what it
knows: the sender's app version, its type and its capabilities have to be in the
registry and in the device view the window draws.

Also checks the beacon side: a phone that is only heard (never connected) is
still described from its beacon, and a beacon count that restarts at 1 starts a
fresh loss window instead of reading as a huge loss.

Run:  python3 linux/tests/hello_fields_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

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

spec = importlib.util.spec_from_file_location("bct", os.path.join(HERE, "browser_call_test.py"))
bct = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bct)

# -- the beacon side, without a network ------------------------------------
disc = core.Discovery("me", "laptop", 5000, bind_port=0, quiet=True)
disc.seen("dev-phone", "Pixel 8", "192.168.1.30", 45555, "beacon", seq=1,
          app="qareeb 0.2.13", kind="phone", caps=["resume", "ftp"])
row = disc.snapshot()[0]
check("a beacon that says what it is describes the device",
      row["app"] == "qareeb 0.2.13" and row["type"] == "phone"
      and row["caps"] == ["resume", "ftp"], row)
disc.seen("dev-phone", "Pixel 8", "192.168.1.30", 45555, "beacon", seq=2)
row = disc.snapshot()[0]
check("a later beacon without those fields does not blank them",
      row["app"] == "qareeb 0.2.13" and row["type"] == "phone", row)

# A restart of the phone's app: the count starts again at 1.
for seq in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10):
    disc.seen("dev-phone", "Pixel 8", "192.168.1.30", 45555, "beacon", seq=seq)
before = disc.snapshot()[0]
check("a steady count is no loss", before["loss_pct"] == 0.0, before)
disc.seen("dev-phone", "Pixel 8", "192.168.1.30", 45555, "beacon", seq=1)
after = disc.snapshot()[0]
check("a count that goes backwards starts a fresh window",
      after["beacons"] == 1 and after["loss_pct"] is None, after)
for seq in (2, 3):
    disc.seen("dev-phone", "Pixel 8", "192.168.1.30", 45555, "beacon", seq=seq)
after = disc.snapshot()[0]
check("the fresh window measures from its own first frame",
      after["beacons"] == 3 and after["loss_pct"] == 0.0, after)

# -- two real windows ------------------------------------------------------
base = tempfile.mkdtemp(prefix="qareeb-hello-")
homes = {}
ports = {}
procs = []
for tag, name in (("a", "Laptop A"), ("b", "Phone B")):
    home = os.path.join(base, tag)
    os.makedirs(home)
    homes[tag] = home
    port = bct.free_port()
    ports[tag] = port
    procs.append(subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"),
                                   "--no-browser", "--port", str(port), "--name", name,
                                   "--ftp-port", "0"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  env=dict(os.environ, HOME=home)))
time.sleep(4.5)


def get(tag, path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (ports[tag], path), timeout=15) as r:
        return json.loads(r.read().decode())


def post(tag, path, payload):
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (ports[tag], path),
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


try:
    peers = get("a", "/api/state")["peers"]
    target = next((p for p in peers if p["name"] == "Phone B"), None)
    check("the second window shows up on the first", bool(target), peers)

    status, body = post("a", "/api/send", {"peer": target["id"], "text": "hello"})
    check("a message to it connects the two", status == 200, (status, body))
    time.sleep(1.5)

    sender_id = get("a", "/api/state")["id"]
    devices = {row["id"]: row for row in get("b", "/api/devices")["devices"]}
    sender = devices.get(sender_id)
    check("the receiver has a registry record for the sender", bool(sender), devices)
    check("the record carries the app version the sender announced",
          bool(sender) and sender.get("app", "").startswith("qareeb-gui"), sender)
    check("the record carries the type the sender announced",
          bool(sender) and sender.get("kind") == "desktop", sender)
    check("the record carries the capabilities the sender announced",
          bool(sender) and "resume" in (sender.get("caps") or []), sender)

    on_disk = json.load(open(os.path.join(homes["b"], ".config", "qareeb", "devices.json"),
                             encoding="utf-8"))
    stored = [row for row in on_disk["devices"] if row["id"] == sender_id]
    check("and it is written to the registry file, not only held in memory",
          bool(stored) and stored[0].get("kind") == "desktop", on_disk)

    view = get("b", "/api/state")["peers"]
    check("the window sees the sender as a device on the network", bool(view), view)
finally:
    for proc in procs:
        proc.terminate()
    for proc in procs:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
