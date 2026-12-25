#!/usr/bin/env python3
"""Resume test: a pull that was stopped half way continues, it does not start over.

A real Qareeb FTP server serves a file bigger than one chunk. The first pull is
stopped after a few chunks, which leaves a .part on disk. The second pull is
handed the same job, and what is checked is that it asked the server to start at
the byte the .part reached (REST), that the file that lands is whole, and that
its SHA-256 is the original's.

Run:  python3 linux/tests/transfer_resume_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time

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
gui_mod = load_module("qareeb_gui_mod", "qareeb_gui.py")

base = tempfile.mkdtemp(prefix="qareeb-resume-pull-")
phone_dir = os.path.join(base, "phone")
arrived = os.path.join(base, "arrived")
os.makedirs(phone_dir)
os.makedirs(arrived)

DATA = bytes(range(256)) * 900          # 230400 bytes, several chunks
with open(os.path.join(phone_dir, "big.bin"), "wb") as handle:
    handle.write(DATA)
EXPECTED = tf.sha256_file(os.path.join(phone_dir, "big.bin"))

server = core.FtpServer(phone_dir, port=0, quiet=True)
port = server.start()


class Window(gui_mod.App):
    """Only what the pull needs, borrowed from the real class."""

    log = []

    def __init__(self, folder):
        self.recv = folder

    def settings_login(self):
        return None, None

    def log_event(self, text, key=None, **args):
        Window.log.append(text)


window = Window(arrived)
job = tf.Job("big.bin", os.path.join(arrived, "big.bin"), len(DATA), "in", None,
             "/big.bin", "dev-phone")

# -- first attempt: stop after a few chunks ---------------------------------
seen = []
state = {"stop": False}


def first_progress(done, size=None):
    seen.append(done)
    if done >= 3 * 32768:
        state["stop"] = True


first = gui_mod.App._pull_one(window, job, "127.0.0.1", port, None, None,
                              first_progress, lambda: state["stop"])
part = os.path.join(arrived, "big.bin.part")
check("a stopped pull says it paused instead of finishing",
      first.get("paused") is True, first)
check("it leaves a .part file with the bytes that arrived",
      os.path.isfile(part) and os.path.getsize(part) >= 3 * 32768,
      os.path.getsize(part) if os.path.isfile(part) else "missing")
check("nothing is called big.bin before it is complete",
      not os.path.isfile(os.path.join(arrived, "big.bin")))
offset = os.path.getsize(part)

# -- second attempt: the same job, continued --------------------------------
resume_seen = []
second = gui_mod.App._pull_one(window, job, "127.0.0.1", port, None, None,
                               lambda done, size=None: resume_seen.append(done),
                               lambda: False)
landed = os.path.join(arrived, "big.bin")
check("the resumed pull finishes the file", os.path.isfile(landed), second)
check("progress starts from where the part stopped, not from zero",
      resume_seen and resume_seen[0] == offset, resume_seen[:3])
check("the file that lands is exactly the original, byte for byte",
      os.path.isfile(landed) and open(landed, "rb").read() == DATA)
check("and its SHA-256 matches the original",
      tf.sha256_file(landed) == EXPECTED)
check("the .part is gone once the file is whole", not os.path.isfile(part))

# -- a second file with the same name, and the same file asked for again ----
# The queue used to write over whatever held that name, so pulling IMG_1.jpg from
# two folders on the phone kept only the second one.
other = bytes(range(256)) * 400
os.makedirs(os.path.join(phone_dir, "two"), exist_ok=True)
with open(os.path.join(phone_dir, "two", "big.bin"), "wb") as handle:
    handle.write(other)
twin = os.path.join(base, "twin")
os.makedirs(twin)
twin_window = Window(twin)
first_twin = gui_mod.App._pull_one(twin_window, tf.Job("big.bin", os.path.join(twin, "big.bin"),
                                                      len(DATA), "in", None, "/big.bin", "dev"),
                                   "127.0.0.1", port, None, None, lambda done, size=None: None,
                                   lambda: False)
second_twin = gui_mod.App._pull_one(twin_window, tf.Job("big.bin", os.path.join(twin, "big.bin"),
                                                        len(other), "in", None, "/two/big.bin", "dev"),
                                    "127.0.0.1", port, None, None, lambda done, size=None: None,
                                    lambda: False)
check("two phone files that share a name both survive in the queue",
      first_twin.get("path") != second_twin.get("path")
      and open(first_twin["path"], "rb").read() == DATA
      and open(second_twin["path"], "rb").read() == other,
      (first_twin, second_twin))
check("the second one is numbered beside the first",
      "(2)" in os.path.basename(second_twin.get("path", "")), second_twin)
again_twin = gui_mod.App._pull_one(twin_window, tf.Job("big.bin", os.path.join(twin, "big.bin"),
                                                       len(DATA), "in", None, "/big.bin", "dev"),
                                   "127.0.0.1", port, None, None, lambda done, size=None: None,
                                   lambda: False)
check("asking for a file that is already here finishes the job without copying it again",
      again_twin.get("already") is True and len(os.listdir(twin)) == 2, (again_twin, os.listdir(twin)))

# -- a stale part that does not belong to this file -------------------------
# The offset on disk is trusted for resuming, so a .part left by something else
# produces a file that does not hash to the original. That is what the hash check
# is for: the job must fail, not pass a wrong file.
stale_dir = os.path.join(base, "stale")
os.makedirs(stale_dir)
with open(os.path.join(stale_dir, "big.bin.part"), "wb") as handle:
    handle.write(b"\0" * 1000)

stale_window = Window(stale_dir)
stale_job = tf.Job("big.bin", os.path.join(stale_dir, "big.bin"), len(DATA), "in", None,
                   "/big.bin", "dev-phone")
queue = tf.TransferQueue(runner=lambda job, progress, stop: gui_mod.App._pull_one(
    stale_window, job, "127.0.0.1", port, None, None, progress, stop))
queued = queue.add("big.bin", os.path.join(stale_dir, "big.bin"), size=len(DATA),
                   direction="in", expected_sha256=EXPECTED, remote_path="/big.bin",
                   peer="dev-phone")
deadline = time.time() + 15
row = None
while time.time() < deadline:
    row = queue.get(queued["id"])
    if row and row["state"] in ("done", "failed"):
        break
    time.sleep(0.05)
check("a stale part that resumes into a wrong file fails the hash check",
      row and row["state"] == "failed" and "hash" in (row.get("error") or ""), row)

# -- the other direction: an upload that was stopped continues --------------
upload_dir = os.path.join(base, "upload")
os.makedirs(upload_dir)
source = os.path.join(base, "out.bin")
with open(source, "wb") as handle:
    handle.write(DATA)

upload_window = Window(upload_dir)
upload_job = tf.Job("out.bin", source, len(DATA), "out", None, "/out.bin", "dev-phone")
up_seen = []
up_state = {"stop": False}


def up_progress(done, size=None):
    up_seen.append(done)
    if done >= 3 * 65536:
        up_state["stop"] = True


first_up = gui_mod.App._push_one(upload_window, upload_job, "127.0.0.1", port, None, None,
                                 up_progress, lambda: up_state["stop"])
check("a stopped upload says it paused", first_up.get("paused") is True, first_up)
half = os.path.join(phone_dir, "out.bin")
check("the bytes that did arrive are on the phone", os.path.isfile(half), first_up)
check("but not the whole file yet", os.path.getsize(half) < len(DATA), os.path.getsize(half))

upload_job.done = os.path.getsize(half)
second_seen = []
second_up = gui_mod.App._push_one(upload_window, upload_job, "127.0.0.1", port, None, None,
                                  lambda done, size=None: second_seen.append(done), lambda: False)
check("the resumed upload starts from what the phone already has",
      second_seen and second_seen[0] >= upload_job.done, second_seen[:3])
check("the phone ends up with exactly the original file",
      open(half, "rb").read() == DATA)
check("and its SHA-256 matches", tf.sha256_file(half) == EXPECTED)

server.stop()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
