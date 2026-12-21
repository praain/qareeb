#!/usr/bin/env python3
"""The transfer queue: many files, one at a time, each one checked when it lands.

The window's transfer centre is a list of jobs, not a stream of frames. A job
knows what it is moving, how far it got, whether it is waiting, running, paused
or finished, and - the part that matters - whether the bytes that arrived are
the bytes that were sent.

Nothing here touches the network. A job carries a *runner*: a function that
moves the file and reports progress, supplied by the window (the existing
Qareeb client, or FTP). That keeps the queue honest and testable: the queue
owns order, pause, resume, retry and the hash check, the runner owns the wire.

Stdlib only, no root, no threads left behind.
"""

import hashlib
import os
import threading
import time
import uuid

# A file hashed in chunks, so a 4 GB transfer does not have to fit in memory.
HASH_CHUNK = 1024 * 1024

QUEUED = "queued"
RUNNING = "running"
PAUSED = "paused"
DONE = "done"
FAILED = "failed"

STATES = (QUEUED, RUNNING, PAUSED, DONE, FAILED)


def sha256_file(path, on_progress=None, should_stop=None):
    """The SHA-256 of a file, read in chunks. None when it cannot be read."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                if should_stop is not None and should_stop():
                    return None
                chunk = handle.read(HASH_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                if on_progress is not None:
                    on_progress(len(chunk))
    except OSError:
        return None
    return digest.hexdigest()


class Job:
    """One file moving in one direction."""

    def __init__(self, name, path, size=0, direction="out", expected_sha256=None,
                 remote_path="", peer=""):
        self.id = uuid.uuid4().hex[:12]
        self.name = str(name or os.path.basename(path) or "file")
        self.path = str(path)
        self.size = int(size or 0)
        self.direction = "in" if str(direction) == "in" else "out"
        self.expected_sha256 = (expected_sha256 or "").lower() or None
        self.remote_path = str(remote_path or "")
        self.peer = str(peer or "")
        self.state = QUEUED
        self.done = 0
        self.sha256 = None
        self.error = ""
        self.added_at = time.time()
        self.started_at = 0.0
        self.finished_at = 0.0
        self._stop = threading.Event()

    # -- what the window reads ---------------------------------------------
    def snapshot(self):
        speed = None
        if self.started_at and self.done:
            elapsed = max(0.001, (self.finished_at or time.time()) - self.started_at)
            speed = int(self.done / elapsed)
        percent = round(100.0 * self.done / self.size, 1) if self.size else None
        return {
            "id": self.id, "name": self.name, "path": self.path, "size": self.size,
            "direction": self.direction, "state": self.state, "done": self.done,
            "percent": percent, "speed_bps": speed, "sha256": self.sha256,
            "expected_sha256": self.expected_sha256, "error": self.error,
            "added_at": int(self.added_at * 1000),
            "started_at": int(self.started_at * 1000) if self.started_at else 0,
            "finished_at": int(self.finished_at * 1000) if self.finished_at else 0,
            "remote_path": self.remote_path, "peer": self.peer,
        }

    def stop_requested(self):
        return self._stop.is_set()


class TransferQueue:
    """The queue itself: one job at a time, in the order they were added."""

    def __init__(self, runner=None, verifier=None):
        self.jobs = {}
        self.order = []
        self.lock = threading.RLock()
        self.runner = runner
        self.verifier = verifier or sha256_file
        self._worker = None
        self._pump = threading.Event()
        self._stopped = False

    # -- adding and looking -------------------------------------------------
    def add(self, name, path, size=0, direction="out", expected_sha256=None, remote_path="",
            peer=""):
        job = Job(name, path, size, direction, expected_sha256, remote_path, peer)
        with self.lock:
            self.jobs[job.id] = job
            self.order.append(job.id)
        self.kick()
        return job.snapshot()

    def get(self, job_id):
        job = self.jobs.get(str(job_id))
        return job.snapshot() if job else None

    def snapshot(self):
        with self.lock:
            return [self.jobs[job_id].snapshot() for job_id in self.order if job_id in self.jobs]

    def counts(self):
        out = {state: 0 for state in STATES}
        for row in self.snapshot():
            out[row["state"]] = out.get(row["state"], 0) + 1
        return out

    # -- moving -------------------------------------------------------------
    def kick(self):
        """Start the worker if it is not already running."""
        with self.lock:
            if self._worker is not None and self._worker.is_alive():
                self._pump.set()
                return
            self._stopped = False
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._pump.set()
            self._worker.start()

    def _next_queued(self):
        with self.lock:
            for job_id in self.order:
                job = self.jobs.get(job_id)
                if job is not None and job.state == QUEUED:
                    return job
        return None

    def _run(self):
        while not self._stopped:
            job = self._next_queued()
            if job is None:
                self._pump.wait(0.5)
                self._pump.clear()
                if self._next_queued() is None:
                    with self.lock:
                        if self._next_queued() is None:
                            self._worker = None
                            return
                continue
            self._run_one(job)

    def _run_one(self, job):
        with self.lock:
            job.state = RUNNING
            job.started_at = job.started_at or time.time()
            job.error = ""
            job._stop.clear()
        started_from = job.done

        def on_progress(done, size=None):
            with self.lock:
                if size:
                    job.size = int(size)
                job.done = int(done)

        def should_stop():
            return job._stop.is_set()

        try:
            if self.runner is None:
                raise RuntimeError("no runner")
            result = self.runner(job, on_progress, should_stop) or {}
        except Exception as exc:                       # the runner's failure is the job's
            with self.lock:
                if job._stop.is_set():
                    job.state = PAUSED
                else:
                    job.state = FAILED
                    job.error = str(exc) or exc.__class__.__name__
                job.done = job.done if job.done >= started_from else started_from
            return

        if job._stop.is_set():
            with self.lock:
                job.state = PAUSED
            return

        if result.get("paused"):
            with self.lock:
                job.state = PAUSED
            return

        # The bytes are on disk: check them before calling the job done.
        path = result.get("path") or job.path
        digest = result.get("sha256")
        if not digest:
            digest = self.verifier(path, should_stop=should_stop)
        with self.lock:
            job.sha256 = digest
            job.done = int(result.get("done") or job.size or job.done)
            if job.size:
                job.done = max(job.done, 0)
            expected = job.expected_sha256
            if digest is None:
                job.state = FAILED
                job.error = "hash"
            elif expected and digest.lower() != expected:
                job.state = FAILED
                job.error = "hash mismatch"
            else:
                job.state = DONE
                job.finished_at = time.time()

    # -- the buttons --------------------------------------------------------
    def pause(self, job_id):
        """Stop a running job where it is. A queued one simply leaves the queue."""
        job = self.jobs.get(str(job_id))
        if job is None:
            return None
        with self.lock:
            if job.state == RUNNING:
                job._stop.set()
                job.state = PAUSED
            elif job.state == QUEUED:
                job.state = PAUSED
        return job.snapshot()

    def resume(self, job_id):
        """Put a paused job back in the queue; the runner continues from `done`."""
        job = self.jobs.get(str(job_id))
        if job is None:
            return None
        with self.lock:
            if job.state in (PAUSED, FAILED):
                job.state = QUEUED
                job.error = ""
                job._stop.clear()
        self.kick()
        return job.snapshot()

    def retry(self, job_id):
        """A failed job, from the start: its own bytes are not trusted any more."""
        job = self.jobs.get(str(job_id))
        if job is None:
            return None
        with self.lock:
            if job.state in (FAILED, PAUSED, DONE):
                job.state = QUEUED
                job.done = 0
                job.sha256 = None
                job.error = ""
                job.started_at = 0.0
                job.finished_at = 0.0
                job._stop.clear()
        self.kick()
        return job.snapshot()

    def remove(self, job_id):
        job = self.jobs.pop(str(job_id), None)
        if job is None:
            return False
        job._stop.set()
        with self.lock:
            if str(job_id) in self.order:
                self.order.remove(str(job_id))
        return True

    def clear_finished(self):
        with self.lock:
            for job_id in list(self.order):
                job = self.jobs.get(job_id)
                if job is not None and job.state == DONE:
                    self.order.remove(job_id)
                    self.jobs.pop(job_id, None)

    def stop(self):
        """Let go of the worker; used when the window closes."""
        self._stopped = True
        with self.lock:
            for job in self.jobs.values():
                if job.state == RUNNING:
                    job._stop.set()
                    job.state = PAUSED
        self._pump.set()
