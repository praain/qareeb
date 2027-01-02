#!/usr/bin/env python3
"""A big file pulled from the phone shows how far it has got, not 0% then done.

The count in the panel only changed when the file ended, so a video pulled over
Wi-Fi sat at "0 B / 90 MB · 0%" for the whole minute and then jumped to done. The
bytes were arriving the whole time; nothing said so.

This pulls a file big enough to take a moment, and watches the panel's own record
while it is still coming: it has to move past zero before the file ends.

Run:  python3 linux/tests/pull_progress_test.py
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
source = open(os.path.join(LINUX, "qareeb.py"), encoding="utf-8").read()
gui_source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()

check("the receiver reports how much has arrived",
      "def report_progress()" in source and '"kind": "file-progress"' in source)
check("and the window keeps the count up to date",
      'kind == "file-progress"' in gui_source and 'record["received"] = int(event.get("received")' in gui_source)

base = tempfile.mkdtemp(prefix="qareeb-progress-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))
dest = os.path.join(base, "landing")

with open(os.path.join(home, ".config", "qareeb", "desktop.json"), "w", encoding="utf-8") as fh:
    json.dump({"tokens": {"dev-phone": "tok-1"}}, fh)

port = core.socket.socket()
port.bind(("127.0.0.1", 0))
gui_port = port.getsockname()[1]
port.close()

gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(gui_port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def state():
    with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % gui_port, timeout=10) as r:
        return json.loads(r.read().decode())


qport = state()["port"]
phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
time.sleep(0.3)
conn = phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.2)

# The phone answers the pull itself, slowly enough to be watched.
NAME = "فيديو العيد.mp4"
CHUNK = 64 * 1024
TOTAL = 24 * CHUNK
data = bytes(range(256)) * (TOTAL // 256)


def send_file():
    deadline = time.time() + 10
    while time.time() < deadline and not any(m.get("kind") == "pull" for m in seen):
        time.sleep(0.05)
    conn.send_json(core.FILE_START, {"id": "p-1", "name": NAME, "size": len(data),
                                     "mime": "video/mp4"})
    for start in range(0, len(data), CHUNK):
        conn.send(core.FILE_CHUNK, data[start:start + CHUNK])
        time.sleep(0.04)
    conn.send(core.FILE_END, b"p-1")


seen = []
phone.listener = lambda event: seen.append(event)
import threading
threading.Thread(target=send_file, daemon=True).start()

req = urllib.request.Request("http://127.0.0.1:%d/api/files/pull" % gui_port,
                             data=json.dumps({"paths": ["DCIM/" + NAME], "dest": dest}).encode(),
                             headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20) as r:
    json.loads(r.read().decode())

# Watch the panel's record while the file is still coming.
moved = []
deadline = time.time() + 15
done = False
while time.time() < deadline:
    snap = state()
    records = [t for t in (snap.get("files") or {}).get("transfers") or [] if t.get("name") == NAME]
    record = records[-1] if records else {}
    received = int(record.get("received") or 0)
    if 0 < received < len(data):
        moved.append(received)
    if record.get("state") == "done":
        done = True
        break
    time.sleep(0.1)

check("the count moves while the file is still coming", bool(moved), moved[:6])
check("it never shows more than the file has", all(0 < n < len(data) for n in moved), moved[:6])
check("the file still finishes", done and os.path.isfile(os.path.join(dest, NAME)),
      {"done": done, "landed": os.listdir(dest) if os.path.isdir(dest) else "-"})
check("and it is whole",
      os.path.isfile(os.path.join(dest, NAME))
      and open(os.path.join(dest, NAME), "rb").read() == data)

gui.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
