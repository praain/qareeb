#!/usr/bin/env python3
"""The device registry: what this laptop knows about each phone it has met.

One record per phone, kept on disk so a device is still there after the
window closes. The identity is the device id the phone announces in HELLO,
never a MAC address: a MAC changes with the network and says nothing about
who is on the other end, while the id survives a move to another Wi-Fi.

Nothing here touches the network, nothing needs root, and every write is
atomic (a temporary file next to the real one, then a rename), so a crash
mid-save leaves the old registry intact rather than a half-written one.
"""

import json
import os
import time

CONFIG_DIR = (os.environ.get("XDG_CONFIG_HOME")
              or os.path.join(os.path.expanduser("~"), ".config"))
STORE_PATH = os.path.join(CONFIG_DIR, "qareeb", "devices.json")

# A phone that has not been heard from for this long is offline, not away.
ONLINE_WINDOW = 90.0

FIELDS = ("id", "name", "kind", "app", "caps", "ip", "port", "rtt_ms",
          "fingerprint", "trusted", "first_seen", "last_seen", "notes")


def _clean(record):
    """Keep only the fields the registry owns, and only as the right type."""
    out = {}
    for key in FIELDS:
        if key not in record:
            continue
        value = record[key]
        if key in ("port", "rtt_ms"):
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
        elif key in ("first_seen", "last_seen"):
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
        elif key == "trusted":
            value = bool(value)
        elif key == "caps":
            value = [str(item) for item in (value or [])]
        else:
            value = str(value)
        out[key] = value
    return out


class Registry:
    """The known devices, loaded from one JSON file and written back to it."""

    def __init__(self, path=None):
        self.path = path or STORE_PATH
        self.devices = {}
        self.load()

    def load(self):
        """Read the file; a missing or unreadable one is an empty registry."""
        self.devices = {}
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return self
        rows = data.get("devices") if isinstance(data, dict) else data
        if isinstance(rows, dict):
            rows = list(rows.values())
        for row in rows or []:
            if isinstance(row, dict) and row.get("id"):
                record = _clean(row)
                self.devices[record["id"]] = record
        return self

    def save(self):
        """Write the registry atomically, and say whether it landed."""
        payload = {"version": 1, "devices": list(self.devices.values())}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def record(self, device_id, **fields):
        """Add or update one device. An unknown id creates the record."""
        if not device_id:
            raise ValueError("a device needs an id")
        now = time.time()
        record = self.devices.get(str(device_id), {})
        record["id"] = str(device_id)
        record.setdefault("first_seen", now)
        record["last_seen"] = float(fields.pop("last_seen", now))
        before = dict(record)
        record.update(_clean(dict(fields, id=record["id"])))
        record["first_seen"] = float(record.get("first_seen") or now)
        self.devices[record["id"]] = record
        # The window asks about devices every second; only a real change is
        # worth a write, so a quiet network does not rewrite the file.
        if record != before:
            self.save()
        return dict(record)

    def get(self, device_id):
        record = self.devices.get(str(device_id))
        return dict(record) if record else None

    def rename(self, device_id, name):
        """Give a device the name its owner chose; empty falls back to the id."""
        record = self.devices.get(str(device_id))
        if not record:
            return None
        record["name"] = str(name or "").strip()
        self.save()
        return dict(record)

    def set_trusted(self, device_id, trusted):
        record = self.devices.get(str(device_id))
        if not record:
            return None
        record["trusted"] = bool(trusted)
        self.save()
        return dict(record)

    def remove(self, device_id):
        """Forget a device. Returns whether there was one to forget."""
        gone = self.devices.pop(str(device_id), None)
        if gone is not None:
            self.save()
        return gone is not None

    def snapshot(self, now=None, online_window=ONLINE_WINDOW):
        """Every known device with the state it is in right now."""
        now = time.time() if now is None else float(now)
        rows = []
        for record in self.devices.values():
            row = dict(record)
            seen = float(row.get("last_seen") or 0)
            row["age_s"] = max(0.0, now - seen) if seen else None
            row["online"] = bool(seen) and (now - seen) <= online_window
            row["name"] = row.get("name") or row["id"]
            rows.append(row)
        rows.sort(key=lambda item: (not item["online"], -(item.get("last_seen") or 0)))
        return rows
