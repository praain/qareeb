#!/usr/bin/env python3
"""Pulling several files: the desktop asks for one, then the next.

The phone has no pull queue of its own: a PULL starts a stream immediately (see
Lan.pullFile). So two requests at once mean two FILE_STARTs on one socket, and the
receiver keeps one open file at a time - the first file is closed early and the rest
is lost. That is what "select several photos and pull" did.

This drives the real window with a stand-in phone and answers each request itself, so
it can see exactly when the desktop asks for the next one: not until the file before
it has ended. Every file has to land, whole, with its own name.

Run:  python3 linux/tests/files_many_test.py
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


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


bct = load("bct", os.path.join(HERE, "browser_call_test.py"))
core = load("qareeb", os.path.join(LINUX, "qareeb.py"))

source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
check("the desktop asks for the next file only after the last one ends",
      "def _pull_next(self)" in source and "self._pull_next()" in source
      and "for path in paths:" not in source.split("class LivePhoneFiles")[1].split("class ")[0])

base = tempfile.mkdtemp(prefix="qareeb-many-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))
FILES = {"صورة 1.jpg": "one\n" * 400, "صورة 2.jpg": "two\n" * 400, "IMG 3.jpg": "three\n" * 400}
dest = os.path.join(base, "pulled")

# The phone already trusts this laptop: the token is what the panel checks, and
# answering a TRUST_REQUEST is the phone's job, not this test's.
with open(os.path.join(home, ".config", "qareeb", "desktop.json"), "w", encoding="utf-8") as fh:
    json.dump({"tokens": {"dev-phone": "tok-1"}}, fh)

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def state():
    with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as r:
        return json.loads(r.read().decode())


def asked():
    return list(state().get("files", {}).get("asked") or [])


qport = state()["port"]
phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
time.sleep(0.3)
conn = phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.5)


def post(path, payload, timeout=25):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


trusted = post("/api/files/trust", {"action": "status"}).get("trust", {}).get("trusted")
check("the phone already trusts this laptop", trusted)

names = list(FILES)
paths = ["DCIM/Camera/" + name for name in names]
answer = post("/api/files/pull", {"paths": paths, "dest": dest})
check("the panel accepts the whole list", answer.get("count") == 3, answer)
check("it asks for the first file only", asked() == [names[0]], asked())

# Answer the first request the way the phone does, and watch the next one go out.
first = names[0]
data = FILES[first].encode()
conn.send_json(core.FILE_START, {"id": "p-" + first, "name": first, "size": len(data),
                                 "mime": "image/jpeg"})
time.sleep(0.4)
check("nothing is asked for while the first file is still coming", asked() == [names[0]], asked())
for start in range(0, len(data), 4096):
    conn.send(core.FILE_CHUNK, data[start:start + 4096])
conn.send(core.FILE_END, ("p-" + first).encode())

deadline = time.time() + 10
while time.time() < deadline and len(asked()) < 2:
    time.sleep(0.2)
check("the second file is asked for once the first has ended", asked() == names[:2], asked())
check("and the first file is on disk, whole",
      os.path.isfile(os.path.join(dest, first))
      and open(os.path.join(dest, first)).read() == FILES[first], os.listdir(dest))

# The rest of the list, one at a time.
for name in names[1:]:
    data = FILES[name].encode()
    conn.send_json(core.FILE_START, {"id": "p-" + name, "name": name, "size": len(data),
                                     "mime": "image/jpeg"})
    for start in range(0, len(data), 4096):
        conn.send(core.FILE_CHUNK, data[start:start + 4096])
    conn.send(core.FILE_END, ("p-" + name).encode())
    time.sleep(0.4)

deadline = time.time() + 10
landed = []
while time.time() < deadline:
    if os.path.isdir(dest):
        landed = sorted(n for n in os.listdir(dest) if not n.endswith(".part"))
    if len(landed) == 3:
        break
    time.sleep(0.2)
check("all three files land", landed == sorted(FILES), landed)
check("each one is whole and keeps its name",
      all(os.path.isfile(os.path.join(dest, n)) and open(os.path.join(dest, n)).read() == FILES[n]
          for n in FILES), landed)
check("the phone was asked for each file exactly once", asked() == names, asked())

gui.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
