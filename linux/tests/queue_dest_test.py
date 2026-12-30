#!/usr/bin/env python3
"""A queued pull lands in the folder the Files panel says, not somewhere else.

"حط في الطابور" in the Files panel added a job that the runner wrote into the app's
receive folder, whatever the panel's destination box said. So the file arrived, in
the wrong place - and the panel had promised otherwise one line above the button.

This runs the real window against a stand-in phone serving FTP, queues two files with
a destination of its own, and checks where they land.

Run:  python3 linux/tests/queue_dest_test.py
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


bct = load("bct", os.path.join(HERE, "browser_call_test.py"))
core = load("qareeb", os.path.join(LINUX, "qareeb.py"))

source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
check("a queued pull takes the destination the panel sends",
      'folder = str(payload.get("dest") or "").strip()' in source)
check("and the runner writes where the job says",
      'folder = os.path.dirname(job.path) or self.recv' in source)

base = tempfile.mkdtemp(prefix="qareeb-queue-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))
phone_dir = os.path.join(base, "phone")
os.makedirs(os.path.join(phone_dir, "DCIM"), exist_ok=True)
FILES = {"صورة 1.jpg": "one\n" * 200, "IMG 2.jpg": "two\n" * 200}
for name, text in FILES.items():
    open(os.path.join(phone_dir, "DCIM", name), "w").write(text)

ftp = core.FtpServer(phone_dir, 2221, quiet=True)
ftp.start()
time.sleep(0.3)

chosen = os.path.join(base, "he chose", "this one")

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def state():
    with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as r:
        return json.loads(r.read().decode())


def post(path, payload, timeout=25):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


qport = state()["port"]
phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
time.sleep(0.3)
phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.5)

jobs = []
for name in FILES:
    jobs.append(post("/api/transfers", {"action": "add", "peer": "dev-phone",
                                        "remote": "DCIM/" + name,
                                        "dest": chosen,
                                        "size": len(FILES[name])}))
check("the panel queues both files", all(j.get("job") for j in jobs), jobs)
check("and the job says where it will land",
      all((j.get("job") or {}).get("path", "").startswith(chosen) for j in jobs), jobs)

deadline = time.time() + 25
landed = []
while time.time() < deadline:
    if os.path.isdir(chosen):
        landed = sorted(n for n in os.listdir(chosen) if not n.endswith(".part"))
    if len(landed) == len(FILES):
        break
    time.sleep(0.3)
check("both files land in the folder he chose", landed == sorted(FILES), landed)
check("whole, with their names",
      all(os.path.isfile(os.path.join(chosen, n))
          and open(os.path.join(chosen, n)).read() == FILES[n] for n in FILES), landed)
receive = state()["folder"]
check("and nothing was written into the receive folder",
      not os.path.isdir(receive) or not [n for n in os.listdir(receive) if n in FILES],
      os.listdir(receive) if os.path.isdir(receive) else "-")

gui.terminate()
ftp.stop()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
