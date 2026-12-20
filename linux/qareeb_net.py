#!/usr/bin/env python3
"""qareeb_net.py - what this machine's network really is, and what it took to read it.

Every field is either a real reading with its source, or None with the reason it
could not be read. Nothing here is estimated and nothing is invented: the module
first probes which tools exist and what they are allowed to do, then asks them,
and hands back the probe alongside the values so the window can say why a field is
empty instead of showing a made-up number.

Read-only. No subprocess runs without a timeout, no command changes anything, and
nothing here needs root: the tools that do (iw's link query on most drivers) are
tried anyway and reported as "needs a privilege" when they refuse.
"""

import json
import os
import re
import shutil
import subprocess
import time

# The tools this module knows how to read. Order matters: the first one that
# answers a field wins, and the source travels with the value.
TOOLS = ("ip", "nmcli", "iw")
TIMEOUT = 3.0

FIELDS = ("ssid", "bssid", "ipv4", "ipv6", "mac", "gateway", "dns", "subnet",
          "interface", "interface_status", "default_route", "frequency_mhz", "channel",
          "width_mhz", "link_speed_mbps", "rssi_dbm", "noise_dbm", "network_type")


def _run(args, timeout=TIMEOUT):
    """Run one read-only command and hand back (code, stdout, stderr)."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout or "", done.stderr or ""
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


VERSION_ARGS = {"ip": ["-V"], "nmcli": ["--version"], "iw": ["--version"]}
# When the version flag is not understood, a cheap read proves the tool runs.
PROBE_ARGS = {"ip": ["-j", "link"], "nmcli": ["-t", "general"], "iw": ["dev"]}


def probe(runner=None):
    """Which tools exist, what they answer, and whether this process is root."""
    runner = runner or _run
    tools = {}
    for name in TOOLS:
        path = shutil.which(name)
        entry = {"path": path or "", "version": "", "works": False, "error": ""}
        if path:
            code, out, err = runner([path] + VERSION_ARGS.get(name, ["--version"]))
            entry["version"] = (out or err).strip().splitlines()[0][:80] if (out or err) else ""
            entry["works"] = code == 0
            if code != 0:
                # Some builds do not answer a version flag; ask them something harmless.
                probe_code, probe_out, probe_err = runner([path] + PROBE_ARGS.get(name, []))
                entry["works"] = probe_code == 0
                if not entry["works"]:
                    entry["error"] = (probe_err or err or "").strip()[:120]
        else:
            entry["error"] = "مش مثبت"
        tools[name] = entry
    return {
        "tools": tools,
        "root": (os.geteuid() == 0) if hasattr(os, "geteuid") else False,
        "proc_wireless": os.path.exists("/proc/net/wireless"),
        "resolv_conf": os.path.exists("/etc/resolv.conf"),
        "generated": int(time.time()),
    }


# ------------------------------------------------------------------ parsers
# Each parser is pure: text in, values out. That is what the tests drive.

def split_terse(line):
    """One line of `nmcli -t` output, split on its escaped colons."""
    fields, current, escaped = [], [], False
    for char in line:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    fields.append("".join(current))
    return fields


def channel_for(freq_mhz):
    """The channel a centre frequency belongs to, or None for anything unknown."""
    try:
        freq = int(freq_mhz)
    except (TypeError, ValueError):
        return None
    if freq == 2484:
        return 14
    if 2412 <= freq <= 2472:
        return (freq - 2407) // 5
    if 5000 <= freq <= 5900:
        return (freq - 5000) // 5
    if 5955 <= freq <= 7115:
        return (freq - 5950) // 5
    return None


def parse_ip_addr(text):
    """`ip -j addr`: interfaces with their addresses, MAC and state."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        name = str(item.get("ifname") or "")
        if not name:
            continue
        ipv4, ipv6 = [], []
        for addr in item.get("addr_info") or []:
            info = {"address": str(addr.get("local") or ""),
                    "prefix": int(addr.get("prefixlen") or 0)}
            if not info["address"]:
                continue
            if addr.get("family") == "inet":
                ipv4.append(info)
            elif addr.get("family") == "inet6":
                ipv6.append(info)
        link_type = str(item.get("link_type") or "")
        kind = "other"
        if name == "lo" or link_type == "loopback":
            kind = "loopback"
        elif name.startswith(("wlan", "wlp", "wlx")):
            kind = "wifi"
        elif name.startswith(("eth", "enp", "eno", "ens")):
            kind = "ethernet"
        out.append({
            "name": name,
            "kind": kind,
            "mac": str(item.get("address") or ""),
            "mtu": int(item.get("mtu") or 0),
            "up": "UP" in (item.get("flags") or []),
            "ipv4": ipv4,
            "ipv6": [info for info in ipv6 if not info["address"].startswith("fe80")],
            "ipv6_link_local": [info for info in ipv6 if info["address"].startswith("fe80")],
        })
    return out


def parse_default_route(text):
    """`ip -j route show default`: the gateway and the device it goes out of."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return {}
    for item in data if isinstance(data, list) else []:
        if item.get("dst") in ("default", None) and item.get("gateway"):
            return {"gateway": str(item.get("gateway") or ""),
                    "interface": str(item.get("dev") or ""),
                    "metric": int(item.get("metric") or 0),
                    "raw": "default via %s dev %s" % (item.get("gateway"), item.get("dev"))}
    return {}


def parse_resolv_conf(text):
    """The nameservers in /etc/resolv.conf, in order."""
    servers = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("nameserver"):
            parts = line.split()
            if len(parts) > 1 and parts[1] not in servers:
                servers.append(parts[1])
    return servers


def parse_nmcli_wifi(text):
    """`nmcli -t -f ACTIVE,SSID,BSSID,CHAN,FREQ,RATE,SIGNAL dev wifi`: the active AP."""
    for line in (text or "").splitlines():
        fields = split_terse(line)
        if len(fields) < 7 or fields[0] != "yes":
            continue
        rate = fields[5]
        speed = None
        match = re.search(r"([\d.]+)", rate or "")
        if match:
            speed = int(float(match.group(1)))
        signal = None
        try:
            signal = int(fields[6])
        except ValueError:
            signal = None
        return {
            "ssid": fields[1],
            "bssid": fields[2],
            "channel": int(fields[3]) if fields[3].isdigit() else None,
            "frequency_mhz": int(fields[4]) if fields[4].isdigit() else None,
            "link_speed_mbps": speed,
            "signal_percent": signal,
        }
    return {}


def parse_nmcli_devices(text):
    """`nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status`."""
    devices = []
    for line in (text or "").splitlines():
        fields = split_terse(line)
        if len(fields) < 4:
            continue
        devices.append({"name": fields[0], "type": fields[1], "state": fields[2],
                        "connection": fields[3]})
    return devices


def parse_iw_link(text):
    """`iw dev <if> link`: the AP, the frequency, the signal and the rates."""
    out = {"connected": False}
    body = text or ""
    if "Not connected" in body:
        return out
    match = re.search(r"Connected to ([0-9a-f:]{17})", body, re.I)
    if not match:
        return out
    out["connected"] = True
    out["bssid"] = match.group(1).upper()
    for key, pattern in (("ssid", r"SSID:\s*(.+)"),
                         ("frequency_mhz", r"freq:\s*(\d+)"),
                         ("rssi_dbm", r"signal:\s*(-?\d+)"),
                         ("tx_bitrate", r"tx bitrate:\s*([\d.]+) MBit/s")):
        found = re.search(pattern, body)
        if not found:
            continue
        value = found.group(1).strip()
        if key in ("frequency_mhz", "rssi_dbm"):
            out[key] = int(value)
        elif key == "tx_bitrate":
            out["link_speed_mbps"] = int(float(value))
        else:
            out[key] = value
    return out


def parse_iw_info(text):
    """`iw dev <if> info`: the channel, its centre frequency and its width."""
    body = text or ""
    out = {}
    match = re.search(r"channel (\d+) \((\d+) MHz\)(?:,\s*width: (\d+) MHz)?", body)
    if match:
        out["channel"] = int(match.group(1))
        out["frequency_mhz"] = int(match.group(2))
        if match.group(3):
            out["width_mhz"] = int(match.group(3))
    return out


def parse_proc_wireless(text):
    """`/proc/net/wireless`: the fallback that works without any privilege."""
    out = {}
    for line in (text or "").splitlines():
        if ":" not in line or line.lstrip().startswith(("Inter-", "face")):
            continue
        name, _, rest = line.partition(":")
        values = rest.split()
        if len(values) < 4:
            continue
        try:
            level = float(values[2].rstrip("."))
        except ValueError:
            continue
        out[name.strip()] = {"rssi_dbm": int(level),
                             "quality": values[1].rstrip("."),
                             "noise_dbm": int(float(values[3].rstrip("."))) if
                             values[3].rstrip(".").lstrip("-").isdigit() else None}
    return out


# ------------------------------------------------------------------ snapshot

def snapshot(runner=None, probe_result=None):
    """The whole picture, with the source of every value and the reason for every gap."""
    runner = runner or _run
    info = probe_result or probe(runner)
    tools = info.get("tools", {})

    def call(name, args):
        entry = tools.get(name) or {}
        path = entry.get("path")
        if not path:
            return None, "مش مثبت"
        code, out, err = runner([path] + args)
        if code != 0:
            reason = (err or "").strip().splitlines()
            reason = reason[0][:120] if reason else "exit %d" % code
            if "not permitted" in reason.lower() or "operation not permitted" in reason.lower() \
                    or "permission denied" in reason.lower():
                reason = "محتاج صلاحية (CAP_NET_ADMIN)"
            return None, reason
        return out, ""

    result = {field: None for field in FIELDS}
    result.update({"sources": {}, "errors": [], "interfaces": [], "probe": info,
                   "generated": int(time.time())})

    # -- interfaces, addresses, MAC, state (unprivileged) -------------------
    out, err = call("ip", ["-j", "addr"])
    interfaces = parse_ip_addr(out or "") if out else []
    if not interfaces and err:
        result["errors"].append({"field": "interfaces", "tool": "ip", "reason": err})
    result["interfaces"] = interfaces

    out, err = call("ip", ["-j", "route", "show", "default"])
    route = parse_default_route(out or "") if out else {}
    if route:
        result["gateway"] = route.get("gateway") or None
        result["default_route"] = route.get("raw") or None
        result["sources"]["gateway"] = "ip"
        result["sources"]["default_route"] = "ip"
    elif err:
        result["errors"].append({"field": "gateway", "tool": "ip", "reason": err})

    # The active interface is the one the default route goes out of, else the first
    # one that is up and is not loopback.
    active = None
    if route.get("interface"):
        active = next((i for i in interfaces if i["name"] == route["interface"]), None)
    if active is None:
        active = next((i for i in interfaces if i["up"] and i["kind"] != "loopback"), None)
    if active is not None:
        result["interface"] = active["name"]
        result["interface_status"] = "up" if active["up"] else "down"
        result["mac"] = active["mac"] or None
        result["sources"].update({"interface": "ip", "interface_status": "ip", "mac": "ip"})
        if active["ipv4"]:
            first = active["ipv4"][0]
            result["ipv4"] = first["address"]
            result["subnet"] = "%s/%d" % (first["address"], first["prefix"])
            result["sources"].update({"ipv4": "ip", "subnet": "ip"})
        if active["ipv6"]:
            result["ipv6"] = active["ipv6"][0]["address"]
            result["sources"]["ipv6"] = "ip"
        result["network_type"] = active["kind"]
        result["sources"]["network_type"] = "interface"

    # -- DNS (unprivileged) ------------------------------------------------
    if info.get("resolv_conf"):
        try:
            with open("/etc/resolv.conf", "r", encoding="utf-8") as handle:
                servers = parse_resolv_conf(handle.read())
            if servers:
                result["dns"] = servers
                result["sources"]["dns"] = "resolv.conf"
                if servers == ["127.0.0.53"]:
                    result["errors"].append({"field": "dns", "tool": "resolv.conf",
                                             "reason": "systemd-resolved stub, the real servers "
                                                       "are behind it"})
        except OSError as exc:
            result["errors"].append({"field": "dns", "tool": "resolv.conf", "reason": str(exc)})

    # -- Wi-Fi: nmcli first, iw second, /proc last -------------------------
    wifi = {}
    out, err = call("nmcli", ["-t", "-f", "ACTIVE,SSID,BSSID,CHAN,FREQ,RATE,SIGNAL",
                              "device", "wifi"])
    if out:
        wifi = parse_nmcli_wifi(out)
        if wifi:
            for key, field in (("ssid", "ssid"), ("bssid", "bssid"), ("frequency_mhz",
                                                                     "frequency_mhz"),
                               ("channel", "channel"), ("link_speed_mbps", "link_speed_mbps")):
                if wifi.get(key) not in (None, ""):
                    result[field] = wifi[key]
                    result["sources"][field] = "nmcli"
    elif err:
        result["errors"].append({"field": "wifi", "tool": "nmcli", "reason": err})

    if result["interface"] and tools.get("iw", {}).get("path"):
        out, err = call("iw", ["dev", result["interface"], "link"])
        link = parse_iw_link(out or "") if out else {}
        if link.get("connected"):
            for key, field in (("ssid", "ssid"), ("bssid", "bssid"),
                               ("frequency_mhz", "frequency_mhz"), ("rssi_dbm", "rssi_dbm"),
                               ("link_speed_mbps", "link_speed_mbps")):
                if link.get(key) not in (None, "") and result[field] in (None, ""):
                    result[field] = link[key]
                    result["sources"][field] = "iw"
        elif err and "not permitted" in err.lower():
            result["errors"].append({"field": "wifi", "tool": "iw", "reason": err})
        out, err = call("iw", ["dev", result["interface"], "info"])
        detail = parse_iw_info(out or "") if out else {}
        for key, field in (("channel", "channel"), ("frequency_mhz", "frequency_mhz"),
                           ("width_mhz", "width_mhz")):
            if detail.get(key) not in (None, "") and result[field] in (None, ""):
                result[field] = detail[key]
                result["sources"][field] = "iw"

    if info.get("proc_wireless") and result["interface"]:
        try:
            with open("/proc/net/wireless", "r", encoding="utf-8") as handle:
                proc = parse_proc_wireless(handle.read())
            mine = proc.get(result["interface"]) or {}
            if mine.get("rssi_dbm") is not None and result["rssi_dbm"] is None:
                result["rssi_dbm"] = mine["rssi_dbm"]
                result["sources"]["rssi_dbm"] = "/proc/net/wireless"
            if mine.get("noise_dbm") is not None and result["noise_dbm"] is None:
                result["noise_dbm"] = mine["noise_dbm"]
                result["sources"]["noise_dbm"] = "/proc/net/wireless"
        except OSError as exc:
            result["errors"].append({"field": "rssi_dbm", "tool": "/proc/net/wireless",
                                     "reason": str(exc)})

    if result["channel"] is None and result["frequency_mhz"] is not None:
        result["channel"] = channel_for(result["frequency_mhz"])
        if result["channel"] is not None:
            result["sources"]["channel"] = "computed from the frequency"

    # Anything still missing gets its reason written down, so the window can say why.
    reasons = {
        "ssid": "مفيش اتصال واي فاي",
        "bssid": "مفيش اتصال واي فاي",
        "rssi_dbm": "مفيش قراءة إشارة؛ iw محتاج صلاحية على أغلب التعريفات",
        "width_mhz": "عرض القناة محتاج iw بصلاحية",
        "noise_dbm": "الضجيج مش متاح بدون صلاحية على أغلب التعريفات",
        "ipv6": "مفيش عنوان IPv6 عام على الواجهة",
        "gateway": "مفيش مسار افتراضي",
    }
    codes = {"ssid": "no-wifi", "bssid": "no-wifi", "rssi_dbm": "no-signal",
             "width_mhz": "needs-privilege", "noise_dbm": "noise-needs-privilege",
             "ipv6": "no-ipv6", "gateway": "no-route"}
    for field in FIELDS:
        if result[field] is None:
            result.setdefault("unavailable", {})[field] = reasons.get(field, "مش متاح")
            result.setdefault("unavailable_codes", {})[field] = codes.get(field, "unknown")
    result["network_type"] = result["network_type"] or "none"
    return result


if __name__ == "__main__":
    import pprint
    pprint.pprint(snapshot())
