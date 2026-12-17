#!/usr/bin/env python3
"""Files panel test for the Qareeb desktop window.

The panel browses the phone's folders and pulls files with no per-file prompt once
the phone trusts the laptop. The frames for that are still being added to the
Android side, so this test runs the same panel against --files-demo, a local folder
standing in for the phone: the panel, the destination folder, the trust flow and
the writing of the files are the real ones.

Run:  python3 linux/tests/files_test.py
"""

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)
GUI = os.path.join(LINUX, "qareeb_gui.py")
checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def free_port():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def post_json(url, payload):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode() or "{}"
        try:
            return {"error": json.loads(body).get("error", body)}
        except ValueError:
            return {"error": body}


def get(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode())


def start_gui(port, env, *extra):
    proc = subprocess.Popen([sys.executable, GUI, "--no-browser", "--port", str(port),
                             "--name", "لابتوب إبراهيم"] + list(extra),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in proc.stdout], daemon=True).start()
    deadline = time.time() + 20
    while time.time() < deadline:
        if any("Qareeb window" in line for line in lines):
            return proc, lines
        time.sleep(0.05)
    return proc, lines


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--plain-port", type=int, default=0)
    args = parser.parse_args()
    if not args.port:
        args.port = free_port()
    if not args.plain_port:
        args.plain_port = free_port()

    base = tempfile.mkdtemp(prefix="qareeb-files-")
    home = os.path.join(base, "home")
    phone = os.path.join(base, "phone")
    dest = os.path.join(base, "landing", "nested")   # does not exist yet on purpose
    os.makedirs(home)
    os.makedirs(os.path.join(phone, "صور", "الرحلة"))
    with open(os.path.join(phone, "تقرير.pdf"), "wb") as handle:
        handle.write(os.urandom(120_000))
    with open(os.path.join(phone, "صور", "صورة-1.jpg"), "wb") as handle:
        handle.write(b"first image")
    with open(os.path.join(phone, "صور", "الرحلة", "شاطئ.jpg"), "wb") as handle:
        handle.write(b"beach")
    with open(os.path.join(phone, ".مخفي"), "wb") as handle:
        handle.write(b"hidden")

    env = dict(os.environ, HOME=home)
    gui, lines = start_gui(args.port, env, "--files-demo", phone, "--files-dest", dest)
    check("the window starts with the files panel", any("Qareeb window" in line for line in lines),
          "".join(lines))
    url = "http://127.0.0.1:%d" % args.port

    state = get(url + "/api/state")
    files = state.get("files", {})
    check("the files panel reports itself wired in demo mode",
          files.get("wired") is True and files.get("demo") is True, files)
    check("the destination folder is the one it was given",
          files.get("dest") == dest, files.get("dest"))

    listing = post_json(url + "/api/files/list", {"path": ""})
    names = [e["name"] for e in listing.get("entries", [])]
    check("the phone's folder lists folders first and hides dotfiles",
          names[:1] == ["صور"] and "تقرير.pdf" in names and ".مخفي" not in names, names)
    folder = [e for e in listing.get("entries", []) if e["name"] == "صور"][0]
    report = [e for e in listing.get("entries", []) if e["name"] == "تقرير.pdf"][0]
    check("a folder is marked as a folder and a file carries its size",
          folder["dir"] is True and report["dir"] is False and report["size"] == 120_000,
          (folder, report))

    inner = post_json(url + "/api/files/list", {"path": "صور"})
    check("opening a folder lists what is inside it",
          [e["name"] for e in inner.get("entries", [])] == ["الرحلة", "صورة-1.jpg"],
          inner.get("entries"))
    check("the parent path is reported so the panel can go up", inner.get("parent") == "", inner)

    outside = post_json(url + "/api/files/list", {"path": "../../etc"})
    check("a path that climbs out of the phone's folder is refused", "error" in outside, outside)

    early = post_json(url + "/api/files/pull", {"paths": ["تقرير.pdf"], "dest": dest})
    check("pulling before the phone trusts the laptop is refused", "error" in early, early)

    trust = post_json(url + "/api/files/trust", {"action": "status"})
    check("the panel knows the laptop is not trusted yet",
          trust.get("trust", {}).get("trusted") is False, trust)
    requested = post_json(url + "/api/files/trust", {"action": "request"})
    check("asking to be trusted puts it in a waiting state",
          requested.get("trust", {}).get("pending") is True, requested)
    check("the waiting state names the laptop and a fingerprint in the phone's format",
          requested.get("trust", {}).get("name") == "لابتوب إبراهيم"
          and re.fullmatch(r"[0-9A-F]{4}-[0-9A-F]{4}",
                           requested.get("trust", {}).get("fingerprint", "") or "") is not None,
          requested)

    deadline = time.time() + 8
    trusted = False
    while time.time() < deadline:
        if post_json(url + "/api/files/trust", {"action": "status"}).get("trust", {}).get("trusted"):
            trusted = True
            break
        time.sleep(0.2)
    check("the phone's approval turns the laptop trusted", trusted)

    pulled = post_json(url + "/api/files/pull",
                       {"paths": ["تقرير.pdf", "صور/صورة-1.jpg"], "dest": dest})
    check("pulling two files starts two transfers and creates the folder",
          pulled.get("count") == 2 and os.path.isdir(dest), pulled)

    deadline = time.time() + 15
    landed = {}
    while time.time() < deadline:
        done = [t for t in get(url + "/api/state")["files"]["transfers"] if t["state"] == "done"]
        landed = {t["name"]: t for t in done}
        if len(landed) == 2:
            break
        time.sleep(0.2)
    check("both files arrive in the folder he picked", len(landed) == 2, landed)
    same = (open(os.path.join(dest, "تقرير.pdf"), "rb").read()
            == open(os.path.join(phone, "تقرير.pdf"), "rb").read())
    check("the bytes on the laptop are the bytes on the phone", same)
    check("no .part file is left behind",
          not any(n.endswith(".part") for n in os.listdir(dest)), os.listdir(dest))
    check("the transfer record carries the destination and the size",
          all(t["dest"] == dest and t["size"] > 0 for t in landed.values()), landed)

    post_json(url + "/api/files/pull", {"paths": ["تقرير.pdf"], "dest": dest})
    deadline = time.time() + 12
    second = ""
    while time.time() < deadline:
        if os.path.exists(os.path.join(dest, "تقرير (2).pdf")):
            second = os.path.join(dest, "تقرير (2).pdf")
            break
        time.sleep(0.2)
    check("pulling the same name again never overwrites the first copy", bool(second),
          os.listdir(dest))

    dirs = post_json(url + "/api/files/dirs", {"path": home})
    check("the folder picker lists the laptop's own folders",
          dirs.get("path") == home and isinstance(dirs.get("dirs"), list), dirs)

    deeper = post_json(url + "/api/files/pull", {"paths": ["صور/الرحلة/شاطئ.jpg"],
                                                "dest": os.path.join(base, "fresh")})
    deadline = time.time() + 10
    while time.time() < deadline and not os.path.exists(os.path.join(base, "fresh", "شاطئ.jpg")):
        time.sleep(0.2)
    check("a file from a nested folder lands in a brand new folder",
          os.path.exists(os.path.join(base, "fresh", "شاطئ.jpg")), deeper)

    revoked = post_json(url + "/api/files/trust", {"action": "revoke"})
    blocked = post_json(url + "/api/files/pull", {"paths": ["تقرير.pdf"], "dest": dest})
    check("revoking trust stops further pulls",
          revoked.get("trust", {}).get("trusted") is False and "error" in blocked, blocked)
    stop(gui)

    # ---- with no phone protocol in the build, the panel must say so ----------
    plain_home = os.path.join(base, "home2")
    os.makedirs(plain_home)
    gui2, lines2 = start_gui(args.plain_port, dict(os.environ, HOME=plain_home))
    check("a normal run starts", any("Qareeb window" in line for line in lines2), "".join(lines2))
    url2 = "http://127.0.0.1:%d" % args.plain_port
    plain = get(url2 + "/api/state").get("files", {})
    check("a normal run reports the panel wired and waiting for a phone",
          plain.get("wired") is True and plain.get("trust", {}).get("connected") is False, plain)
    refused = post_json(url2 + "/api/files/list", {"path": ""})
    check("browsing with no phone connected asks him to connect one",
          "error" in refused and "الموبايل" in refused.get("error", ""), refused)
    stop(gui2)

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
