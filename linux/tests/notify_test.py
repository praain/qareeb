#!/usr/bin/env python3
"""Desktop notifications: a call or a file that lands while he is elsewhere.

The rule under test is the one that keeps this from being noise: a notification
fires only when the window is not the thing he is looking at. The window says so
itself, and a window that stops reporting counts as not in front, which is also
the case when it is closed.

No desktop is needed here: fake notify-send and gdbus stand in for the real ones
and write down what they were asked to show, so the chain is checked without
installing anything.

Run:  python3 linux/tests/notify_test.py
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from call_test import (  # noqa: E402
    CALL_END, CALL_INVITE, FILE_CHUNK, FILE_END, FILE_START, GUI, Phone, check, checks,
    post_json, send_frame, send_json, wait_state)

LOG_NAME = "notify.log"


def make_bin(folder, notify_code=0, with_gdbus=False):
    """A PATH entry with stand-ins that record what they were asked to do."""
    os.makedirs(folder, exist_ok=True)
    script = ("#!/bin/sh\nprintf 'notify-send %s\\n' \"$*\" >> \"$QAREEB_NOTIFY_LOG\"\n"
              "exit %d\n") % ("%s", notify_code)
    path = os.path.join(folder, "notify-send")
    open(path, "w", encoding="utf-8").write(script)
    os.chmod(path, 0o755)
    if with_gdbus:
        script = "#!/bin/sh\nprintf 'gdbus %s\\n' \"$*\" >> \"$QAREEB_NOTIFY_LOG\"\nexit 0\n"
        path = os.path.join(folder, "gdbus")
        open(path, "w", encoding="utf-8").write(script)
        os.chmod(path, 0o755)
    return folder


def read_log(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return [line for line in handle.read().splitlines() if line.strip()]
    except OSError:
        return []


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def launch(bin_dir, home, folder, port, extra=()):
    env = dict(os.environ, HOME=home, QAREEB_NOTIFY_LOG=os.path.join(home, LOG_NAME),
               PATH=bin_dir + ":" + os.environ.get("PATH", ""))
    gui = subprocess.Popen(
        [sys.executable, GUI, "--no-browser", "--port", str(port), "--name", "لابتوب إبراهيم",
         "--dir", folder, "--ftp-port", "2227"] + list(extra),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in gui.stdout], daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    deadline = time.time() + 20
    while time.time() < deadline:
        if any("Qareeb window: http://127.0.0.1:%d/" % port in line for line in lines):
            break
        time.sleep(0.05)
    if not any("Qareeb window" in line for line in lines):
        raise AssertionError("the window did not start on port %d: %s" % (port, "".join(lines)))
    return gui, base, lines, os.path.join(home, LOG_NAME)


def stop(gui):
    gui.terminate()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()


def wait_log(path, wanted, seconds=6.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        lines = read_log(path)
        if any(wanted in line for line in lines):
            return lines
        time.sleep(0.05)
    return read_log(path)


def ensure_link(base, phone, seconds=12.0):
    """The phone needs a live session before it can send anything in."""
    post_json(base + "/api/reconnect", {"peer": phone.device_id})
    deadline = time.time() + seconds
    while time.time() < deadline:
        if phone.sock is not None:
            return True
        time.sleep(0.05)
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8898)
    args = parser.parse_args()

    base_dir = tempfile.mkdtemp(prefix="qareeb-notify-")
    home = os.path.join(base_dir, "home")
    folder = os.path.join(base_dir, "laptop")
    os.makedirs(home)
    os.makedirs(folder)
    phone = Phone(device_id="phone0003", name="هاتف سارة")

    # ---- a call while the window is not in front -------------------------
    gui, base, lines, log = launch(make_bin(os.path.join(base_dir, "bin")), home, folder, free_port())
    wait_state(base, lambda s: any(p["id"] == phone.device_id for p in s.get("peers", [])), 15)
    check("the window opens a link to the phone", ensure_link(base, phone))
    phone.send(CALL_INVITE, {"video": False})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    shown = wait_log(log, "مكالمة صوت")
    check("an incoming call notifies when the window is elsewhere",
          any("مكالمة صوت" in line and "هاتف سارة" in line for line in shown), shown)
    phone.send(CALL_END, {})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "idle", 8)

    # ---- the same call while the window is in front ----------------------
    post_json(base + "/api/focus", {"focused": True})
    before = len(read_log(log))
    phone.send(CALL_INVITE, {"video": True})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    time.sleep(1.2)
    check("no notification while he is looking at the window", len(read_log(log)) == before,
          read_log(log)[before:])
    phone.send(CALL_END, {})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "idle", 8)

    # ---- a file arriving in the background -------------------------------
    post_json(base + "/api/focus", {"focused": False})
    blob = os.urandom(9_000)
    send_json(phone.sock, FILE_START, {"id": "n1", "name": "فاتورة.pdf", "size": len(blob),
                                       "mime": "application/pdf", "have": 0})
    send_frame(phone.sock, FILE_CHUNK, blob)
    send_frame(phone.sock, FILE_END, b"n1")
    shown = wait_log(log, "وصل ملف")
    check("a file that lands in the background notifies",
          any("وصل ملف" in line and "فاتورة.pdf" in line for line in shown), shown)
    check("the notification carries the app name and the text",
          any(line.startswith("notify-send") and "-a" in line for line in shown), shown)
    stop(gui)

    # ---- the toggle and the command line both silence it -----------------
    home2 = os.path.join(base_dir, "home-off")
    folder2 = os.path.join(base_dir, "laptop-off")
    os.makedirs(home2)
    os.makedirs(folder2)
    gui, base, lines, log = launch(make_bin(os.path.join(base_dir, "bin")), home2, folder2,
                                   free_port(), extra=("--no-notifications",))
    wait_state(base, lambda s: any(p["id"] == phone.device_id for p in s.get("peers", [])), 15)
    ensure_link(base, phone)
    phone.send(CALL_INVITE, {"video": False})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    time.sleep(1.2)
    check("--no-notifications keeps the desktop quiet", read_log(log) == [], read_log(log))
    phone.send(CALL_END, {})
    stop(gui)

    # ---- when notify-send fails, the session bus is asked -----------------
    home3 = os.path.join(base_dir, "home-bus")
    folder3 = os.path.join(base_dir, "laptop-bus")
    os.makedirs(home3)
    os.makedirs(folder3)
    bin_dir = make_bin(os.path.join(base_dir, "bin-bus"), notify_code=1, with_gdbus=True)
    gui, base, lines, log = launch(bin_dir, home3, folder3, free_port())
    wait_state(base, lambda s: any(p["id"] == phone.device_id for p in s.get("peers", [])), 15)
    ensure_link(base, phone)
    phone.send(CALL_INVITE, {"video": False})
    wait_state(base, lambda s: s.get("call", {}).get("state") == "incoming", 8)
    shown = wait_log(log, "gdbus call")
    check("a missing notify-send falls through to the session bus",
          any(line.startswith("gdbus call") and "org.freedesktop.Notifications.Notify" in line
              for line in shown), shown)
    check("the bus call carries the caller text",
          any("مكالمة صوت" in line for line in shown), shown)
    phone.send(CALL_END, {})
    stop(gui)

    phone.stop()
    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
