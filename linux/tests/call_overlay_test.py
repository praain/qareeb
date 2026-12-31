#!/usr/bin/env python3
"""A call that comes in while he is looking at his files still reaches him.

The call box is a layer over the whole window, not a part of the chat tab, so an
incoming call has to show up whatever tab is open - and answering it from there has
to reach the phone. Nothing tested that: the call tests drive the signalling, not the
page, so a call box hidden behind a panel would have passed every one of them.

This puts the page on the Files tab, rings it from the phone, and checks what he
would see and what the phone receives when he answers.

Run:  python3 linux/tests/call_overlay_test.py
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

base = tempfile.mkdtemp(prefix="qareeb-overlay-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)
with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as r:
    qport = json.loads(r.read().decode())["port"]

phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
seen = []
phone.listener = lambda event: seen.append(event.get("kind"))
time.sleep(0.3)
conn = phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.5)

debug = bct.free_port()
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox",
                           "--hide-scrollbars", "--use-fake-ui-for-media-stream",
                           "--use-fake-device-for-media-stream",
                           "--autoplay-policy=no-user-gesture-required",
                           "--window-size=1180,1000",
                           "--user-data-dir=" + os.path.join(base, "chrome"),
                           "--remote-debugging-port=%d" % debug,
                           "http://127.0.0.1:%d/" % port],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    ws = bct.devtools_target(debug, seconds=25)
    page = bct.WS(ws)
    page.call("Page.enable")
    time.sleep(4.0)
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#devices [data-id]')].find(el=>el.innerText.includes('Pixel'));
      if(row) row.click();
      return !!row;
    })()""")
    time.sleep(1.0)
    page.evaluate("document.querySelector('.tab[data-tab=\"files\"]').click(); true;")
    time.sleep(1.0)
    check("the page is on the files tab, not the chat",
          page.evaluate("document.querySelector('.tab[data-tab=\"files\"]').classList.contains('active')"), "")

    phone.send_control(conn, core.CALL_INVITE, {"video": True, "name": "Pixel 8"})

    deadline = time.time() + 12
    shown = False
    while time.time() < deadline and not shown:
        time.sleep(0.4)
        shown = page.evaluate("document.getElementById('callOverlay').classList.contains('show')")
    check("the call box comes up over the files tab", shown)
    check("it names the caller",
          "Pixel 8" in (page.evaluate("document.getElementById('callTitle').textContent") or ""),
          page.evaluate("document.getElementById('callTitle').textContent"))
    check("and offers an answer button",
          page.evaluate("!!document.getElementById('acceptCall')"))
    page.screenshot(os.path.join("/downloads", "qareeb-call-over-files.png"))

    page.evaluate("document.getElementById('acceptCall').click(); true;")
    deadline = time.time() + 12
    while time.time() < deadline and "call-accepted" not in seen:
        time.sleep(0.3)
    check("answering from that tab reaches the phone", "call-accepted" in seen, seen)

    state = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:%d/api/state" % port, timeout=10).read().decode())
    check("and the window is in the call, not idle",
          (state.get("call") or {}).get("state") not in ("idle", ""), state.get("call"))

    # Hanging up from the same place: the phone has to be told.
    page.evaluate("(function(){const b=document.getElementById('endCall'); if(b) b.click(); return !!b;})()")
    deadline = time.time() + 10
    while time.time() < deadline and "call-ended" not in seen:
        time.sleep(0.3)
    check("hanging up from there ends it on the phone too", "call-ended" in seen, seen)
    page.screenshot(os.path.join("/downloads", "qareeb-call-over-files-ended.png"))
finally:
    gui.terminate()
    chrome.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
