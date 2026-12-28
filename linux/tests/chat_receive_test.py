#!/usr/bin/env python3
"""A text sent from the phone has to land in the desktop's chat, and be readable.

The user reported that a message he sends from the phone never arrives on the
laptop. Nothing in the window said what had reached it, so there was no way to
tell "the phone never sent it" from "the desktop threw it away".

This drives the real window against a stand-in phone over the real protocol and
checks what the window does with each text: it stores it, it keeps the phone's id,
it does not store the same id twice, it shows it after the phone reconnects, and it
still shows it when the phone has dropped off the device list.

Run:  python3 linux/tests/chat_receive_test.py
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

source = open(os.path.join(LINUX, "qareeb.py"), encoding="utf-8").read()
gui_source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()

check("the phone's message id reaches the window",
      '"id": msg_id' in source and 'msg_id = str(body.get("id") or "")' in source)
check("an event the window cannot take is counted, not swallowed",
      "self.event_errors += 1" in source and "except Exception as exc" in source)
check("what reached the window is readable from the state",
      '"texts": list(self.text_log)' in gui_source and "self.text_log.append(" in gui_source)

base = tempfile.mkdtemp(prefix="qareeb-recv-")
home = os.path.join(base, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, ".config", "qareeb"))

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def state():
    with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as r:
        return json.loads(r.read().decode())


qport = state()["port"]
phone = core.Client("dev-phone", "Pixel 8", os.path.join(base, "recv"), quiet=True)
phone.port = phone.start_server(0)
time.sleep(0.3)
conn = phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.2)

# The desktop files a chat under the phone's own id, which is the id the phone
# announced. conn.peer_id on this side is the desktop's id, not this one.
PEER = "dev-phone"


def wait_for(predicate, seconds=8):
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        last = state()
        if predicate(last):
            return last
        time.sleep(0.25)
    return last


def texts(snap):
    return [m for m in (snap.get("chats") or {}).get(PEER, []) if m.get("kind") == "text"]


# 1. the plain case: a text with an id arrives and is stored with that id
phone.send_text(conn, "أول رسالة", msg_id="m1")
snap = wait_for(lambda s: len(texts(s)) >= 1)
got = texts(snap)
check("a text sent from the phone arrives in the chat",
      len(got) == 1 and got[0].get("text") == "أول رسالة", got)
check("and it keeps the id the phone gave it", got and got[0].get("id") == "m1", got)
check("the window recorded it as received",
      any(entry.get("id") == "m1" and entry.get("stored") for entry in snap.get("texts") or []),
      snap.get("texts"))

# 2. the same id again is one message, not two
phone.send_text(conn, "أول رسالة", msg_id="m1")
time.sleep(1.5)
snap = state()
check("the same id twice is still one message", len(texts(snap)) == 1, texts(snap))
check("and the second copy is written down as a duplicate",
      any(entry.get("id") == "m1" and not entry.get("stored") for entry in snap.get("texts") or []),
      snap.get("texts"))

# 3. the phone goes away and comes back: a message sent after the reconnect lands
conn.close()
time.sleep(1.5)
phone.conns.pop(PEER, None)
conn = phone.connect({"host": "127.0.0.1", "port": qport, "id": ""})
time.sleep(1.2)
phone.send_text(conn, "بعد ما رجع", msg_id="m2")
snap = wait_for(lambda s: len(texts(s)) >= 2)
check("a text sent after the phone reconnects still arrives", len(texts(snap)) == 2, texts(snap))
check("both messages are still in the chat, in order",
      [m.get("text") for m in texts(snap)] == ["أول رسالة", "بعد ما رجع"], texts(snap))

# 4. the window: a text that lands while another tab is open is there when he looks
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
    time.sleep(1.0)
    phone.send_text(conn, "وانا في تاب تاني", msg_id="m3")
    time.sleep(2.0)
    page.evaluate("document.querySelector('.tab[data-tab=\"chat\"]').click(); true;")
    time.sleep(1.0)
    page.evaluate("""(function(){
      const row=[...document.querySelectorAll('#devices [data-id]')].find(el=>el.innerText.includes('Pixel'));
      if(row) row.click();
      return !!row;
    })()""")
    time.sleep(2.0)
    shown = page.evaluate("document.getElementById('messages').innerText")
    check("a text that arrived on another tab is in the chat when he opens it",
          "وانا في تاب تاني" in shown, shown[:200])
    check("and the earlier ones are still there",
          "أول رسالة" in shown and "بعد ما رجع" in shown, shown[:200])
    page.screenshot(os.path.join("/downloads", "qareeb-chat-received.png"))

    # 4b. a link is a left to right block, an Arabic message stays right to left.
    long_url = "https://example.com/" + "a" * 200 + "/path?query=1"
    phone.send_text(conn, long_url, msg_id="m4")
    time.sleep(1.5)
    # The page holds its own copy of the state: pull it once, then draw.
    deadline = time.time() + 8
    while time.time() < deadline:
        page.evaluate("refresh().then(() => { render(); return true; })")
        if page.evaluate("document.querySelectorAll('#messages .txt').length") >= 5:
            break
        time.sleep(0.5)
    shape = page.evaluate("""(function(){
      const boxes=[...document.querySelectorAll('#messages .bubble .txt')];
      const url=boxes.find(b=>b.textContent.indexOf('https://')===0);
      const ar=boxes.find(b=>/[\u0600-\u06FF]/.test(b.textContent));
      if(!url) return null;
      const range=document.createRange(); range.selectNodeContents(url);
      const box=url.getBoundingClientRect();
      const lines=[...range.getClientRects()].map(x=>Math.round(x.left));
      return {urlDir:getComputedStyle(url).direction, urlAlign:getComputedStyle(url).textAlign,
              arDir:ar?getComputedStyle(ar).direction:null,
              left:Math.round(box.left), lines:lines,
              overflow:document.getElementById('messages').scrollWidth
                       > document.getElementById('messages').clientWidth};
    })()""")
    check("a link is laid out left to right, not ragged inside the Arabic page",
          bool(shape) and shape["urlDir"] == "ltr"
          and shape["urlAlign"] in ("start", "left"), shape)
    check("and every line of it starts at the same edge",
          bool(shape) and len(set(shape["lines"])) == 1, shape and shape["lines"])
    check("an Arabic message is still right to left",
          bool(shape) and shape["arDir"] == "rtl", shape)
    check("a long link does not push the chat sideways",
          bool(shape) and not shape["overflow"], shape)
    page.screenshot(os.path.join("/downloads", "qareeb-chat-received.png"))

    # 5. the phone drops off the device list: the chat must still show its messages
    page.evaluate("""(function(){
      state.peers = (state.peers || []).filter(p => p.id !== selected);
      render();
      return document.getElementById('messages').innerText;
    })()""")
    time.sleep(0.5)
    after = page.evaluate("document.getElementById('messages').innerText")
    check("the chat keeps its messages when the phone is not in the device list",
          "وانا في تاب تاني" in after, after[:200])
finally:
    gui.terminate()
    chrome.terminate()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
