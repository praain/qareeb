#!/usr/bin/env python3
"""ICE restart test: what the window does when the network under a call changes.

This drives the real page in a headless browser, but with a stand-in for
RTCPeerConnection: a real one needs two machines with real addresses, and what
is being checked here is the page's own decisions - does it answer a new offer
instead of dropping the call, does it respect the four-second gap and the four
restarts, does it leave the restarting to the caller when the link only goes
quiet. The browser's ICE stack is not what is under test.

Run:  python3 linux/tests/ice_restart_test.py
"""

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


bct = load_bct()
base_dir = tempfile.mkdtemp(prefix="qareeb-ice-")
home = os.path.join(base_dir, "home")
os.makedirs(home)
port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)

debug = bct.free_port()
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox",
                           "--hide-scrollbars", "--window-size=1180,760",
                           "--user-data-dir=" + os.path.join(base_dir, "chrome"),
                           "--remote-debugging-port=%d" % debug,
                           "http://127.0.0.1:%d/" % port],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

STUB = r"""
window.__apiCalls = [];
window.api = async (path, body) => { window.__apiCalls.push([path, body || {}]); return {}; };
window.__pc = null;
window.RTCPeerConnection = class FakePC {
  constructor() {
    this.localDescription = null; this.remoteDescription = null;
    this.calls = []; this.iceConnectionState = "connected"; this.connectionState = "connected";
    window.__pc = this;
  }
  setRemoteDescription(d) { this.remoteDescription = d; this.calls.push(["setRemote", d.type]); return Promise.resolve(); }
  createAnswer() { return Promise.resolve({type: "answer", sdp: "v=0\r\na=ice-ufrag:loc1\r\n"}); }
  createOffer(opts) {
    this.calls.push(["createOffer", !!(opts && opts.iceRestart)]);
    this._gen = (this._gen || 1) + 1;
    return Promise.resolve({type: "offer", sdp: "v=0\r\na=ice-ufrag:loc" + this._gen + "\r\n"});
  }
  setLocalDescription(d) { this.localDescription = d; this.calls.push(["setLocal", d.type]); return Promise.resolve(); }
  addIceCandidate(c) { this.calls.push(["ice", c.candidate]); return Promise.resolve(); }
  getSenders() { return []; }
  close() {}
};
"""


def api_calls(page):
    return page.evaluate("window.__apiCalls")


def log_lines(page):
    return [body.get("text", "") for path, body in api_calls(page) if path == "/api/log"]


try:
    ws = bct.devtools_target(debug, seconds=25)
    page = bct.WS(ws)
    page.call("Page.enable")
    time.sleep(3.5)
    page.evaluate(STUB)
    check("the stand-in peer connection is in place",
          page.evaluate("typeof window.RTCPeerConnection === 'function' && !window.__pc"))

    # A call that is already up, with the local side as the offerer.
    page.evaluate("""
      call = {state: "active", peer: "dev-phone", name: "Pixel", video: true,
              muted: false, camera: true, error: ""};
      pc = buildPeer();
      pc.localDescription = {type: "offer", sdp: "v=0\\r\\na=ice-ufrag:loc1\\r\\n"};
      iceRestarts = 0; lastIceRestartAt = 0; remoteUfrag = "rem1";
      true;""")

    # ---- the phone restarts ICE in the middle of the call -----------------
    page.evaluate("""handleSignal({type: "sdp", kind: "offer",
        sdp: "v=0\\r\\na=ice-ufrag:rem2\\r\\nb=AS:1200\\r\\n"});""")
    time.sleep(1.2)
    calls = api_calls(page)
    answers = [body for path, body in calls if path == "/api/call/sdp" and body.get("type") == "answer"]
    check("a new offer in the middle of a call is answered, not refused",
          len(answers) == 1, calls)
    check("the answer goes back to the phone as CALL_SDP answer",
          answers and answers[0].get("sdp"), answers)
    check("the call is still active after answering the restart",
          page.evaluate("call.state") == "active", page.evaluate("call.state"))
    check("the page says it took a new candidate generation",
          any("rem2" in line for line in log_lines(page)), log_lines(page))
    check("the old generation's candidates are dropped",
          page.evaluate("pendingIce.length") == 0)

    # ---- our own restart --------------------------------------------------
    page.evaluate("lastIceRestartAt = 0; true;")
    made = page.evaluate("maybeRestartIce('failed')")
    page.evaluate("void 0")
    time.sleep(0.6)
    offers = [body for path, body in api_calls(page) if path == "/api/call/sdp" and body.get("type") == "offer"]
    check("a failed link makes this side send a new offer with iceRestart",
          made is True and len(offers) >= 1
          and page.evaluate("pc.calls.some(c => c[0] === 'createOffer' && c[1] === true)"),
          page.evaluate("JSON.stringify(pc.calls)"))
    check("the restart is logged with its reason",
          any("ICE restart (1/4)" in line for line in log_lines(page)), log_lines(page))

    # ---- the four-second gap ---------------------------------------------
    again = page.evaluate("maybeRestartIce('failed')")
    check("a second restart inside four seconds is skipped", again is False)
    check("and the log says why", any("too soon" in line or "بدري" in line for line in log_lines(page)),
          log_lines(page))

    # ---- the four-restart ceiling ----------------------------------------
    page.evaluate("iceRestarts = 4; lastIceRestartAt = 0; true;")
    capped = page.evaluate("maybeRestartIce('failed')")
    check("a fifth restart in one call is refused", capped is False)
    check("and the log says the call used its four",
          any("4 restarts" in line or "الـ4 restart" in line for line in log_lines(page)), log_lines(page))

    # ---- who restarts a link that only went quiet ------------------------
    page.evaluate("""
      iceRestarts = 0; lastIceRestartAt = 0;
      pc.localDescription = {type: "answer", sdp: "v=0\\r\\na=ice-ufrag:loc9\\r\\n"};
      true;""")
    quiet = page.evaluate("maybeRestartIce('quiet')")
    check("the answering side leaves a quiet link to the caller", quiet is False)
    check("and says so in the log",
          any("answering side" in line or "اللي رد" in line for line in log_lines(page)), log_lines(page))
    failed_anyway = page.evaluate("lastIceRestartAt = 0; maybeRestartIce('failed')")
    check("but a link that failed outright is restarted by either side", failed_anyway is True)

    # ---- a fresh call starts the count over ------------------------------
    page.evaluate("teardown(false); true;")
    check("hanging up resets the restart count and the remote generation",
          page.evaluate("iceRestarts === 0 && remoteUfrag === '' && lastIceRestartAt === 0"))
finally:
    gui.terminate()
    chrome.terminate()
    for proc in (gui, chrome):
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
