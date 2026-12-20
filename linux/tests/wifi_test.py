#!/usr/bin/env python3
"""Wi-Fi monitoring test: the readings, the changes, and the distance estimate.

The estimate is the part worth being careful about: it must come with a range, it
must refuse nonsense input, and it must never appear for something that is not an
RSSI reading. The rest checks the ring buffer, the change events and the FTM answer.

Run:  python3 linux/tests/wifi_test.py
"""

import importlib.machinery
import importlib.util
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


wifi = load("qareeb_wifi", os.path.join(LINUX, "qareeb_wifi.py"))
net = load("qareeb_net", os.path.join(LINUX, "qareeb_net.py"))
wifi.qareeb_net = net


def reading(**fields):
    base = {"ssid": "بيت-إبراهيم", "bssid": "AA:BB:CC:DD:EE:FF", "rssi_dbm": -55,
            "frequency_mhz": 5180, "channel": 36, "width_mhz": 80,
            "link_speed_mbps": 866, "interface": "wlan0", "interface_status": "up",
            "ipv4": "192.168.1.24", "network_type": "wifi"}
    base.update(fields)
    return base


def main():
    # ---- the distance estimate ------------------------------------------
    exact = wifi.distance_meters(-70, reference_dbm=-40, exponent=2.0)
    check("the path loss model matches the formula at 1 m reference",
          abs(exact - 31.62) < 0.05, exact)
    check("a stronger signal is a shorter distance",
          wifi.distance_meters(-50) < wifi.distance_meters(-70))
    check("nonsense readings have no distance",
          wifi.distance_meters(-200) is None and wifi.distance_meters(5) is None
          and wifi.distance_meters(None) is None and wifi.distance_meters("x") is None,
          [wifi.distance_meters(v) for v in (-200, 5, None, "x")])
    check("a broken exponent has no distance",
          wifi.distance_meters(-60, exponent=0) is None
          and wifi.distance_meters(-60, exponent=99) is None)

    estimate = wifi.distance_estimate(-70, reference_dbm=-40, exponent=2.7)
    check("the estimate always carries a range, not a single number",
          estimate and estimate["is_estimate"] and len(estimate["range_m"]) == 2
          and estimate["range_m"][0] < estimate["meters"] < estimate["range_m"][1], estimate)
    check("the estimate names its method and its reference",
          estimate["method"] == "log-distance path loss"
          and estimate["reference_dbm"] == -40, estimate)

    # ---- FTM -------------------------------------------------------------
    with_ftm = wifi.parse_iw_list("""\tSupported extended features:
\t\t* [ FTM_RESPONDER ]
\t\t* [ FTM_INITIATOR ]
""")
    check("a card that advertises FTM is reported as such",
          with_ftm["ftm"] and with_ftm["role"] in ("responder", "initiator"), with_ftm)
    without = wifi.parse_iw_list("\tSupported extended features:\n\t\t* [ 4WAY_HANDSHAKE_STA_PSK ]\n")
    check("a card without FTM is reported as without", not without["ftm"], without)

    # ---- the ring buffer and the statistics -----------------------------
    readings = [reading(rssi_dbm=value) for value in range(-40, -52, -1)]
    queue = list(readings)
    monitor = wifi.WifiMonitor(reader=lambda: queue.pop(0) if queue else reading(),
                               interval=1.0, history=10)
    for _ in range(len(readings)):
        monitor.sample()
    status = monitor.status()
    check("the history keeps only what fits",
          len(status["samples"]) == 10, len(status["samples"]))
    check("average, best and worst are over the kept readings",
          status["stats"]["count"] == 10 and status["stats"]["best"] == -42
          and status["stats"]["worst"] == -51, status["stats"])

    # ---- changes ---------------------------------------------------------
    sequence = [reading(), reading(), reading(bssid="11:22:33:44:55:66", ssid="شبكة تانية"),
                reading(bssid="11:22:33:44:55:66", ssid="شبكة تانية", ipv4="192.168.1.99"),
                reading(bssid="11:22:33:44:55:66", ssid="شبكة تانية", ipv4="192.168.1.99",
                        interface_status="down")]
    steps = list(sequence)
    changer = wifi.WifiMonitor(reader=lambda: steps.pop(0) if steps else reading())
    for _ in range(len(sequence)):
        changer.sample()
    kinds = [change["what"] for change in changer.status()["changes"]]
    check("a new access point is recorded as a roam", kinds.count("roamed") == 1, kinds)
    check("a new address is recorded as an address change",
          kinds.count("address-changed") == 1, kinds)
    check("the interface going down is recorded as such",
          kinds.count("interface-down") == 1, kinds)
    check("a change carries what it changed from and to",
          any(change["from"] and change["to"] for change in changer.status()["changes"]),
          changer.status()["changes"][:2])

    # ---- the status the window reads ------------------------------------
    idle = wifi.WifiMonitor(reader=lambda: {"error": "no tools"})
    idle.sample()
    check("a machine with no Wi-Fi still answers, without inventing a distance",
          idle.status()["distance"] is None and idle.status()["now"]["rssi_dbm"] is None,
          idle.status()["now"])
    check("the status says the distance is an estimate",
          "تقدير" in wifi.WifiMonitor(reader=lambda: reading()).status()["note"])

    # ---- the timer -------------------------------------------------------
    ticks = []
    timer = wifi.WifiMonitor(reader=lambda: (ticks.append(1), reading())[1], interval=1.0)
    timer.start()
    time.sleep(1.4)
    timer.stop()
    check("the timer takes readings on its own", len(ticks) >= 1, len(ticks))

    # ---- this machine, for real -----------------------------------------
    live = wifi.WifiMonitor()
    live.sample()
    live.probe_ftm()
    state = live.status()
    check("the real machine gives a status with every documented key",
          set(["available", "now", "stats", "samples", "changes", "distance", "ftm",
               "interval_s", "note"]) <= set(state), list(state))
    check("the real FTM answer is either supported or explained",
          isinstance(state["ftm"], dict) and ("ftm" in state["ftm"]), state["ftm"])

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
