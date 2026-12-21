#!/usr/bin/env python3
"""The window's live stream: one bus, many readers, no polling.

Until now the page asked for the whole state every 1.2 seconds whether or not
anything had happened. A device that appeared just after a poll waited almost
a second and a half to show up, a transfer that jumped from 12% to 40% showed
one of those numbers, and every window on the machine paid for the whole
snapshot each time.

This module is the other half of that: publishers put an event in, each
subscriber reads from its own bounded queue, and ``qareeb_gui.py`` turns a
queue into ``text/event-stream`` for the browser. Nothing here knows about
HTTP, and it needs nothing outside the standard library.

Three properties matter, and each one has a reason:

* every event is numbered from 1, so a browser that reconnects can say "I saw
  up to 41" and get exactly 42 onward, and never the same event twice;
* a reader that stops reading is dropped instead of growing without limit,
  because a window that has gone away must not cost the app its memory;
* publishing never waits on a reader, so a slow window cannot stall discovery
  or a transfer.
"""

import collections
import json
import threading
import time


class Subscriber(object):
    """One reader: a queue of events, and a condition to wait on it."""

    def __init__(self, kinds=None, max_pending=200):
        self.kinds = set(kinds) if kinds else None
        self.pending = collections.deque()
        self.max_pending = max_pending
        self.cond = threading.Condition()
        self.dropped = False
        self.dropped_reason = ""
        self.seen = 0

    def wants(self, kind):
        return self.kinds is None or kind in self.kinds

    def push(self, event):
        """Hand one event over. Never blocks, and never grows past its bound."""
        with self.cond:
            if self.dropped:
                return False
            if len(self.pending) >= self.max_pending:
                self.dropped = True
                self.dropped_reason = "reader fell %d events behind" % self.max_pending
                self.pending.clear()
                self.cond.notify_all()
                return False
            self.pending.append(event)
            self.seen += 1
            self.cond.notify_all()
            return True

    def drain(self):
        with self.cond:
            items = list(self.pending)
            self.pending.clear()
            return items

    def wait(self, timeout):
        """Block until there is something to read, or the wait runs out.

        Returns ``(events, alive)``: ``alive`` is false once the reader has been
        dropped, so the caller can end the stream instead of spinning.
        """
        deadline = time.time() + timeout
        with self.cond:
            while not self.pending and not self.dropped:
                left = deadline - time.time()
                if left <= 0:
                    return [], not self.dropped
                self.cond.wait(left)
            items = list(self.pending)
            self.pending.clear()
            return items, not self.dropped

    def close(self):
        with self.cond:
            self.dropped = True
            self.dropped_reason = self.dropped_reason or "closed"
            self.pending.clear()
            self.cond.notify_all()


class Bus(object):
    """The events themselves, kept long enough for a reconnecting reader."""

    def __init__(self, keep=256, max_pending=200):
        self.keep = keep
        self.max_pending = max_pending
        self.lock = threading.Lock()
        self.history = collections.deque(maxlen=keep)
        self.subs = []
        self.next_id = 1
        self.published = 0

    # -- publishing --------------------------------------------------------

    def publish(self, kind, data, now=None):
        """Number one event and hand it to everyone who wants that kind."""
        with self.lock:
            event = {"id": self.next_id, "kind": kind, "ts": int((now or time.time()) * 1000),
                     "data": data}
            self.next_id += 1
            self.published += 1
            self.history.append(event)
            subs = [sub for sub in self.subs if sub.wants(kind)]
        for sub in subs:
            sub.push(event)
        return event["id"]

    # -- reading -----------------------------------------------------------

    def subscribe(self, kinds=None):
        sub = Subscriber(kinds, self.max_pending)
        with self.lock:
            self.subs.append(sub)
        return sub

    def unsubscribe(self, sub):
        with self.lock:
            if sub in self.subs:
                self.subs.remove(sub)
        sub.close()

    def replay(self, since, kinds=None):
        """What a reader missed, plus whether the gap was too old to fill.

        ``since`` is the last id the reader saw (0 for a fresh reader). When
        that id has already fallen out of the ring, the oldest events kept are
        returned and the gap is reported, so the caller can send a fresh
        snapshot instead of pretending the history is complete.
        """
        try:
            since = int(since or 0)
        except (TypeError, ValueError):
            since = 0
        with self.lock:
            events = [dict(event) for event in self.history if event["id"] > since]
            oldest = self.history[0]["id"] if self.history else self.next_id
        gap = bool(since and since < oldest - 1)
        if kinds:
            wanted = set(kinds)
            events = [event for event in events if event["kind"] in wanted]
        return events, gap

    # -- what the tests and the status line ask for -------------------------

    def last_id(self):
        with self.lock:
            return self.next_id - 1

    def subscriber_count(self):
        with self.lock:
            return len([sub for sub in self.subs if not sub.dropped])

    def stats(self):
        with self.lock:
            return {"last_id": self.next_id - 1, "published": self.published,
                    "kept": len(self.history), "subscribers": len(self.subs)}


def sse(event, retry=None):
    """One event as the browser reads it: ``id``, ``event``, one ``data`` line."""
    lines = []
    if retry is not None:
        lines.append("retry: %d" % int(retry))
    if event.get("id"):
        lines.append("id: %d" % int(event["id"]))
    lines.append("event: %s" % (event.get("kind") or "message"))
    body = json.dumps(event.get("data"), ensure_ascii=False, separators=(",", ":"))
    # A data payload may not contain a raw newline; JSON keeps it escaped, and
    # this loop is the safety net for anything hand-built.
    for line in body.split("\n"):
        lines.append("data: " + line)
    return "\n".join(lines) + "\n\n"


def parse_sse(text):
    """Read the wire format back, for tests and for a reader written in Python."""
    events = []
    current = {"id": None, "kind": "message", "data": []}
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if not line:
            if current["data"]:
                try:
                    body = json.loads("\n".join(current["data"]))
                except ValueError:
                    body = None
                events.append({"id": current["id"], "kind": current["kind"], "data": body})
            current = {"id": None, "kind": "message", "data": []}
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "id":
            current["id"] = int(value)
        elif name == "event":
            current["kind"] = value
        elif name == "data":
            current["data"].append(value)
    return events
