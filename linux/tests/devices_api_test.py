#!/usr/bin/env python3
"""Devices API test: what the window asks about devices, and what it can change.

Starts the real GUI against a temporary HOME, so the registry it reads and
writes is a throwaway file. Nothing here needs a phone: the records are seeded
the way a phone that was seen yesterday would have left them.

Run:  python3 linux/tests/devices_api_test.py
"""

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


def load_bct():
    spec = importlib.util.spec_from_file_location("bct", os.path.join(HERE, "browser_call_test.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bct = load_bct()
base = tempfile.mkdtemp(prefix="qareeb-devices-api-")
home = os.path.join(base, "home")
os.makedirs(home)
config = os.path.join(home, ".config", "qareeb")
os.makedirs(config)
store = os.path.join(config, "devices.json")
now = time.time()
json.dump({"version": 1, "devices": [
    {"id": "dev-phone-1", "name": "Pixel 8", "kind": "phone", "ip": "192.168.1.20",
     "port": 45555, "rtt_ms": 11, "fingerprint": "08AC-CEDD", "trusted": True,
     "last_seen": now - 4000},
    {"id": "dev-phone-2", "name": "Redmi", "last_seen": now - 5},
]}, open(store, "w", encoding="utf-8"))

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=15) as response:
        return json.loads(response.read().decode())


def post(path, payload):
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


try:
    state = get("/api/state")
    devices = {row["id"]: row for row in state.get("devices", [])}
    check("the window is told about every device in the registry",
          set(devices) == {"dev-phone-1", "dev-phone-2"}, devices)
    check("a device not heard from for an hour is offline",
          devices["dev-phone-1"]["online"] is False)
    check("the registry keeps what the phone said",
          devices["dev-phone-1"]["fingerprint"] == "08AC-CEDD"
          and devices["dev-phone-1"]["trusted"] is True)

    status, body = post("/api/device", {"action": "rename", "id": "dev-phone-1",
                                        "name": "Ibrahim phone"})
    check("a device can be renamed from the window", status == 200 and body.get("ok") is True, body)
    renamed = {row["id"]: row for row in get("/api/state")["devices"]}
    check("the new name is what the window shows next",
          renamed["dev-phone-1"]["name"] == "Ibrahim phone")
    on_disk = {row["id"]: row for row in json.load(open(store, encoding="utf-8"))["devices"]}
    check("the new name is on disk, not only in memory",
          on_disk["dev-phone-1"]["name"] == "Ibrahim phone")

    status, body = post("/api/device", {"action": "remove", "id": "dev-phone-1"})
    check("a device can be forgotten", status == 200 and body.get("ok") is True, body)
    left = {row["id"]: row for row in get("/api/state")["devices"]}
    check("a forgotten device leaves the list", "dev-phone-1" not in left, left)
    check("and leaves the file",
          "dev-phone-1" not in [row["id"] for row in
                                json.load(open(store, encoding="utf-8"))["devices"]])

    status, body = post("/api/device", {"action": "rename", "id": "no-such-device", "name": "x"})
    check("renaming a device that is not there says so, and does not crash",
          status == 200 and body.get("error") == "unknown device", body)
    status, body = post("/api/device", {"action": "explode", "id": "dev-phone-2"})
    check("an unknown action is refused with 400", status == 400, (status, body))

    log_text = " | ".join(item.get("text", "") for item in get("/api/state")["log"])
    check("the log records the rename and the removal",
          "Ibrahim phone" in log_text and "Redmi" not in log_text)
finally:
    gui.terminate()
    try:
        gui.wait(timeout=5)
    except subprocess.TimeoutExpired:
        gui.kill()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
