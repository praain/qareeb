#!/usr/bin/env python3
"""The call deadlines: every wait that runs out ends the call, and says why.

A real phone can miss a frame, sit behind a locked screen, or accept a call and
then answer with nothing at all. Without a deadline the window sits on
"بجرس على الموبايل..." forever, the phone keeps ringing, and no second call can
start because the first one never finished.

This runs the window with short deadlines (seconds instead of the 45/25/60 it
ships with) and drives the same CALL_* frames the phone sends, so each wait is
seen running out: the call ends, the phone is told, and the window is handed a
message it can show.

Run:  python3 linux/tests/call_timeout_test.py
"""

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from call_test import (  # noqa: E402  (the phone harness and the checks list)
    CALL_ACCEPT, CALL_DECLINE, CALL_END, CALL_INVITE, CALL_SDP, GUI, Phone,
    check, checks, post_json, wait_signal, wait_state)

RING = 3.0
ANSWER = 6.0
RETRY = 2.0
INCOMING = 3.0
CONNECT = 4.0

OFFER_SDP = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\n"
             "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n")
ANSWER_SDP = ("v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=-\r\n"
              "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n")


def wait_idle(base, seconds):
    """The call going back to idle is what every deadline below must produce."""
    state = wait_state(base, lambda s: s.get("call", {}).get("state") == "idle", seconds)
    return state.get("call", {})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8899)
    args = parser.parse_args()

    base_dir = tempfile.mkdtemp(prefix="qareeb-timeout-")
    home = os.path.join(base_dir, "home")
    folder = os.path.join(base_dir, "laptop")
    os.makedirs(home)
    os.makedirs(folder)

    phone = Phone(device_id="phone0002", name="هاتف سارة")
    env = dict(os.environ, HOME=home)
    gui = subprocess.Popen(
        [sys.executable, GUI, "--no-browser", "--port", str(args.port),
         "--name", "لابتوب إبراهيم", "--dir", folder, "--ftp-port", "2226",
         "--call-ring-seconds", str(RING), "--call-answer-seconds", str(ANSWER),
         "--call-retry-seconds", str(RETRY), "--call-incoming-seconds", str(INCOMING),
         "--call-connect-seconds", str(CONNECT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    base = "http://127.0.0.1:%d" % args.port
    deadline = time.time() + 20
    while time.time() < deadline:
        if any("Qareeb window" in line for line in lines):
            break
        time.sleep(0.05)
    check("the window starts with the deadlines set from the command line",
          any("Qareeb window" in line for line in lines), "".join(lines))

    wait_state(base, lambda s: any(p["id"] == phone.device_id for p in s.get("peers", [])), 15)

    # ---- nobody answers the phone ----------------------------------------
    started = post_json(base + "/api/call/start", {"peer": phone.device_id, "video": False})
    check("the outgoing call starts ringing", started.get("state") == "outgoing", started)
    check("the phone is asked to ring", phone.wait_frame(CALL_INVITE, 8) is not None, "no CALL_INVITE")
    call = wait_idle(base, RING + 4)
    check("a call the phone never answers ends on its own", call.get("state") == "idle", call)
    check("the window says the phone did not answer",
          "مردّش" in (call.get("error") or ""), call)
    check("the phone is told to stop ringing", phone.wait_frame(CALL_END, 5) is not None, "no CALL_END")
    failed, seq = wait_signal(base, 0, "failed", 5)
    check("the page is handed a reason to show", bool(failed) and "مردّش" in (failed.get("reason") or ""),
          failed)

    # ---- accepted, offered, and no answer comes back ----------------------
    post_json(base + "/api/call/start", {"peer": phone.device_id, "video": True})
    check("a second call can start after the first one gave up",
          phone.wait_frame(CALL_INVITE, 8) is not None, "no second CALL_INVITE")
    phone.send(CALL_ACCEPT)
    wait_state(base, lambda s: s.get("call", {}).get("state") == "connecting", 5)
    post_json(base + "/api/call/sdp", {"type": "offer", "sdp": OFFER_SDP})
    carried = phone.wait_frame(CALL_SDP, 8)
    check("the offer goes to the phone", bool(carried) and carried.get("type") == "offer", carried)
    retry, seq = wait_signal(base, seq, "retry-offer", RETRY + 4)
    check("the offer is sent again once before giving up", bool(retry), retry)
    call = wait_idle(base, ANSWER + 4)
    check("a call with no media answer ends on its own", call.get("state") == "idle", call)
    check("the window says the phone sent no media answer",
          "رد الوسائط" in (call.get("error") or ""), call)
    check("the phone is told the call is over", phone.wait_frame(CALL_END, 5) is not None, "no CALL_END")

    # ---- the phone calls and nobody picks up here ------------------------
    phone.send(CALL_INVITE, {"video": False})
    ringing = wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    check("the phone's call rings in the window", ringing.get("call", {}).get("state") == "incoming",
          ringing.get("call"))
    call = wait_idle(base, INCOMING + 4)
    check("a call nobody answers here stops ringing on its own", call.get("state") == "idle", call)
    check("the window says nobody answered", "محدش رد" in (call.get("error") or ""), call)
    check("the phone is told it was not answered", phone.wait_frame(CALL_DECLINE, 5) is not None,
          "no CALL_DECLINE")

    # ---- signalling finished, media never connects -----------------------
    post_json(base + "/api/call/start", {"peer": phone.device_id, "video": False})
    phone.wait_frame(CALL_INVITE, 8)
    phone.send(CALL_ACCEPT)
    wait_state(base, lambda s: s.get("call", {}).get("state") == "connecting", 5)
    post_json(base + "/api/call/sdp", {"type": "offer", "sdp": OFFER_SDP})
    phone.wait_frame(CALL_SDP, 8)
    phone.send(CALL_SDP, {"type": "answer", "sdp": ANSWER_SDP})
    answered = wait_state(base, lambda s: s.get("call", {}).get("answered_at", 0) > 0, 5)
    check("the phone's answer is recorded on the call",
          answered.get("call", {}).get("answered_at", 0) > 0, answered.get("call"))
    call = wait_idle(base, CONNECT + 4)
    check("a call whose media never connects ends on its own", call.get("state") == "idle", call)
    check("the window says the sound never arrived",
          "الصوت مابوصلش" in (call.get("error") or ""), call)
    check("the phone is told the call is over", phone.wait_frame(CALL_END, 5) is not None, "no CALL_END")

    # ---- a call that does connect is left alone --------------------------
    post_json(base + "/api/call/start", {"peer": phone.device_id, "video": False})
    phone.wait_frame(CALL_INVITE, 8)
    phone.send(CALL_ACCEPT)
    wait_state(base, lambda s: s.get("call", {}).get("state") == "connecting", 5)
    post_json(base + "/api/call/sdp", {"type": "offer", "sdp": OFFER_SDP})
    phone.wait_frame(CALL_SDP, 8)
    phone.send(CALL_SDP, {"type": "answer", "sdp": ANSWER_SDP})
    post_json(base + "/api/call/state", {"state": "active"})
    time.sleep(CONNECT + 2)
    still = wait_state(base, lambda s: True, 2).get("call", {})
    check("a call that connects is never cut off by a deadline",
          still.get("state") == "active", still)

    post_json(base + "/api/call/end", {})
    log_text = " | ".join(item["text"] for item in wait_state(base, lambda s: True, 2).get("log", []))
    check("the log says why each call ended", "اتقفلت" in log_text, log_text[-500:])

    gui.terminate()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()
    phone.stop()

    failed_names = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed_names)))
    return 1 if failed_names else 0


if __name__ == "__main__":
    sys.exit(main())
