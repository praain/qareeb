#!/usr/bin/env python3
"""Live monitoring test: the window is told what changed instead of asking.

Starts the real GUI against a temporary HOME, then reads `/api/events` the way
the browser does: a socket that stays open, a snapshot first, then one event per
change. The changes are real ones made through the app's own API (a log line, a
device renamed), so this proves the path and not just the bus.

The bus's own rules (a reader that falls behind is dropped, a reader that was
away too long is told about the gap) are checked in process, because they are
about memory rather than about HTTP.

Run:  python3 linux/tests/events_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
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


def load_module(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(LINUX, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_bct():
    spec = importlib.util.spec_from_file_location("bct", os.path.join(HERE, "browser_call_test.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bct = load_bct()
bus_module = load_module("qareeb_events", "qareeb_events.py")

base = tempfile.mkdtemp(prefix="qareeb-events-")
home = os.path.join(base, "home")
os.makedirs(home)
config = os.path.join(home, ".config", "qareeb")
os.makedirs(config)
now = time.time()
json.dump({"version": 1, "devices": [
    {"id": "dev-phone-1", "name": "Pixel 8", "kind": "phone", "ip": "192.168.1.20",
     "port": 45555, "rtt_ms": 11, "fingerprint": "08AC-CEDD", "trusted": True,
     "last_seen": now - 4000},
]}, open(os.path.join(config, "devices.json"), "w", encoding="utf-8"))

port = bct.free_port()
gui = subprocess.Popen([sys.executable, os.path.join(LINUX, "qareeb_gui.py"), "--no-browser",
                        "--port", str(port), "--name", "Ibrahim laptop",
                        "--stream-ping", "1"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, HOME=home))
time.sleep(3.5)


class Stream(object):
    """One `/api/events` reader: the raw socket plus the events parsed out of it."""

    def __init__(self, query="", headers=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        request = ("GET /api/events%s HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n"
                   % query)
        for name, value in (headers or {}).items():
            request += "%s: %s\r\n" % (name, value)
        self.sock.sendall((request + "\r\n").encode("utf-8"))
        self.raw = ""
        self.head = ""
        self.events = []
        self.pings = 0
        self.status = ""
        self.headers = {}
        self._read_head()

    def _read_head(self):
        while "\r\n\r\n" not in self.raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                return
            self.raw += chunk.decode("utf-8", "replace")
        head, self.raw = self.raw.split("\r\n\r\n", 1)
        self.head = head
        lines = head.split("\r\n")
        self.status = lines[0]
        for line in lines[1:]:
            name, _, value = line.partition(":")
            self.headers[name.strip().lower()] = value.strip()

    def pump(self, seconds=1.0):
        """Read whatever arrives within the window and keep it parsed."""
        deadline = time.time() + seconds
        self.sock.settimeout(0.2)
        while time.time() < deadline:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            self.raw += chunk.decode("utf-8", "replace")
        if self.raw:
            # Keep the unfinished tail: a chunk boundary can split an event.
            complete, _, tail = self.raw.rpartition("\n\n")
            if complete:
                self.pings += complete.count(": ping")
                for event in bus_module.parse_sse(complete + "\n\n"):
                    if event.get("data") is not None:
                        self.events.append(event)
                self.raw = tail
        return self.events

    def wait(self, kind, timeout=6.0, match=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for event in self.events:
                if event.get("kind") == kind and (match is None or match(event)):
                    return event
            self.pump(0.3)
        return None

    def kinds(self):
        return [event.get("kind") for event in self.events]

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def api(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


# -- 1. the stream opens the way a browser needs it to ---------------------
stream = Stream()
check("the stream answers 200", "200" in stream.status, stream.status)
check("it is text/event-stream", stream.headers.get("content-type", "").startswith(
    "text/event-stream"), stream.headers)
check("it carries no length, because it never ends",
      "content-length" not in stream.headers, stream.headers)

snapshot = stream.wait("snapshot", 6.0)
check("the first thing a reader gets is the current picture", bool(snapshot), stream.kinds())
data = (snapshot or {}).get("data") or {}
check("the snapshot carries the devices", isinstance(data.get("devices"), list)
      and any(device.get("id") == "dev-phone-1" for device in data.get("devices")),
      data.get("devices"))
check("the snapshot carries the transfer queue and the log", "transfers" in data
      and isinstance(data.get("log"), list), list(data))
check("the snapshot says how far the stream has got", isinstance(data.get("last_event"), int),
      data.get("last_event"))

# -- 2. a real change arrives as an event ---------------------------------
api("/api/log", {"text": "سطر من الاختبار"})
logged = stream.wait("log", 6.0, lambda event: "الاختبار" in json.dumps(event, ensure_ascii=False))
check("a log line reaches the window as an event", bool(logged), stream.kinds())
check("the event carries an id so a reconnect can resume",
      bool((logged or {}).get("id")), logged)

first_id = (logged or {}).get("id") or 0
api("/api/device", {"action": "rename", "id": "dev-phone-1", "name": "Pixel 8 Pro"})
renamed = stream.wait("device", 8.0, lambda event: any(
    device.get("name") == "Pixel 8 Pro" for device in ((event.get("data") or {}).get("devices") or [])))
check("renaming a device reaches the window without it asking", bool(renamed), stream.kinds())
check("the event after it has a higher id", (renamed or {}).get("id", 0) > first_id,
      ((renamed or {}).get("id"), first_id))

# -- 3. a second window gets the same thing -------------------------------
second = Stream()
second.wait("snapshot", 6.0)
api("/api/log", {"text": "لكل النوافذ"})
one = stream.wait("log", 6.0, lambda event: "لكل النوافذ" in json.dumps(event, ensure_ascii=False))
two = second.wait("log", 6.0, lambda event: "لكل النوافذ" in json.dumps(event, ensure_ascii=False))
check("two open windows both get the same event", bool(one) and bool(two), (one, two))
check("and it is the same event id", (one or {}).get("id") == (two or {}).get("id"),
      ((one or {}).get("id"), (two or {}).get("id")))

# -- 4. what a reader missed, by query and by header ---------------------
resume_id = first_id
missed = Stream("?since=%d" % resume_id)
missed.wait("snapshot", 6.0)
time.sleep(0.4)
missed.pump(0.6)
replayed = [event for event in missed.events if event.get("id") and event["id"] > resume_id]
check("a reconnecting reader is given what it missed", bool(replayed), missed.kinds())
check("and nothing it had already seen", all(event["id"] > resume_id for event in replayed),
      [event.get("id") for event in replayed])

by_header = Stream(headers={"Last-Event-ID": str(resume_id)})
by_header.wait("snapshot", 6.0)
time.sleep(0.4)
by_header.pump(0.6)
header_replay = [event for event in by_header.events if event.get("id") and event["id"] > resume_id]
# More may have happened between the two connections, so the header reader has
# to have everything the query reader got and nothing it had already seen.
query_ids = [event["id"] for event in replayed]
header_ids = [event["id"] for event in header_replay]
check("the browser's own Last-Event-ID header does the same",
      all(event_id in header_ids for event_id in query_ids)
      and all(event_id > resume_id for event_id in header_ids),
      (header_ids, query_ids))

# -- 5. a reader can ask for one kind only -------------------------------
only_logs = Stream("?kinds=log")
only_logs.wait("snapshot", 6.0)
api("/api/log", {"text": "سطر مفلتر"})
api("/api/device", {"action": "rename", "id": "dev-phone-1", "name": "Pixel 9"})
got_log = only_logs.wait("log", 6.0)
time.sleep(2.5)
only_logs.pump(0.6)
check("a reader that asked for log events gets them", bool(got_log), only_logs.kinds())
check("and gets no device event it did not ask for",
      "device" not in only_logs.kinds(), only_logs.kinds())

# -- 6. a quiet stream is kept alive -------------------------------------
quiet = Stream()
quiet.wait("snapshot", 6.0)
time.sleep(3.0)
quiet.pump(1.0)
check("a quiet stream gets a keep-alive instead of silence", quiet.pings >= 1, quiet.pings)

# -- 7. a window that closes does not take the app with it ---------------
quiet.close()
stream.close()
second.close()
time.sleep(0.5)
alive = api("/api/state")
check("the app keeps serving after a window closes its stream",
      alive.get("name") == "Ibrahim laptop", alive.get("name"))
after = Stream()
check("and a new stream opens again", bool(after.wait("snapshot", 6.0)), after.kinds())
after.close()

# -- 8. the bus's own rules, in process ----------------------------------
bus = bus_module.Bus(keep=4, max_pending=3)
slow = bus.subscribe()
for index in range(5):
    bus.publish("log", {"n": index})
check("a reader that falls behind is dropped, not grown forever", slow.dropped is True,
      (slow.dropped, slow.dropped_reason))
check("and the reason says how far behind it was", "behind" in slow.dropped_reason,
      slow.dropped_reason)
fast = bus.subscribe()
bus.publish("log", {"n": 99})
check("another reader is unaffected by the dropped one",
      len(fast.drain()) == 1, fast.pending)

for index in range(10):
    bus.publish("log", {"n": 100 + index})
events, gap = bus.replay(bus.last_id() - bus.keep - 2)
check("a reader that was away longer than the history is told about the gap", gap is True, gap)
check("and still gets the events that are kept", len(events) == bus.keep, len(events))
fresh_events, fresh_gap = bus.replay(bus.last_id())
check("a reader that is up to date is replayed nothing", fresh_events == [] and fresh_gap is False,
      (fresh_events, fresh_gap))

wire = bus_module.sse({"id": 7, "kind": "log", "data": {"text": "سطر عربي\nبسطرين"}})
back = bus_module.parse_sse(wire)
check("one event survives the wire format, newlines and Arabic included",
      len(back) == 1 and back[0]["id"] == 7 and back[0]["kind"] == "log"
      and back[0]["data"]["text"] == "سطر عربي\nبسطرين", (wire, back))

gui.terminate()
try:
    gui.wait(timeout=5)
except subprocess.TimeoutExpired:
    gui.kill()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
