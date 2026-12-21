#!/usr/bin/env python3
"""Beacon quality test: how much of a device's beacon stream actually arrived.

The phone numbers its beacons, so a hole in the numbers is exactly the frames
that did not make it. This checks that arithmetic, the estimate used for a
build that sends no numbers, and that a HELLO carrying app/type/caps is read.

Run:  python3 linux/tests/beacon_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load_core():
    loader = importlib.machinery.SourceFileLoader("qareeb", os.path.join(LINUX, "qareeb.py"))
    spec = importlib.util.spec_from_loader("qareeb", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = load_core()

# -- the arithmetic ---------------------------------------------------------
now = 1000.0
two = core.beacon_quality({"beacons": 2, "first_seq": 1, "last_seq": 2}, now)
check("two beacons are not a measurement", two["loss_pct"] is None, two)

exact = core.beacon_quality({"beacons": 8, "first_seq": 1, "last_seq": 10}, now)
check("a hole in the numbers is exactly the loss",
      exact["loss_pct"] == 20.0 and exact["loss_exact"] is True, exact)

clean = core.beacon_quality({"beacons": 10, "first_seq": 1, "last_seq": 10}, now)
check("a clean stream is zero loss", clean["loss_pct"] == 0.0, clean)

half = core.beacon_quality({"beacons": 5, "first_seq": 11, "last_seq": 20}, now)
check("half the frames missing reads as fifty percent", half["loss_pct"] == 50.0, half)

# A build that sends no numbers: measured by time, and marked as an estimate.
span = {"beacons": 4, "first_seq": 0, "last_seq": 0, "first_beacon": now - 12.0}
estimated = core.beacon_quality(span, now)
check("without numbers the loss is estimated from the time between beacons",
      estimated["loss_pct"] is not None and estimated["loss_exact"] is False, estimated)
check("four beacons where twelve seconds asked for five is twenty percent",
      estimated["loss_pct"] == 20.0, estimated)
even = core.beacon_quality({"beacons": 5, "first_seq": 0, "last_seq": 0,
                            "first_beacon": now - 12.0}, now)
check("a stream that matches the interval is zero loss", even["loss_pct"] == 0.0, even)

# -- what the discovery list keeps -----------------------------------------
disc = core.Discovery("me", "laptop", 5000, bind_port=0, quiet=True)
disc.seen("dev-1", "Pixel", "192.168.1.9", 5001, "beacon", seq=7)
first = dict(disc.peers["dev-1"])
disc.seen("dev-1", "Pixel", "192.168.1.9", 5001, "beacon", seq=8)
row = dict(disc.peers["dev-1"])
check("the first beacon's time is kept", row["first_beacon"] == first["first_beacon"])
check("every beacon counts", row["beacons"] == 2, row)
check("the newest number wins", row["last_seq"] == 8, row)
check("the first number is not overwritten", row["first_seq"] == 7, row)

for seq in (9, 12, 13):
    disc.seen("dev-1", "Pixel", "192.168.1.9", 5001, "beacon", seq=seq)
row = dict(disc.peers["dev-1"])
check("a gap in the numbers is counted as loss",
      row["beacons"] == 5 and core.beacon_quality(row)["loss_pct"] == round(100.0 * 2 / 7, 1),
      (row, core.beacon_quality(row)))

snap = disc.snapshot()
check("the snapshot carries the loss and the count",
      snap and snap[0]["beacons"] == 5 and snap[0]["loss_pct"] is not None, snap)
check("a device that stopped beaconing leaves the snapshot",
      disc.snapshot(max_age=0.0) == [])

# -- a HELLO that says what the phone is -----------------------------------
left, right = socket.socketpair()
server_hello = {"id": "dev-phone", "name": "Pixel 8", "port": 45555,
                "app": "qareeb 0.2.11", "type": "phone",
                "caps": ["resume", "ice-restart"]}


def fake_phone():
    peer = core.Conn(right, "127.0.0.1", 5000)
    peer.recv()                     # the laptop's HELLO
    peer.send(core.HELLO, json.dumps(server_hello).encode("utf-8"))


threading.Thread(target=fake_phone, daemon=True).start()
conn = core.Conn(left, "127.0.0.1", 45555)
core.handshake(conn, "laptop-id", "Ibrahim laptop", 5000)
check("the handshake still reads the id and the name",
      conn.peer_id == "dev-phone" and conn.peer_name == "Pixel 8")
check("the app version the phone announced is kept", conn.peer_app == "qareeb 0.2.11", conn.peer_app)
check("the device type the phone announced is kept", conn.peer_type == "phone", conn.peer_type)
check("the capabilities the phone announced are kept",
      conn.peer_caps == ["resume", "ice-restart"], conn.peer_caps)

# An older build sends none of it: nothing is invented.
left2, right2 = socket.socketpair()


def old_phone():
    peer = core.Conn(right2, "127.0.0.1", 5000)
    peer.recv()
    peer.send(core.HELLO, json.dumps({"id": "old", "name": "Old", "port": 1}).encode())


threading.Thread(target=old_phone, daemon=True).start()
old = core.Conn(left2, "127.0.0.1", 1)
core.handshake(old, "laptop-id", "Ibrahim laptop", 5000)
check("a HELLO with none of the new fields leaves them empty",
      old.peer_app == "" and old.peer_type == "" and old.peer_caps == [],
      (old.peer_app, old.peer_type, old.peer_caps))

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
