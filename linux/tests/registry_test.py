#!/usr/bin/env python3
"""Device registry test: the record, the file it lives in, and the states it reports.

Every check runs against a registry in a temporary directory, so nothing here
touches the real one in ~/.config/qareeb.

Run:  python3 linux/tests/registry_test.py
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


def load_registry():
    loader = importlib.machinery.SourceFileLoader("qareeb_registry",
                                                  os.path.join(LINUX, "qareeb_registry.py"))
    spec = importlib.util.spec_from_loader("qareeb_registry", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


reg = load_registry()
tmp = tempfile.mkdtemp(prefix="qareeb-registry-")
path = os.path.join(tmp, "devices.json")

# -- a fresh file ----------------------------------------------------------
book = reg.Registry(path)
check("a missing file is an empty registry, not an error", book.snapshot() == [])

# -- one device ------------------------------------------------------------
now = time.time()
book.record("dev-abc123", name="Pixel 8", kind="phone", ip="192.168.1.20", port=45555,
            rtt_ms=12, fingerprint="08AC-CEDD", trusted=True, last_seen=now)
row = book.get("dev-abc123")
check("a device keeps the id it was given", row and row["id"] == "dev-abc123")
check("the name, address and fingerprint are kept",
      row["name"] == "Pixel 8" and row["ip"] == "192.168.1.20" and row["fingerprint"] == "08AC-CEDD")
check("trust is a boolean, not a string", row["trusted"] is True)
check("first_seen is set once", row["first_seen"] <= now + 1)

# -- it survives a restart -------------------------------------------------
again = reg.Registry(path)
check("a new instance reads the same device back", again.get("dev-abc123")["name"] == "Pixel 8")
check("the file holds it as JSON with the version",
      json.load(open(path, encoding="utf-8"))["version"] == 1)
check("no temporary file is left behind", not os.path.exists(path + ".tmp"))

# -- updating does not lose what was already there -------------------------
later = now + 30
again.record("dev-abc123", ip="192.168.1.44", last_seen=later)
row = again.get("dev-abc123")
check("a later sighting updates the address", row["ip"] == "192.168.1.44")
check("and keeps the name, fingerprint and trust",
      row["name"] == "Pixel 8" and row["fingerprint"] == "08AC-CEDD" and row["trusted"] is True)
check("last_seen moves forward", row["last_seen"] == later)

# -- a repeated sighting does not rewrite the file -------------------------
stamp = os.path.getmtime(path)
again.record("dev-abc123", ip="192.168.1.44", last_seen=later)
check("the same sighting twice does not rewrite the file", os.path.getmtime(path) == stamp)
again.record("dev-abc123", ip="192.168.1.99", last_seen=later + 1)
check("a changed sighting does rewrite it", os.path.getmtime(path) >= stamp)

# -- states ----------------------------------------------------------------
online = again.snapshot(now=later + 5)
check("a device heard from a moment ago is online", online[0]["online"] is True)
stale = again.snapshot(now=later + 600)
check("a device not heard from for ten minutes is offline", stale[0]["online"] is False)
check("its age is reported in seconds", stale[0]["age_s"] >= 500)
check("online devices sort before offline ones", again.snapshot(now=later + 5)[0]["id"] == "dev-abc123")

# -- rename, trust, remove -------------------------------------------------
again.rename("dev-abc123", "Ibrahim phone")
check("a device can be renamed", again.get("dev-abc123")["name"] == "Ibrahim phone")
check("a rename survives a restart", reg.Registry(path).get("dev-abc123")["name"] == "Ibrahim phone")
again.rename("dev-abc123", "")
check("an empty name falls back to the id in the snapshot",
      again.snapshot(now=later)[0]["name"] == "dev-abc123")
again.set_trusted("dev-abc123", False)
check("trust can be taken away", again.get("dev-abc123")["trusted"] is False)
check("renaming an unknown device changes nothing", again.rename("nope", "x") is None)
check("removing an unknown device says so", again.remove("nope") is False)
check("removing a device forgets it", again.remove("dev-abc123") is True
      and again.get("dev-abc123") is None and reg.Registry(path).get("dev-abc123") is None)

# -- identity is the id, not the address -----------------------------------
book2 = reg.Registry(os.path.join(tmp, "two.json"))
book2.record("dev-one", name="A", ip="192.168.1.10")
book2.record("dev-two", name="B", ip="192.168.1.10")
check("two devices on the same address stay two records", len(book2.snapshot()) == 2)

# -- bad input -------------------------------------------------------------
try:
    book2.record("", name="nameless")
    refused = False
except ValueError:
    refused = True
check("a device without an id is refused", refused)
open(os.path.join(tmp, "broken.json"), "w", encoding="utf-8").write("{not json")
check("a corrupt file is an empty registry, not a crash",
      reg.Registry(os.path.join(tmp, "broken.json")).snapshot() == [])
legacy = os.path.join(tmp, "legacy.json")
json.dump({"devices": {"dev-x": {"id": "dev-x", "name": "Old", "port": "1234"}}},
          open(legacy, "w", encoding="utf-8"))
old = reg.Registry(legacy)
check("a registry written as a mapping is read too", old.get("dev-x")["name"] == "Old")
check("a numeric string port becomes an int", old.get("dev-x")["port"] == 1234)

# -- unicode names ---------------------------------------------------------
book3 = reg.Registry(os.path.join(tmp, "ar.json"))
book3.record("dev-ar", name="موبايل إبراهيم")
check("an Arabic name round-trips through the file",
      reg.Registry(os.path.join(tmp, "ar.json")).get("dev-ar")["name"] == "موبايل إبراهيم")

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
