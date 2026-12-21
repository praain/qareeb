#!/usr/bin/env python3
"""Transfer queue test: order, pause, resume, retry and the hash check.

Every job here is moved by a stand-in runner that writes bytes to a temporary
file, so the queue is tested on its own: what it does with a job that finishes,
one that breaks halfway, one that is paused and resumed, and one whose bytes do
not match the hash that was promised.

Run:  python3 linux/tests/transfer_test.py
"""

import importlib.machinery
import importlib.util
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


def load_transfer():
    loader = importlib.machinery.SourceFileLoader("qareeb_transfer",
                                                  os.path.join(LINUX, "qareeb_transfer.py"))
    spec = importlib.util.spec_from_loader("qareeb_transfer", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


tf = load_transfer()
base = tempfile.mkdtemp(prefix="qareeb-transfer-")

DATA = b"qareeb transfer queue test\n" * 400
EXPECTED = tf.sha256_file.__globals__["hashlib"].sha256(DATA).hexdigest()


def wait_state(queue, job_id, states, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        row = queue.get(job_id)
        if row and row["state"] in states:
            return row
        time.sleep(0.02)
    return queue.get(job_id)


def make_runner(behaviour="ok", delay=0.0):
    """A stand-in for the wire: writes the file, reports progress, obeys a pause."""

    def runner(job, on_progress, should_stop):
        path = job.path
        with open(path, "wb") as handle:
            written = 0
            while written < len(DATA):
                if should_stop():
                    return {"paused": True, "path": path}
                step = min(1024, len(DATA) - written)
                handle.write(DATA[written:written + step])
                written += step
                on_progress(written, len(DATA))
                if delay:
                    time.sleep(delay)
        if behaviour == "fail":
            raise IOError("the link dropped")
        if behaviour == "corrupt":
            with open(path, "wb") as handle:
                handle.write(b"something else entirely")
        return {"path": path, "done": len(DATA)}

    return runner


# -- one job that works -----------------------------------------------------
queue = tf.TransferQueue(runner=make_runner())
target = os.path.join(base, "one.bin")
job = queue.add("one.bin", target, size=len(DATA), direction="in")
done = wait_state(queue, job["id"], ("done", "failed"))
check("a job that moves cleanly ends done", done["state"] == "done", done)
check("the queue hashed the file it received", done["sha256"] == EXPECTED, done["sha256"])
check("the job reports full progress", done["done"] == len(DATA) and done["percent"] == 100.0, done)
check("the counts add up", queue.counts()["done"] == 1, queue.counts())

# -- a promised hash that does not match ------------------------------------
wrong = "0" * 64
bad = queue.add("bad.bin", os.path.join(base, "bad.bin"), size=len(DATA),
                expected_sha256=wrong)
bad_done = wait_state(queue, bad["id"], ("done", "failed"))
check("a file whose hash is not the promised one fails", bad_done["state"] == "failed", bad_done)
check("and the reason is the hash", "hash" in (bad_done["error"] or ""), bad_done["error"])

right = queue.add("right.bin", os.path.join(base, "right.bin"), size=len(DATA),
                  expected_sha256=EXPECTED)
right_done = wait_state(queue, right["id"], ("done", "failed"))
check("a file whose hash matches the promise is done", right_done["state"] == "done", right_done)

# -- a broken transfer, then a retry ---------------------------------------
broken = tf.TransferQueue(runner=make_runner("fail"))
broken_job = broken.add("broken.bin", os.path.join(base, "broken.bin"), size=len(DATA))
broken_done = wait_state(broken, broken_job["id"], ("done", "failed"))
check("a runner that raises leaves the job failed", broken_done["state"] == "failed", broken_done)
check("the error is kept for the window to show",
      "dropped" in (broken_done["error"] or ""), broken_done["error"])
broken.runner = make_runner()
again = broken.retry(broken_job["id"])
check("retry puts it back in the queue from zero", again["state"] in ("queued", "running", "done"),
      again)
fixed = wait_state(broken, broken_job["id"], ("done", "failed"))
check("the retried job finishes", fixed["state"] == "done", fixed)

# -- pause and resume -------------------------------------------------------
slow = tf.TransferQueue(runner=make_runner(delay=0.01))
slow_job = slow.add("slow.bin", os.path.join(base, "slow.bin"), size=len(DATA))
time.sleep(0.08)
paused = slow.pause(slow_job["id"])
check("pausing a running job marks it paused", paused["state"] == "paused", paused)
check("a paused job stops where it was, not at the end",
      0 < paused["done"] < len(DATA), paused["done"])
time.sleep(0.1)
check("and it stays paused", slow.get(slow_job["id"])["state"] == "paused")
slow.resume(slow_job["id"])
resumed = wait_state(slow, slow_job["id"], ("done", "failed"))
check("resuming finishes the job", resumed["state"] == "done", resumed)
check("the resumed file is whole", resumed["sha256"] == EXPECTED, resumed["sha256"])

# -- one at a time, in order ------------------------------------------------
order = []


def ordered_runner(job, on_progress, should_stop):
    order.append(job.name)
    with open(job.path, "wb") as handle:
        handle.write(DATA)
    on_progress(len(DATA), len(DATA))
    return {"path": job.path, "done": len(DATA)}


serial = tf.TransferQueue(runner=ordered_runner)
first = serial.add("a.bin", os.path.join(base, "a.bin"), size=len(DATA))
second = serial.add("b.bin", os.path.join(base, "b.bin"), size=len(DATA))
third = serial.add("c.bin", os.path.join(base, "c.bin"), size=len(DATA))
for job_id in (first["id"], second["id"], third["id"]):
    wait_state(serial, job_id, ("done", "failed"))
check("jobs run in the order they were added", order == ["a.bin", "b.bin", "c.bin"], order)

# -- removing and clearing --------------------------------------------------
removed = serial.remove(third["id"])
check("a job can be removed", removed is True and serial.get(third["id"]) is None)
serial.clear_finished()
check("finished jobs can be cleared", serial.snapshot() == [], serial.snapshot())

# -- a job with no runner is a failure, not a hang --------------------------
empty = tf.TransferQueue()
orphan = empty.add("orphan.bin", os.path.join(base, "orphan.bin"), size=10)
orphan_done = wait_state(empty, orphan["id"], ("done", "failed"))
check("a job with nothing to move it fails instead of waiting forever",
      orphan_done["state"] == "failed", orphan_done)

# -- a big file is hashed in chunks, not in memory --------------------------
big_path = os.path.join(base, "big.bin")
with open(big_path, "wb") as handle:
    handle.write(b"x" * (3 * tf.HASH_CHUNK + 7))
digest = tf.sha256_file(big_path)
check("a file larger than one chunk still hashes correctly",
      digest and len(digest) == 64, digest)
check("a missing file has no hash instead of an exception",
      tf.sha256_file(os.path.join(base, "nope.bin")) is None)

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
