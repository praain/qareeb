#!/usr/bin/env python3
"""qareeb_wifi.py - the Wi-Fi link over time, and an honest distance estimate.

Three things, kept apart on purpose:

* **What was measured**: RSSI in dBm, frequency, channel, width, link speed, taken
  from qareeb_net and kept in a ring buffer so the window can draw it over time.
* **What changed**: a new access point, a new address, the interface going down.
  Those are events, not numbers, and they are recorded with the time they happened.
* **What is only an estimate**: the distance to the router. It comes from RSSI with
  the log-distance path loss model and a reference calibration, and it is handed
  back with a range, never as a single confident number. Ping and latency are never
  turned into distance, because they are not distance.

FTM (802.11mc) is the only way to a real range here, so the module asks the driver
whether the card advertises it and reports the answer instead of guessing.
"""

import math
import threading
import time

try:
    import qareeb_net
except ImportError:  # the module is used from the same folder; the tests inject a reader
    qareeb_net = None

HISTORY = 240                 # samples kept, about 12 minutes at one every 3 s
INTERVAL = 3.0
DEFAULT_REFERENCE_DBM = -40.0  # the RSSI to expect one metre from the access point
DEFAULT_EXPONENT = 2.7         # indoor path loss exponent; 2.0 is free space


def distance_meters(rssi_dbm, reference_dbm=DEFAULT_REFERENCE_DBM,
                    exponent=DEFAULT_EXPONENT):
    """Log-distance path loss: d = 10 ^ ((reference - rssi) / (10 * n)).

    Returns None when the reading cannot mean anything, so nothing downstream can
    print a number that came from a broken input.
    """
    try:
        rssi = float(rssi_dbm)
    except (TypeError, ValueError):
        return None
    if not -120.0 <= rssi <= 0.0:
        return None
    if not 1.0 <= float(exponent) <= 6.0:
        return None
    return 10.0 ** ((float(reference_dbm) - rssi) / (10.0 * float(exponent)))


def distance_estimate(rssi_dbm, reference_dbm=DEFAULT_REFERENCE_DBM,
                      exponent=DEFAULT_EXPONENT):
    """The estimate with the range it is worth, never a bare number.

    The low and high ends come from the exponents a home can plausibly have, so the
    window can show "between 8 and 40 metres" instead of pretending to a metre.
    """
    meters = distance_meters(rssi_dbm, reference_dbm, exponent)
    if meters is None:
        return None
    low = distance_meters(rssi_dbm, reference_dbm, 3.5)
    high = distance_meters(rssi_dbm, reference_dbm, 2.0)
    return {
        "meters": round(meters, 1),
        "range_m": [round(low, 1), round(high, 1)],
        "reference_dbm": reference_dbm,
        "exponent": exponent,
        "method": "log-distance path loss",
        "is_estimate": True,
    }


def parse_iw_list(text):
    """Whether the card and driver advertise FTM, which is what real ranging needs."""
    body = text or ""
    lowered = body.lower()
    if "ftm_responder" in lowered or "ftm_responder" in lowered.replace(" ", ""):
        role = "responder"
    elif "ftm_initiator" in lowered:
        role = "initiator"
    elif "ftm" in lowered:
        role = "listed"
    else:
        role = ""
    return {"ftm": bool(role), "role": role,
            "supported": [line.strip(" *\t") for line in body.splitlines()
                          if "ftm" in line.lower()][:4]}


def summarise(samples):
    """Average, best and worst of the readings that actually had a number."""
    values = [s["rssi_dbm"] for s in samples if isinstance(s.get("rssi_dbm"), int)]
    if not values:
        return {"count": 0, "average": None, "best": None, "worst": None}
    return {"count": len(values),
            "average": round(sum(values) / float(len(values)), 1),
            "best": max(values),
            "worst": min(values)}


class WifiMonitor:
    """Samples the link on a timer and keeps the last HISTORY readings."""

    def __init__(self, reader=None, interval=INTERVAL, history=HISTORY,
                 reference_dbm=DEFAULT_REFERENCE_DBM, exponent=DEFAULT_EXPONENT):
        self.reader = reader or (lambda: qareeb_net.snapshot() if qareeb_net else {})
        self.interval = max(1.0, float(interval))
        self.history = max(10, int(history))
        self.reference_dbm = reference_dbm
        self.exponent = exponent
        self.samples = []
        self.changes = []
        self.lock = threading.RLock()
        self.running = False
        self.thread = None
        self.ftm = None
        self.last = {}

    # -- one reading -------------------------------------------------------
    def sample(self):
        """Take one reading and fold it into the history. Safe to call by hand."""
        try:
            snap = self.reader() or {}
        except Exception as exc:                      # a broken tool must not kill the timer
            snap = {"error": str(exc)}
        now = int(time.time())
        point = {
            "t": now,
            "rssi_dbm": snap.get("rssi_dbm"),
            "ssid": snap.get("ssid"),
            "bssid": snap.get("bssid"),
            "frequency_mhz": snap.get("frequency_mhz"),
            "channel": snap.get("channel"),
            "width_mhz": snap.get("width_mhz"),
            "link_speed_mbps": snap.get("link_speed_mbps"),
            "interface": snap.get("interface"),
            "interface_status": snap.get("interface_status"),
            "ipv4": snap.get("ipv4"),
            "network_type": snap.get("network_type"),
            "error": snap.get("error", ""),
        }
        with self.lock:
            previous = self.last
            if previous and self._changed(previous, point):
                self.changes.append({
                    "t": now,
                    "what": self._change_kind(previous, point),
                    "from": self._link_name(previous),
                    "to": self._link_name(point),
                })
                if len(self.changes) > 100:
                    del self.changes[:50]
            self.last = point
            self.samples.append(point)
            if len(self.samples) > self.history:
                del self.samples[:len(self.samples) - self.history]
        return point

    @staticmethod
    def _link_name(point):
        return "%s%s" % (point.get("ssid") or point.get("interface") or "؟",
                         (" · " + point["bssid"]) if point.get("bssid") else "")

    @staticmethod
    def _changed(before, after):
        for key in ("ssid", "bssid", "ipv4", "interface", "interface_status"):
            if before.get(key) != after.get(key):
                return True
        return False

    @staticmethod
    def _change_kind(before, after):
        if before.get("interface_status") == "up" and after.get("interface_status") != "up":
            return "interface-down"
        if before.get("interface_status") != "up" and after.get("interface_status") == "up":
            return "interface-up"
        if before.get("bssid") != after.get("bssid") and after.get("bssid"):
            return "roamed"
        if before.get("ipv4") != after.get("ipv4") and after.get("ipv4"):
            return "address-changed"
        return "link-changed"

    # -- the timer ---------------------------------------------------------
    def start(self):
        if self.running:
            return
        self.running = True

        def loop():
            while self.running:
                self.sample()
                time.sleep(self.interval)

        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False

    # -- what the window asks for -----------------------------------------
    def status(self):
        with self.lock:
            samples = [dict(item) for item in self.samples]
            changes = [dict(item) for item in self.changes][-20:]
            last = dict(self.last)
        estimate = distance_estimate(last.get("rssi_dbm"), self.reference_dbm, self.exponent)
        return {
            "available": bool(last),
            "now": last,
            "stats": summarise(samples),
            "samples": samples[-120:],
            "changes": changes,
            "distance": estimate,
            "ftm": self.ftm,
            "interval_s": self.interval,
            "note": "المسافة تقدير من الإشارة، مش قياس. النطاق بيوضح الفرق.",
        }

    def probe_ftm(self, runner=None):
        """Ask the driver whether real ranging is on the table."""
        if qareeb_net is None:
            return self.ftm
        runner = runner or qareeb_net._run
        import shutil
        path = shutil.which("iw")
        if not path:
            self.ftm = {"ftm": False, "role": "", "supported": [],
                        "error": "iw مش مثبت"}
            return self.ftm
        code, out, err = runner([path, "list"])
        if code != 0:
            reason = (err or "").strip().splitlines()
            reason = reason[0][:120] if reason else "exit %d" % code
            self.ftm = {"ftm": False, "role": "", "supported": [], "error": reason}
            return self.ftm
        self.ftm = parse_iw_list(out)
        return self.ftm
