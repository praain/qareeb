#!/usr/bin/env python3
"""Network information test: the parsers, the assembly, and this machine's own picture.

Two halves. The first drives every parser with text captured from the tools, so the
reading is checked without needing a Wi-Fi card in the machine running the test.
The second asks the module about the real machine and checks only what must hold
everywhere: the documented keys exist, nothing is invented, and every empty field
carries the reason it is empty.

Run:  python3 linux/tests/net_test.py
"""

import importlib.machinery
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-600:]))


def load_net():
    loader = importlib.machinery.SourceFileLoader("qareeb_net", os.path.join(LINUX, "qareeb_net.py"))
    spec = importlib.util.spec_from_loader("qareeb_net", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


net = load_net()

IP_ADDR = json.dumps([
    {"ifindex": 1, "ifname": "lo", "flags": ["LOOPBACK", "UP"], "mtu": 65536,
     "link_type": "loopback", "address": "00:00:00:00:00:00",
     "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}]},
    {"ifindex": 3, "ifname": "wlan0", "flags": ["BROADCAST", "UP"], "mtu": 1500,
     "link_type": "ether", "address": "3c:52:82:1a:9b:04",
     "addr_info": [{"family": "inet", "local": "192.168.1.24", "prefixlen": 24},
                   {"family": "inet6", "local": "fe80::3e52:82ff:fe1a:9b04", "prefixlen": 64},
                   {"family": "inet6", "local": "2a02:cb80:40b0::24", "prefixlen": 64}]},
])

IP_ROUTE = json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "wlan0", "metric": 600}])

NMCLI_WIFI = ("no:Neighbour:11\\:22\\:33\\:44\\:55\\:66:6:2437:130 Mbit/s:61\n"
              "yes:بيت-إبراهيم:AA\\:BB\\:CC\\:DD\\:EE\\:FF:36:5180:866 Mbit/s:72\n")

IW_LINK = """Connected to AA:BB:CC:DD:EE:FF (on wlan0)
\tSSID: بيت-إبراهيم
\tfreq: 5180
\tsignal: -54 dBm
\ttx bitrate: 866.7 MBit/s
\trx bitrate: 780.0 MBit/s
"""

IW_INFO = "\tchannel 36 (5180 MHz), width: 80 MHz, center1: 5210 MHz\n"

PROC_WIRELESS = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
 wlan0: 0000   62.  -52.  -256        0      0      0      0      0        0
"""

RESOLV = "# generated\nnameserver 192.168.1.1\nnameserver 1.1.1.1\nnameserver 192.168.1.1\n"


def fake_runner(answers):
    """A stand-in for the shell: canned text per command, nothing executed."""
    def run(args):
        key = " ".join(args)
        for pattern, (code, out) in answers.items():
            if pattern in key:
                return code, out, ""
        return 1, "", "no answer for %s" % key
    return run


def main():
    # ---- parsers ---------------------------------------------------------
    fields = net.split_terse("yes:بيت-إبراهيم:AA\\:BB\\:CC\\:DD\\:EE\\:FF:36:5180:866 Mbit/s:72")
    check("nmcli terse output splits on its escaped colons",
          fields[:3] == ["yes", "بيت-إبراهيم", "AA:BB:CC:DD:EE:FF"] and fields[3] == "36", fields)

    check("the channel comes from the frequency, 2.4 and 5 GHz",
          (net.channel_for(2412), net.channel_for(2437), net.channel_for(2484),
           net.channel_for(5180), net.channel_for(5955)) == (1, 6, 14, 36, 1),
          [net.channel_for(f) for f in (2412, 2437, 2484, 5180, 5955)])
    check("an unknown frequency has no channel", net.channel_for(0) is None)

    interfaces = net.parse_ip_addr(IP_ADDR)
    wifi = next(i for i in interfaces if i["name"] == "wlan0")
    check("the interface list carries the MAC, the addresses and the state",
          wifi["mac"] == "3c:52:82:1a:9b:04" and wifi["ipv4"][0]["address"] == "192.168.1.24"
          and wifi["ipv4"][0]["prefix"] == 24 and wifi["up"] and wifi["kind"] == "wifi", wifi)
    check("a link-local IPv6 address is kept apart from the global one",
          [a["address"] for a in wifi["ipv6"]] == ["2a02:cb80:40b0::24"]
          and len(wifi["ipv6_link_local"]) == 1, wifi["ipv6"])

    route = net.parse_default_route(IP_ROUTE)
    check("the default route gives the gateway and the interface",
          route.get("gateway") == "192.168.1.1" and route.get("interface") == "wlan0", route)

    ap = net.parse_nmcli_wifi(NMCLI_WIFI)
    check("the active access point is the one marked active",
          ap.get("ssid") == "بيت-إبراهيم" and ap.get("channel") == 36
          and ap.get("frequency_mhz") == 5180 and ap.get("link_speed_mbps") == 866
          and ap.get("signal_percent") == 72, ap)

    link = net.parse_iw_link(IW_LINK)
    check("iw link gives the signal in dBm and the rate",
          link.get("rssi_dbm") == -54 and link.get("frequency_mhz") == 5180
          and link.get("link_speed_mbps") == 866 and link.get("bssid") == "AA:BB:CC:DD:EE:FF", link)
    check("an unconnected interface reads as not connected",
          net.parse_iw_link("Not connected.\n") == {"connected": False})

    detail = net.parse_iw_info(IW_INFO)
    check("iw info gives the channel and the width",
          detail.get("channel") == 36 and detail.get("width_mhz") == 80, detail)

    proc = net.parse_proc_wireless(PROC_WIRELESS)
    check("the /proc fallback gives the level in dBm",
          proc.get("wlan0", {}).get("rssi_dbm") == -52, proc)

    check("resolv.conf nameservers are read once each, in order",
          net.parse_resolv_conf(RESOLV) == ["192.168.1.1", "1.1.1.1"],
          net.parse_resolv_conf(RESOLV))

    # ---- the whole picture, from canned tool output ----------------------
    answers = {
        "addr": (0, IP_ADDR),
        "route show default": (0, IP_ROUTE),
        "device wifi": (0, NMCLI_WIFI),
        "dev wlan0 link": (0, IW_LINK),
        "dev wlan0 info": (0, IW_INFO),
        "--version": (0, "ip utility, iproute2-6.1.0"),
    }
    runner = fake_runner(answers)
    probe = {"tools": {"ip": {"path": "/usr/bin/ip", "works": True},
                       "nmcli": {"path": "/usr/bin/nmcli", "works": True},
                       "iw": {"path": "/usr/sbin/iw", "works": True}},
             "root": False, "proc_wireless": False, "resolv_conf": True}
    real_open = open

    def fake_open(path, *args, **kwargs):
        if path == "/etc/resolv.conf":
            import io
            return io.StringIO(RESOLV)
        return real_open(path, *args, **kwargs)

    net.open = fake_open
    try:
        snap = net.snapshot(runner=runner, probe_result=probe)
    finally:
        net.open = real_open

    check("the snapshot names the interface, its state and its MAC",
          snap["interface"] == "wlan0" and snap["interface_status"] == "up"
          and snap["mac"] == "3c:52:82:1a:9b:04", snap)
    check("IPv4, subnet, gateway and the default route are filled",
          snap["ipv4"] == "192.168.1.24" and snap["subnet"] == "192.168.1.24/24"
          and snap["gateway"] == "192.168.1.1"
          and snap["default_route"] == "default via 192.168.1.1 dev wlan0", snap)
    check("the Wi-Fi fields come from the tools, with the source named",
          snap["ssid"] == "بيت-إبراهيم" and snap["bssid"] == "AA:BB:CC:DD:EE:FF"
          and snap["rssi_dbm"] == -54 and snap["channel"] == 36
          and snap["width_mhz"] == 80 and snap["sources"].get("ssid") == "nmcli", snap)
    check("the DNS servers are listed", snap["dns"] == ["192.168.1.1", "1.1.1.1"], snap["dns"])
    check("the network type is read from the interface",
          snap["network_type"] == "wifi", snap["network_type"])

    # ---- a machine with nothing installed --------------------------------
    empty_probe = {"tools": {name: {"path": "", "works": False, "error": "not installed"}
                             for name in net.TOOLS},
                   "root": False, "proc_wireless": False, "resolv_conf": False}
    bare = net.snapshot(runner=fake_runner({}), probe_result=empty_probe)
    check("with no tools every field is empty and says why",
          bare["ssid"] is None and bare["ipv4"] is None
          and "ssid" in (bare.get("unavailable") or {})
          and bare.get("errors"), (bare.get("unavailable"), bare.get("errors")))
    check("nothing is invented when nothing can be read",
          all(bare[field] is None for field in ("ssid", "bssid", "rssi_dbm", "gateway",
                                                "ipv4", "ipv6", "mac")), bare)

    # ---- this machine, for real -----------------------------------------
    live = net.snapshot()
    check("the real machine answers without crashing",
          isinstance(live, dict) and "probe" in live and "interfaces" in live, list(live)[:8])
    check("the real probe says which tools exist",
          set(live["probe"]["tools"]) == set(net.TOOLS), live["probe"]["tools"])
    check("every empty field on the real machine carries a reason",
          all(field in (live.get("unavailable") or {}) for field in net.FIELDS
              if live.get(field) is None),
          [f for f in net.FIELDS if live.get(f) is None and f not in (live.get("unavailable") or {})])
    check("a filled field names where it came from",
          all(live.get("sources", {}).get(field) for field in net.FIELDS
              if live.get(field) is not None),
          {f: live.get(f) for f in net.FIELDS if live.get(f) is not None})

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
