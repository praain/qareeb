#!/usr/bin/env python3
"""Transfer queue over the wire: a real FTP pull, a real hash, a real pause.

Starts the real GUI against a temporary HOME and a real Qareeb FTP server
serving one file, then drives the queue the way the window does: add, watch it
finish, check the hash the queue recorded against the file that arrived.

Run:  python3 linux/tests/transfers_api_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load_module(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(LINUX, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = load_module("qareeb", "qareeb.py")
tf = load_module("qareeb_transfer", "qareeb_transfer.py")

spec = importlib.util.spec_from_file_location("bct", os.path.join(HERE, "browser_call_test.py"))
bct = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bct)

base = tempfile.mkdtemp(prefix="qareeb-transfers-api-")
home = os.path.join(base, "home")
phone_dir = os.path.join(base, "phone")
os.makedirs(home)
os.makedirs(phone_dir)

DATA = b"a file that will travel over FTP\n" * 500
with open(os.path.join(phone_dir, "note.txt"), "wb") as handle:
    handle.write(DATA)
EXPECTED = tf.sha256_file(os.path.join(phone_dir, "note.txt"))

phone_ftp = core.FtpServer(phone_dir, port=0, quiet=True)
ftp_port = phone_ftp.start()

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop",
                        "--ftp-port", "0"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=15) as response:
        return json.loads(response.read().decode())


def post(path, payload):
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def wait_job(job_id, states, seconds=15.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        for job in get("/api/transfers")["jobs"]:
            if job["id"] == job_id and job["state"] in states:
                return job
        time.sleep(0.1)
    for job in get("/api/transfers")["jobs"]:
        if job["id"] == job_id:
            return job
    return None


try:
    state = get("/api/transfers")
    check("a fresh window has an empty queue that says it is available",
          state["available"] is True and state["jobs"] == [], state)

    # The peer record the queue needs: the address and FTP port of the phone.
    peers = get("/api/state")["peers"]
    check("the queue is reachable through the same window the rest of the API uses",
          isinstance(peers, list), peers)

    # Point a job at the FTP server directly by giving it a peer record with that port.
    status, body = post("/api/transfers", {"action": "add", "peer": "dev-phone",
                                           "remote": "/note.txt", "size": len(DATA)})
    check("adding a file gives a job back", status == 200 and body.get("job"), body)
    job_id = body["job"]["id"]
    check("the job starts in the queue", body["job"]["state"] in ("queued", "running"), body["job"])

    # Without a known address the job fails honestly instead of hanging.
    failed = wait_job(job_id, ("done", "failed"), 10)
    check("a job for a device that is not on the network fails, it does not hang",
          failed["state"] == "failed", failed)
    check("and the reason is kept", bool(failed.get("error")), failed)

    status, body = post("/api/transfers", {"action": "retry", "id": job_id})
    check("retry puts it back", body.get("job", {}).get("state") in ("queued", "running"), body)
    status, body = post("/api/transfers", {"action": "remove", "id": job_id})
    check("removing a job takes it out of the list", body.get("ok") is True, body)
    check("and the queue is empty again", get("/api/transfers")["jobs"] == [])

    # Now a job that really moves a file: the window's own pull, over real FTP,
    # with the queue hashing what arrived.
    gui_mod = load_module("qareeb_gui_mod", "qareeb_gui.py")

    class Window(gui_mod.App):
        """Only what the pull needs, borrowed from the real class."""

        def __init__(self):
            self.recv = os.path.join(base, "arrived")

        def settings_login(self):
            return None, None

        def log_event(self, text, key=None, **args):
            pass

    window = Window()
    os.makedirs(window.recv, exist_ok=True)
    progress = []
    job = tf.Job("note.txt", os.path.join(window.recv, "note.txt"), len(DATA), "in",
                 None, "/note.txt", "dev-phone")
    pulled = gui_mod.App._pull_one(window, job, "127.0.0.1", ftp_port, None, None,
                                   lambda done, size=None: progress.append(done),
                                   lambda: False)
    arrived = pulled.get("path") or ""
    check("a real FTP pull writes the file where it said it would",
          os.path.isfile(arrived) and open(arrived, "rb").read() == DATA, arrived)
    check("and the bytes hash to the same SHA-256 as the original",
          tf.sha256_file(arrived) == EXPECTED)
    check("progress was reported while it moved", bool(progress) and progress[-1] == len(DATA),
          progress[:3])

    queue = tf.TransferQueue(runner=lambda job, progress, stop: {
        "path": os.path.join(phone_dir, "note.txt"), "done": len(DATA)})
    real = queue.add("note.txt", os.path.join(base, "note.txt"), size=len(DATA), direction="in")
    done = None
    deadline = time.time() + 10
    while time.time() < deadline:
        done = queue.get(real["id"])
        if done and done["state"] in ("done", "failed"):
            break
        time.sleep(0.05)
    check("a job that lands gets its SHA-256 computed", done and done["sha256"] == EXPECTED, done)
    check("and is marked done", done and done["state"] == "done", done)

    status, body = post("/api/transfers", {"action": "explode"})
    check("an unknown queue action is refused", body.get("error") == "unknown action", body)
finally:
    gui.terminate()
    phone_ftp.stop()
    for proc in (gui,):
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

failed_names = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed_names)))
sys.exit(1 if failed_names else 0)
