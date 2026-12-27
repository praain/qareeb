#!/usr/bin/env python3
"""Pulling from the Files tab: the folder he picked is the folder the file lands in.

Two defects lived here and neither showed up in an API test, because both are
about what the page does between two refreshes:

* the destination box was rewritten from the saved folder on every render, so a
  folder chosen from the picker reverted within a second and the pull went to the
  old folder;
* nothing in the page could be driven end to end to see it.

This starts the real window against a stand-in phone folder, picks a destination,
waits through several renders, pulls a file, and checks the bytes on disk.

Run:  python3 linux/tests/files_dest_test.py
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time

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
source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()

# -- the rule, read from the source --------------------------------------
check("a render only writes the saved folder into the box while he has not chosen one",
      "if (!filesDestTouched && f.dest) dest.value = f.dest;" in source
      and "filesDestTouched = true" in source)

base = tempfile.mkdtemp(prefix="qareeb-dest-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))
phone = os.path.join(base, "phone")
for rel, text in (("Camera/IMG 1.jpg", "one\n"), ("Camera/IMG 2.jpg", "two\n")):
    full = os.path.join(phone, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w").write(text)
chosen = os.path.join(base, "picked-folder")

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop", "--files-demo", phone],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)
debug = bct.free_port()
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox",
                           "--hide-scrollbars", "--window-size=1180,1000",
                           "--user-data-dir=" + os.path.join(base, "chrome"),
                           "--remote-debugging-port=%d" % debug,
                           "http://127.0.0.1:%d/" % port],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    ws = bct.devtools_target(debug, seconds=25)
    page = bct.WS(ws)
    page.call("Page.enable")
    time.sleep(3.5)
    page.evaluate("document.querySelector('.tab[data-tab=\"files\"]').click(); true;")
    time.sleep(1.5)
    page.evaluate("document.getElementById('trustBtn').click(); true;")
    # The approval lands on the phone's side a moment later, and the page has to
    # show it without waiting for the next whole-state refresh.
    trusted = False
    deadline = time.time() + 10
    while time.time() < deadline and not trusted:
        time.sleep(0.5)
        trusted = page.evaluate("String((state.files.trust||{}).trusted)") == "true"
    check("the phone is trusted from the page's own button, without a manual refresh",
          trusted, page.evaluate("JSON.stringify(state.files.trust)"))
    page.evaluate("(function(){const b=document.getElementById('filesRefresh'); if(b) b.click(); return !!b;})()")
    time.sleep(1.5)
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#phoneFiles [data-entry]')].find(r=>r.innerText.includes('Camera'));
      if(row) row.click();
      return !!row;
    })()""")
    time.sleep(1.5)

    # Type the destination the way he would, then let several refreshes pass.
    page.evaluate("const d=document.getElementById('filesDest'); d.value=%s;"
                  "d.dispatchEvent(new Event('input')); true;" % json.dumps(chosen))
    time.sleep(3.0)
    kept = page.evaluate("document.getElementById('filesDest').value")
    check("the folder he typed survives the refreshes", kept == chosen, kept)

    page.evaluate("""(function(){
      const boxes=[...document.querySelectorAll('#phoneFiles .pick')];
      if (boxes[0] && !boxes[0].checked) boxes[0].click();
      return boxes.length;
    })()""")
    time.sleep(0.8)
    enabled = page.evaluate("String(!document.getElementById('filesPull').disabled)")
    check("the pull button is enabled once a file is picked", enabled == "true", enabled)
    page.evaluate("document.getElementById('filesPull').click(); true;")
    deadline = time.time() + 12
    landed = []
    while time.time() < deadline and not landed:
        if os.path.isdir(chosen):
            # the pull writes into <name>.part and renames when the bytes are in,
            # so a bare listdir can catch the half-written file and call it a miss
            landed = sorted(n for n in os.listdir(chosen) if not n.endswith(".part"))
        time.sleep(0.3)
    check("the file lands in the folder he chose, not the default one", bool(landed), landed)
    check("and it is the file that was picked",
          landed == ["IMG 1.jpg"] and open(os.path.join(chosen, "IMG 1.jpg")).read() == "one\n",
          landed)
    check("nothing was written into the default folder",
          not os.path.isdir(os.path.join(home, "Downloads", "qareeb"))
          or not os.listdir(os.path.join(home, "Downloads", "qareeb")),
          os.path.join(home, "Downloads", "qareeb"))
    page.screenshot(os.path.join("/downloads", "qareeb-pull-dest.png"))
finally:
    gui.terminate()
    chrome.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
