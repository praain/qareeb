#!/usr/bin/env python3
"""How a file name is drawn: the extension stays at the end, in both languages.

A name that comes from the phone can be Arabic with a Latin extension, like
«صورة 1.jpg». In the Arabic page the whole line runs right to left, and the bidi
algorithm then put the Latin run at the far left, so the row read «jpg.1 صورة»:
to a person it looks as if the extension comes first.

The fix is display only: the name is drawn left to right, and the Arabic part at
its start is one right-to-left unit, so «صورة 1.jpg» reads with the word first and
the extension last. The stored name is not touched. This test opens the real
window and measures where the runs land, then pulls the file and checks the name
on disk byte for byte.

Run:  python3 linux/tests/name_display_test.py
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

check("a name is drawn with its own left-to-right direction",
      ".nm { direction: ltr; unicode-bidi: isolate;" in source)
check("and its Arabic head is one right-to-left unit",
      "function nameHtml(name)" in source and "'<bdi dir=\"rtl\">'" in source)
check("the list, the landed line, the picker and the chat all use it",
      source.count("nameHtml(") >= 6)

base = tempfile.mkdtemp(prefix="qareeb-name-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))
phone = os.path.join(base, "phone")
NAME = "صورة 1.jpg"
for rel, text in (("صور العيد/" + NAME, "one\n"), ("صور العيد/ملاحظة 2.txt", "two\n")):
    full = os.path.join(phone, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w").write(text)
chosen = os.path.join(base, "picked-folder")

# Where the pieces of the name actually landed on screen. The Arabic word is its
# own element; the rest of the name is the text node after it.
MEASURE = """(function(sel){
  const el=[...document.querySelectorAll(sel)].find(e=>e.textContent.indexOf('صورة')===0);
  if(!el) return null;
  const bdi=el.querySelector('bdi');
  const tail=[...el.childNodes].find(n=>n.nodeType===3 && n.textContent.indexOf('jpg')>=0);
  const box=function(node,a,b){const r=document.createRange(); r.setStart(node,a); r.setEnd(node,b); const x=r.getBoundingClientRect(); return {left:x.left,right:x.right};};
  const ab=bdi?bdi.getBoundingClientRect():null;
  const i=tail?tail.textContent.indexOf('jpg'):-1;
  const j=tail?tail.textContent.search(/\\S/):-1;
  return {text:el.textContent, dir:getComputedStyle(el).direction, align:getComputedStyle(el).textAlign,
          arabic:ab&&{left:ab.left,right:ab.right},
          digit:tail&&j>=0?box(tail,j,j+1):null,
          latin:tail&&i>=0?box(tail,i,i+3):null};
})"""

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
    deadline = time.time() + 10
    trusted = False
    while time.time() < deadline and not trusted:
        time.sleep(0.5)
        trusted = page.evaluate("String((state.files.trust||{}).trusted)") == "true"
    page.evaluate("(function(){const b=document.getElementById('filesRefresh'); if(b) b.click(); return !!b;})()")
    time.sleep(1.8)
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#phoneFiles [data-entry]')].find(r=>r.innerText.includes('صور'));
      if(row) row.click();
      return !!row;
    })()""")
    time.sleep(2.0)
    m = page.evaluate(MEASURE + "('#phoneFiles .nm')")
    check("the row shows the phone's name as it is", bool(m) and m["text"] == NAME, m and m["text"])
    check("it is drawn left to right inside the Arabic page",
          bool(m) and m["dir"] == "ltr", m and m["dir"])
    check("the extension sits after the Arabic word, not before it",
          bool(m) and m["latin"]["left"] >= m["arabic"]["right"] - 1, m)
    check("and the number stays next to the extension, after the word",
          bool(m) and m["digit"]["left"] >= m["arabic"]["right"] - 1, m)
    page.screenshot(os.path.join("/downloads", "qareeb-name-ar.png"))

    # The same row in English, where the name starts from the left.
    page.evaluate("setLang('en', true); true;")
    time.sleep(1.2)
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#phoneFiles [data-entry]')].find(r=>r.innerText.includes('صور'));
      if(row) row.click();
      return !!row;
    })()""")
    time.sleep(1.5)
    m_en = page.evaluate(MEASURE + "('#phoneFiles .nm')")
    check("in English it stays left to right and starts from the left",
          bool(m_en) and m_en["dir"] == "ltr" and m_en["align"] == "left"
          and m_en["latin"]["left"] >= m_en["arabic"]["right"] - 1, m_en)
    page.screenshot(os.path.join("/downloads", "qareeb-name-en.png"))
    page.evaluate("setLang('ar', true); true;")
    time.sleep(1.2)

    # Pull one and check both ends: the row that says it landed, and the disk.
    page.evaluate("const d=document.getElementById('filesDest'); d.value=%s;"
                  "d.dispatchEvent(new Event('input')); true;" % json.dumps(chosen))
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#phoneFiles [data-entry]')].find(r=>r.innerText.includes('صورة'));
      const box=row && row.querySelector('.pick'); if(box && !box.checked) box.click(); return !!box;
    })()""")
    time.sleep(0.8)
    page.evaluate("document.getElementById('filesPull').click(); true;")
    deadline = time.time() + 12
    landed = []
    while time.time() < deadline and not landed:
        if os.path.isdir(chosen):
            # the pull writes into <name>.part and renames when the bytes are in
            landed = sorted(n for n in os.listdir(chosen) if not n.endswith(".part"))
        time.sleep(0.3)
    check("the file on disk keeps the phone's name", landed == [NAME], landed)
    line = page.evaluate(MEASURE + "('#transfers .nm')")
    check("the landed line names it the same way, extension last",
          bool(line) and line["text"] == NAME and line["dir"] == "ltr"
          and line["latin"]["left"] >= line["arabic"]["right"] - 1, line)
    page.screenshot(os.path.join("/downloads", "qareeb-name-landed.png"))
finally:
    gui.terminate()
    chrome.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
