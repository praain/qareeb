#!/usr/bin/env python3
"""End-to-end test for the Qareeb desktop window.

Starts a second Qareeb client as the "phone", then drives the window through its
own HTTP API the way the buttons do: pick the device, send a message, send a
file, list the phone's FTP folder and pull a file. Finally it takes a screenshot
of the window with headless Chrome.

Run:  python3 linux/tests/gui_test.py [--screenshot /path/out.png]
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)
CLIENT = os.path.join(LINUX, "qareeb.py")
GUI = os.path.join(LINUX, "qareeb_gui.py")
checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-900:]))


def free_port():
    import socket
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def start(cmd, env=None):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, env=env, stdin=subprocess.PIPE)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in proc.stdout], daemon=True).start()
    return proc, lines


def wait_for(lines, text, seconds=15):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(text in line for line in lines):
            return True
        time.sleep(0.05)
    return False


def get(url):
    with urllib.request.urlopen(url, timeout=20) as response:
        return json.loads(response.read().decode())


def post_json(url, payload):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode())


def post_file(url, path, field="file"):
    boundary = "----qareebtest"
    name = os.path.basename(path)
    with open(path, "rb") as handle:
        content = handle.read()
    body = (("--%s\r\n" % boundary).encode()
            + ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (field, name)).encode()
            + b"Content-Type: application/octet-stream\r\n\r\n" + content
            + ("\r\n--%s--\r\n" % boundary).encode())
    request = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", default="")
    parser.add_argument("--screenshot-admin", default="")
    parser.add_argument("--port", type=int, default=8899)
    args = parser.parse_args()

    base = tempfile.mkdtemp(prefix="qareeb-gui-")
    install_home = os.path.join(base, "install-home")
    os.makedirs(install_home)
    installer = subprocess.run(["/bin/sh", os.path.join(LINUX, "install.sh")], capture_output=True,
                               text=True, env=dict(os.environ, HOME=install_home))
    installed_gui = os.path.join(install_home, ".local", "bin", "qareeb-gui")
    version = subprocess.run([installed_gui, "--version"], capture_output=True, text=True,
                             env=dict(os.environ, HOME=install_home))
    check("the installed copy starts from ~/.local/bin (no .py suffix)",
          installer.returncode == 0 and version.returncode == 0
          and version.stdout.strip() == "qareeb-gui 0.2.0",
          installer.stdout + installer.stderr + version.stdout + version.stderr)

    # A module missing from the install does not crash the window: its loader
    # returns None and that one feature quietly goes away. That is how the
    # installer once shipped two of the six modules and still "worked".
    import re
    source_text = open(GUI, encoding="utf-8").read()
    needed = sorted(set(re.findall(r"import (qareeb_[a-z_]+)", source_text)))
    installed_dir = os.path.dirname(installed_gui)
    present = set(os.listdir(installed_dir))
    missing = [name + ".py" for name in needed if (name + ".py") not in present]
    check("the install brings every module the window imports (%d of them)" % len(needed),
          len(needed) >= 6 and not missing, (needed, missing))

    # And the modules it brought actually load, read through the app itself.
    probe_port = free_port()
    probe = subprocess.Popen([installed_gui, "--no-browser", "--port", str(probe_port),
                              "--name", "clean install"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             env=dict(os.environ, HOME=install_home))
    live = {}
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                live = {"secure": get("http://127.0.0.1:%d/api/secure" % probe_port),
                        "devices": get("http://127.0.0.1:%d/api/devices" % probe_port),
                        "transfers": get("http://127.0.0.1:%d/api/transfers" % probe_port)}
                break
            except Exception:
                time.sleep(0.4)
    finally:
        probe.terminate()
        try:
            probe.wait(timeout=5)
        except subprocess.TimeoutExpired:
            probe.kill()
    check("a clean install has its TLS identity, registry, transfer queue and events",
          bool((live.get("secure") or {}).get("available"))
          and bool((live.get("devices") or {}).get("available"))
          and bool((live.get("transfers") or {}).get("available")),
          json.dumps(live, ensure_ascii=False)[:500])
    phone_dir = os.path.join(base, "phone")
    laptop_dir = os.path.join(base, "laptop")
    os.makedirs(phone_dir)
    os.makedirs(laptop_dir)
    open(os.path.join(phone_dir, "من-الموبايل.txt"), "wb").write(b"file on the phone\n")

    phone, phone_lines = start([sys.executable, CLIENT, "chat", "--name", "هاتف سارة", "--dir", phone_dir])
    check("the phone side starts", wait_for(phone_lines, "waiting for the phone"))

    env = dict(os.environ, HOME=os.path.join(base, "home"))
    os.makedirs(env["HOME"])
    gui, gui_lines = start([sys.executable, GUI, "--no-browser", "--port", str(args.port),
                            "--name", "لابتوب إبراهيم", "--dir", laptop_dir,
                            "--ftp-port", "2223"], env=env)
    check("the window process starts", wait_for(gui_lines, "Qareeb window"))
    base_url = "http://127.0.0.1:%d" % args.port

    state = None
    deadline = time.time() + 15
    while time.time() < deadline:
        state = get(base_url + "/api/state")
        if state.get("peers"):
            break
        time.sleep(0.3)
    peers = (state or {}).get("peers") or []
    check("the window lists the phone with an online dot",
          bool(peers) and peers[0]["name"] == "هاتف سارة" and peers[0]["online"],
          json.dumps(peers, ensure_ascii=False))
    peer_id = peers[0]["id"] if peers else ""

    check("the window runs its own FTP server and shows the address",
          bool((state or {}).get("ftp", {}).get("url")) and ":2223/" in (state or {})["ftp"]["url"],
          json.dumps((state or {}).get("ftp"), ensure_ascii=False))

    post_json(base_url + "/api/send", {"peer": peer_id, "text": "أهلاً من الشباك"})
    check("a message typed in the window reaches the phone",
          wait_for(phone_lines, "أهلاً من الشباك"), "".join(phone_lines[-8:]))

    local = os.path.join(base, "تقرير.pdf")
    open(local, "wb").write(os.urandom(45000))
    result = post_file(base_url + "/api/file?peer=" + peer_id, local)
    deadline = time.time() + 20
    landed = ""
    while time.time() < deadline and not landed:
        for name in os.listdir(phone_dir):
            path = os.path.join(phone_dir, name)
            if os.path.getsize(path) == 45000:
                landed = path
        time.sleep(0.2)
    check("the send-file button delivers the file to the phone",
          bool(landed) and open(landed, "rb").read() == open(local, "rb").read(), result)

    files = post_json(base_url + "/api/ftp/list", {"peer": peer_id})
    names = [entry.get("name") for entry in files.get("files", [])]
    check("the files tab lists the phone's FTP folder", "من-الموبايل.txt" in names, files)
    check("every entry says whether it is a folder, so a folder can be opened",
          bool(files.get("files")) and all("dir" in entry and "path" in entry
                                           for entry in files["files"]), files)
    pulled = post_json(base_url + "/api/ftp/get", {"peer": peer_id, "path": "من-الموبايل.txt"})
    check("downloading from the phone's FTP works",
          os.path.isfile(os.path.join(laptop_dir, "من-الموبايل.txt")), pulled)

    phone.stdin.write("/to لابتوب إبراهيم\n")
    phone.stdin.flush()
    if wait_for(phone_lines, "now talking to لابتوب إبراهيم"):
        phone.stdin.write("تمام، وصلت\n")
        phone.stdin.flush()
    time.sleep(0.8)

    post_json(base_url + "/api/settings", {"name": "لابتوب إبراهيم", "ftp_on": True,
                                           "ftp_port": 2223, "phone_user": "qareeb", "phone_pin": "4321"})
    after = get(base_url + "/api/state")
    check("settings save from the window", after["settings"]["phone_pin"] == "4321", after["settings"])
    check("saving settings leaves the FTP server running", after["ftp"]["on"], after["ftp"])

    admin = get(base_url + "/api/state")
    peer_info = (admin.get("peers") or [{}])[0]
    check("admin view has the device details it needs",
          bool(peer_info.get("port")) and bool(peer_info.get("host")) and admin.get("protocol") == "QRB1 v1"
          and "seen" in peer_info and peer_info.get("ftp_port") and "rtt_ms" in peer_info
          and "connected_at" in peer_info, json.dumps(peer_info, ensure_ascii=False))

    pulled = post_json(base_url + "/api/ftp/pullall", {"peer": peer_id})
    check("pull-all copies the phone's files without a prompt on the phone",
          pulled.get("count", 0) >= 1 and os.path.isfile(os.path.join(laptop_dir, "من-الموبايل.txt")), pulled)

    try:
        post_json(base_url + "/api/open", {"path": "/etc/passwd"})
        outside_blocked = False
    except Exception:
        outside_blocked = True
    check("opening a file outside the receive folder is refused", outside_blocked)
    try:
        opened = post_json(base_url + "/api/open", {"path": os.path.join(laptop_dir, "من-الموبايل.txt")})
        open_ok = bool(opened.get("ok"))
    except Exception as exc:
        open_ok = "برنامج" in str(exc)
    check("a received file can be opened from the list", open_ok)

    disconnect = post_json(base_url + "/api/disconnect", {"peer": peer_id})
    after_disconnect = get(base_url + "/api/state")
    still_connected = any(p["id"] == peer_id and p["connected"] for p in after_disconnect["peers"])
    check("the disconnect button drops the link", bool(disconnect.get("ok")) and not still_connected,
          json.dumps(after_disconnect["peers"], ensure_ascii=False))

    post_json(base_url + "/api/send", {"peer": peer_id, "text": "بعد الفصل"})
    check("sending after a disconnect reconnects on its own", wait_for(phone_lines, "بعد الفصل", 10))

    log_text = " | ".join(item["text"] for item in after_disconnect.get("log", []))
    check("the connection and transfer log has entries", "اتصال" in log_text and "ملف" in log_text, log_text)

    final = get(base_url + "/api/state")
    check("the window shows the reply that came back from the phone",
          any(item.get("text") == "تمام، وصلت" and not item.get("mine")
              for item in (final.get("chats", {}).get(peer_id) or [])),
          json.dumps(final.get("chats", {}).get(peer_id), ensure_ascii=False))

    if args.screenshot:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if chrome:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                            "--window-size=1180,800", "--virtual-time-budget=4000",
                            "--screenshot=" + args.screenshot, base_url + "/"],
                           capture_output=True, timeout=90)
            if args.screenshot_admin:
                subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
                                "--hide-scrollbars", "--window-size=1180,800",
                                "--virtual-time-budget=5000",
                                "--screenshot=" + args.screenshot_admin, base_url + "/#admin"],
                               capture_output=True, timeout=90)
                check("admin screenshot written", os.path.isfile(args.screenshot_admin))
            check("screenshot written", os.path.isfile(args.screenshot) and
                  os.path.getsize(args.screenshot) > 10000, args.screenshot)
        else:
            check("screenshot written", False, "no chrome in this environment")

    gui.terminate()
    phone.stdin.write("/quit\n")
    phone.stdin.flush()
    try:
        phone.wait(timeout=10)
    except subprocess.TimeoutExpired:
        phone.kill()
    try:
        gui.wait(timeout=10)
    except subprocess.TimeoutExpired:
        gui.kill()

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
