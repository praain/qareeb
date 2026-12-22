#!/usr/bin/env python3
"""Topology test: one rule decides what each device is, and the page only draws it.

The rule this proves, from the plan: a device is *connected* only while a TCP
link to it is open, *online* while discovery still hears it, and *offline*
otherwise. A device that was seen an hour ago must never be drawn as if it were
there now, and the router is the real default gateway or it is missing - never
invented.

Starts the real GUI against a temporary HOME with a seeded registry: one device
seen a moment ago, one seen an hour ago, one never seen. Then a real peer
connects to it, so there is a genuine TCP link to test against.

Run:  python3 linux/tests/topology_test.py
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


def load_bct():
    spec = importlib.util.spec_from_file_location("bct", os.path.join(HERE, "browser_call_test.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_module(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(LINUX, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


bct = load_bct()
core = load_module("qareeb", "qareeb.py")

base = tempfile.mkdtemp(prefix="qareeb-topo-")
home = os.path.join(base, "home")
os.makedirs(home)
config = os.path.join(home, ".config", "qareeb")
os.makedirs(config)
now = time.time()
json.dump({"version": 1, "devices": [
    {"id": "dev-now", "name": "Pixel 8", "kind": "phone", "ip": "192.168.1.20",
     "port": 45555, "rtt_ms": 11, "fingerprint": "08AC-CEDD", "trusted": True,
     "last_seen": now - 2},
    {"id": "dev-hour", "name": "Redmi Note", "kind": "phone", "ip": "192.168.1.31",
     "last_seen": now - 3600},
    {"id": "dev-never", "name": "Old tablet", "kind": "tablet"},
]}, open(os.path.join(config, "devices.json"), "w", encoding="utf-8"))

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def topology():
    with urllib.request.urlopen("http://127.0.0.1:%d/api/topology" % port, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def by_name(picture):
    return {node["name"]: node for node in picture.get("nodes") or []}


picture = topology()
check("the endpoint answers with a picture", isinstance(picture.get("nodes"), list), list(picture))
check("it says which machine is drawing it", (picture.get("self") or {}).get("name")
      == "Ibrahim laptop", picture.get("self"))
check("and gives that machine an address", bool((picture.get("self") or {}).get("ip")),
      picture.get("self"))
check("the router is either the real gateway or openly unknown",
      isinstance(picture.get("gateway"), dict)
      and (bool(picture["gateway"].get("ip")) == bool(picture["gateway"].get("known"))),
      picture.get("gateway"))

nodes = by_name(picture)
check("every registered device is in the picture", {"Pixel 8", "Redmi Note", "Old tablet"} <= set(nodes),
      list(nodes))
check("a device seen two seconds ago is on the network", nodes.get("Pixel 8", {}).get("state")
      == "online", nodes.get("Pixel 8"))
check("a device seen an hour ago is offline, not online", nodes.get("Redmi Note", {}).get("state")
      == "offline", nodes.get("Redmi Note"))
check("a device never seen is offline", nodes.get("Old tablet", {}).get("state") == "offline",
      nodes.get("Old tablet"))
check("nothing is called connected without a link",
      not [node for node in picture["nodes"] if node["state"] == "connected"], picture["nodes"])
check("the counts match the nodes", picture.get("counts") == {
    "connected": len([n for n in picture["nodes"] if n["state"] == "connected"]),
    "online": len([n for n in picture["nodes"] if n["state"] == "online"]),
    "offline": len([n for n in picture["nodes"] if n["state"] == "offline"])}, picture.get("counts"))
check("every state is one of the three words the page knows",
      all(node["state"] in ("connected", "online", "offline") for node in picture["nodes"]),
      [node["state"] for node in picture["nodes"]])

# -- a real link changes the answer ---------------------------------------
# The HTTP port is not the Qareeb port: /api/state names the one a peer dials.
with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as response:
    qareeb_port = json.loads(response.read().decode("utf-8"))["port"]
check("the app reports a Qareeb port to connect to", bool(qareeb_port), qareeb_port)
phone = core.Client("dev-now", "Pixel 8", os.path.join(base, "phone-recv"), quiet=True)
phone.port = phone.start_server(0)
time.sleep(0.4)
conn = phone.connect({"host": "127.0.0.1", "port": qareeb_port, "id": ""})
time.sleep(1.5)
linked = by_name(topology())
check("a device with an open link is connected", linked.get("Pixel 8", {}).get("state")
      == "connected", linked.get("Pixel 8"))
check("and the count follows", (topology().get("counts") or {}).get("connected", 0) >= 1,
      topology().get("counts"))

conn.close()
time.sleep(2.0)
after = by_name(topology())
check("when the link closes it is no longer connected",
      after.get("Pixel 8", {}).get("state") != "connected", after.get("Pixel 8"))

# -- the page draws what the server said ----------------------------------
source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
check("the page has a topology tab and a panel for it",
      'data-tab="topology"' in source and 'id="panel-topology"' in source)
check("the page never decides a state itself, it reads the one it was given",
      'TOPO_COLORS[node.state]' in source and 'node.state === "connected"' in source
      and 'state = "connected"' not in source[source.index("function renderTopology"):]
      , "the drawing must not recompute state")
check("the drawing has a legend for the three states",
      'topo-legend' in source and 'data-i18n="topo.offline"' in source)
check("the drawing is pinned left-to-right so the geometry does not flip",
      'id="topoBox" dir="ltr"' in source)

gui.terminate()
try:
    gui.wait(timeout=5)
except subprocess.TimeoutExpired:
    gui.kill()
try:
    phone.close()
except Exception:
    pass

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
