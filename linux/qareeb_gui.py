#!/usr/bin/env python3
"""qareeb-gui - the Qareeb desktop window for Linux.

A window for the same Qareeb protocol the Android app speaks: the device list with
a refresh button and an online dot, a chat window, a send-file button, and the FTP
settings. It runs a tiny local web server and opens it in the browser in app mode,
so it needs nothing beyond python3 and a browser that Parrot already has.

  qareeb-gui                 open the window
  qareeb-gui --no-browser    just serve it and print the address
  qareeb-gui --port 7777     pick the local port
"""

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# A session kept open for a paired phone. The phone sends a text over a socket that
# already exists and fails before sending anything when it has none, so the desktop
# dials back on its own instead of waiting for a tap on the phone.
KEEPALIVE_TICK = 5.0        # how often the loop looks
KEEPALIVE_FIRST_GAP = 20.0  # wait after a drop before dialling again
KEEPALIVE_MAX_GAP = 60.0    # and never less often than this
KEEPALIVE_FRESH = 600.0     # only a phone heard from in the last ten minutes


def load_core():
    """The CLI file is the protocol implementation; use it, do not copy it."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "qareeb.py"),
        os.path.join(here, "qareeb"),
        os.path.expanduser("~/.local/bin/qareeb"),
        os.path.expanduser("~/.local/bin/qareeb.py"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            # The installed CLI has no .py suffix, so name the loader explicitly.
            loader = importlib.machinery.SourceFileLoader("qareeb_core", path)
            spec = importlib.util.spec_from_loader("qareeb_core", loader)
            module = importlib.util.module_from_spec(spec)
            loader.exec_module(module)
            return module
    raise SystemExit("qareeb core not found next to qareeb-gui; reinstall with install.sh")


core = load_core()

def load_net():
    """The network module beside this file, or None when the install is older."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_net
        return qareeb_net
    except Exception:
        return None


netinfo = load_net()

def load_wifi():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_wifi
        return qareeb_wifi
    except Exception:
        return None


wifiinfo = load_wifi()

def load_registry():
    """The device registry beside this file, or None when the install is older."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_registry
        return qareeb_registry
    except Exception:
        return None


registryinfo = load_registry()


def load_transfer():
    """The transfer queue beside this file, or None when the install is older."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_transfer
        return qareeb_transfer
    except Exception:
        return None


transferinfo = load_transfer()


def load_events():
    """The live-event bus beside this file, or None when the install is older."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_events
        return qareeb_events
    except Exception:
        return None


eventinfo = load_events()


def load_secure():
    """The TLS identity module beside this file, or None when the install is older."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import qareeb_secure
        return qareeb_secure
    except Exception:
        return None


secureinfo = load_secure()

SETTINGS_PATH = os.path.join(core.CONFIG_DIR, "qareeb", "desktop.json")

# Call deadlines. A real phone on a home network can miss a frame, sit behind a
# locked screen, or accept and then answer with nothing at all. Each wait below
# ends in a message he can read on the window and a frame to the phone, instead
# of a call that sits there waiting forever.
CALL_RING_SECONDS = 45.0       # outgoing: the phone never accepts
CALL_ANSWER_SECONDS = 25.0     # accepted and offered, but no answer comes back
CALL_RETRY_SECONDS = 8.0       # send our offer once more before giving up
CALL_INCOMING_SECONDS = 60.0   # ringing here and nobody picks up
CALL_CONNECT_SECONDS = 40.0    # signalling done, but the media never connects


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def gvariant_text(text):
    """One GVariant string literal, so gdbus gets the text and not the shell's idea of it."""
    escaped = str(text).replace("\\", "\\\\").replace("'", "\\'")
    return "'" + escaped + "'"


def desktop_notify(title, body, app="قريب", timeout_ms=6000):
    """One notification on the desktop, with nothing installed for it.

    notify-send is the usual tool. When it is not there, the same notification goes
    through the session bus with gdbus (every GLib desktop ships it), then with
    dbus-send. Nothing is installed, and a machine with none of them just stays
    quiet instead of failing.
    """
    commands = []
    sender = shutil.which("notify-send")
    if sender:
        commands.append([sender, "-a", app, "-t", str(timeout_ms), "-i", "qareeb",
                         str(title), str(body)])
    gdbus = shutil.which("gdbus")
    if gdbus:
        commands.append([gdbus, "call", "--session", "--dest", "org.freedesktop.Notifications",
                         "--object-path", "/org/freedesktop/Notifications",
                         "--method", "org.freedesktop.Notifications.Notify",
                         gvariant_text(app), "0", gvariant_text("qareeb"),
                         gvariant_text(title), gvariant_text(body),
                         "@as []", "@a{sv} {}", str(int(timeout_ms))])
    dbus_send = shutil.which("dbus-send")
    if dbus_send:
        commands.append([dbus_send, "--session", "--type=method_call",
                         "--dest=org.freedesktop.Notifications",
                         "/org/freedesktop/Notifications",
                         "org.freedesktop.Notifications.Notify",
                         "string:" + str(app), "uint32:0", "string:qareeb",
                         "string:" + str(title), "string:" + str(body),
                         "array:string:", "dict:string:string:",
                         "int32:%d" % int(timeout_ms)])
    for command in commands:
        try:
            done = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=4)
            if done.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def save_settings(data):
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except OSError:
        pass


class App:
    """The window's model: discovery, sessions, chats, and the FTP server."""

    def __init__(self, args):
        self.args = args
        settings = load_settings()
        self.id, self.name = self._identity(args, settings)
        self.recv = os.path.abspath(os.path.expanduser(
            args.dir or settings.get("folder") or core.receive_dir(args)))
        os.makedirs(self.recv, exist_ok=True)
        self.client = core.Client(self.id, self.name, self.recv, args.max_file_mb, quiet=True)
        self.client.listener = self.on_event
        self.port = self.client.start_server(0)
        # This machine's TLS identity, made on first use and kept after that.
        self._secure = None
        # An encrypted channel whenever both ends can: this machine's identity is
        # made on the spot the first time, and offered in HELLO from then on.
        try:
            ident = self.secure_state()
            if secureinfo is not None and ident.get("cert"):
                self.client.enable_tls(secureinfo, ident)
        except Exception as exc:
            # An identity that cannot be made is not fatal: the channel stays in
            # the clear and the window says TLS is not ready.
            self.client.secure = None
            self.tls_error = str(exc)
        try:
            self.load_pins()
        except Exception:
            pass
        # Whether an administrative command with no signature is refused. Off
        # while the phone does not sign yet; the setting makes it mandatory.
        self.client.require_sig = bool(settings.get("require_sig", False)) or bool(
            getattr(args, "require_signature", False))
        self.ftp_server = None
        self.ftp_port = 0
        # Pure black is the default the user asked for, on a fresh profile and
        # for anything unreadable: the theme follows his choice, never the OS
        # and never the language.
        self.theme_mode = str(settings.get("mode") or "dark").lower()
        if self.theme_mode not in ("system", "light", "dark", "space"):
            self.theme_mode = "dark"
        self.theme_accent = str(settings.get("accent") or "teal").lower()
        if self.theme_accent not in ("teal", "blue", "purple", "amber", "rose"):
            self.theme_accent = "teal"
        self.ftp_on = bool(settings.get("ftp_on", True))
        # Desktop notifications: only when the window is not the thing he is looking at.
        self.notify_on = bool(settings.get("notify", True))
        # The interface language: Arabic (right to left) or English (left to right).
        self.lang = "en" if str(settings.get("lang") or "ar").lower() == "en" else "ar"
        if getattr(args, "no_notifications", False):
            self.notify_on = False
        self.window_focused = False
        # What this laptop knows about each phone, kept between runs.
        self.registry = registryinfo.Registry() if registryinfo else None
        # The transfer queue: one file at a time, each one hashed when it lands.
        self.queue = (transferinfo.TransferQueue(runner=self._transfer_runner)
                          if transferinfo else None)
        # This machine's TLS identity, made on first use and kept after that.
        self._secure = None
        self.tls_error = ""
        self.focus_at = 0.0
        self.ftp_wanted_port = int(getattr(args, "ftp_port", 0) or settings.get("ftp_port")
                                   or core.FTP_PORT)
        self.ftp_user = settings.get("ftp_user") or ""
        self.ftp_pin = settings.get("ftp_pin") or ""
        if self.ftp_on:
            self.start_ftp()
        self.discovery = core.Discovery(self.id, self.name, self.port, quiet=True,
                                        ftp_port=self.ftp_port)
        self.discovery.start()
        self.lock = threading.RLock()
        self.chats = {}
        self.peer_names = {}
        self.log = []
        # Every text that reached the window, newest last: its id from the phone,
        # whether it was stored, and when. A real test can read this back instead of
        # guessing whether the message arrived.
        self.text_log = []
        self.seen_texts = set()
        # Calls: the browser window owns the audio and video; this side owns the
        # signalling that rides the Qareeb link, plus the call state both sides see.
        self.client.calls_enabled = True
        self.call_cond = threading.Condition(threading.RLock())
        self.call = {"state": "idle", "peer": "", "name": "", "video": False,
                     "muted": False, "camera": False, "error": "", "since": 0, "started": 0,
                     "offer_sent": 0, "answered_at": 0, "retried": False}
        self.call_limits = {
            "ring": float(getattr(args, "call_ring_seconds", 0) or CALL_RING_SECONDS),
            "answer": float(getattr(args, "call_answer_seconds", 0) or CALL_ANSWER_SECONDS),
            "retry": float(getattr(args, "call_retry_seconds", 0) or CALL_RETRY_SECONDS),
            "incoming": float(getattr(args, "call_incoming_seconds", 0) or CALL_INCOMING_SECONDS),
            "connect": float(getattr(args, "call_connect_seconds", 0) or CALL_CONNECT_SECONDS),
        }
        self.signals = []
        self.sig_seq = 0
        # Wi-Fi over time: one sampler feeds the chart, the change log and the
        # distance estimate, and it reads through the same cached snapshot as the tab.
        self.wifi = None
        if wifiinfo is not None:
            self.wifi = wifiinfo.WifiMonitor(reader=lambda: self.net_state(max_age=2.0),
                                             interval=3.0)
            self.wifi.start()
            threading.Thread(target=self.wifi.probe_ftm, daemon=True).start()
        threading.Thread(target=self._call_watchdog, daemon=True).start()
        self.first_seen = {}
        self.files = (DemoPhoneFiles(self, args.files_demo) if getattr(args, "files_demo", "")
                      else LivePhoneFiles(self))
        self.tokens = dict(settings.get("tokens") or {})
        self.pair_keys = dict(settings.get("pair_keys") or {})
        self.client.tokens = self.tokens
        self.client.file_sink = self._pull_sink
        self.pull_records = {}
        self.pull_dest = ""
        self.pull_queue = []
        self.pull_paths = []
        self.pull_sent = []
        self.downloads = {}
        self.transfer_seq = 0
        self.files_dest = os.path.abspath(os.path.expanduser(
            getattr(args, "files_dest", "") or settings.get("files_dest")
            or os.path.join(os.path.expanduser("~"), "Downloads", "qareeb")))
        # Live monitoring: one bus carries what changed to every open window, so
        # the page stops asking for the whole state to find out that nothing did.
        self.bus = eventinfo.Bus() if eventinfo is not None else None
        self.stream_ping = float(getattr(args, "stream_ping", 0) or 15.0)
        self.events_stop = threading.Event()
        self._live_digest = {}
        if self.bus is not None:
            threading.Thread(target=self._events_ticker, daemon=True).start()
        # A text sent from the phone needs a socket that already exists. The phone
        # dials only when he taps a device, so between taps it has nothing to send
        # on and its own send fails before anything reaches this side.
        self.keepalive = {}
        self.keepalive_dials = 0
        self.keepalive_last_error = ""
        # A test needs to see two dials without waiting a minute for them.
        self.keepalive_tick = float(getattr(args, "keepalive_tick", 0) or KEEPALIVE_TICK)
        self.keepalive_gap = float(getattr(args, "keepalive_gap", 0) or KEEPALIVE_FIRST_GAP)
        threading.Thread(target=self._keepalive_loop, daemon=True).start()

    # -- topology ----------------------------------------------------------

    def topology_state(self):
        """Where each device stands, and how sure this machine is about it.

        The three states come from one rule, and the page draws what this says
        instead of working it out again:

        * connected - a TCP link to that device is open right now;
        * online    - no link, but discovery still hears it (mDNS or beacon
                      inside the freshness window);
        * offline   - neither. A device seen an hour ago is offline, and it is
                      drawn as offline even though it is still in the registry.

        The router is the default gateway the network module reads. When that
        module cannot read it, the gateway is absent rather than invented, and
        the drawing says so.
        """
        net = self.net_state(max_age=10.0) or {}
        gateway = net.get("gateway") or ""
        self_ip = net.get("ipv4") or core.local_ip()
        me = {"id": self.id, "name": self.name, "ip": self_ip,
              "kind": "laptop", "app": core.VERSION}
        try:
            devices = self.devices_snapshot().get("devices") or []
        except Exception:
            devices = []
        nodes = []
        for row in devices:
            if row.get("id") == self.id:
                continue
            if row.get("connected"):
                state = "connected"
            elif row.get("online"):
                state = "online"
            else:
                state = "offline"
            nodes.append({
                "id": row.get("id"),
                "name": row.get("name") or row.get("id"),
                "kind": row.get("kind") or "",
                "ip": row.get("ip") or "",
                "rtt_ms": row.get("rtt_ms"),
                "state": state,
                "trusted": bool(row.get("trusted")),
                "fingerprint": row.get("fingerprint") or "",
                "last_seen": row.get("last_seen"),
                "age_s": row.get("age_s"),
            })
        order = {"connected": 0, "online": 1, "offline": 2}
        nodes.sort(key=lambda node: (order.get(node["state"], 3), node["name"].lower()))
        return {
            "self": me,
            "gateway": {"ip": gateway, "known": bool(gateway), "ssid": net.get("ssid") or "",
                        "interface": net.get("interface") or "",
                        "error": net.get("error") or ""},
            "nodes": nodes,
            "counts": {state: len([node for node in nodes if node["state"] == state])
                       for state in ("connected", "online", "offline")},
            "generated": int(time.time()),
        }

    # -- live monitoring ---------------------------------------------------

    def publish_changes(self):
        """Publish what changed since the last look. Returns the kinds it sent.

        One digest per kind, so a quiet second costs three comparisons and no
        event, and a device that appears at 0.3 s of the second is out to the
        window at 1.0 s instead of at the next poll of the page.
        """
        if self.bus is None:
            return []
        sent = []
        try:
            snap = self.state()
        except Exception:
            snap = {}
        for kind, value in (("device", {"devices": snap.get("devices") or [],
                                        "peers": snap.get("peers") or []}),
                            ("call", snap.get("call") or {})):
            digest = json.dumps(value, sort_keys=True, default=str)
            if digest != self._live_digest.get(kind):
                self._live_digest[kind] = digest
                self.bus.publish(kind, value)
                sent.append(kind)
        try:
            transfers = self.transfer_state()
        except Exception:
            transfers = {}
        digest = json.dumps(transfers, sort_keys=True, default=str)
        if digest != self._live_digest.get("transfer"):
            self._live_digest["transfer"] = digest
            self.bus.publish("transfer", transfers)
            sent.append("transfer")
        return sent

    def _events_ticker(self):
        """Once a second, publish what moved. The only thing that runs on its own."""
        while not self.events_stop.wait(1.0):
            try:
                self.publish_changes()
            except Exception:
                pass

    def live_snapshot(self):
        """What a window that just connected needs before any event arrives."""
        try:
            snap = self.state()
        except Exception:
            snap = {}
        return {
            "devices": snap.get("devices") or [],
            "peers": snap.get("peers") or [],
            "call": snap.get("call") or {},
            "transfers": self.transfer_state(),
            "secure": {"available": bool((self._secure or {}).get("cert")),
                       "fingerprint": (self._secure or {}).get("fingerprint"),
                       "sign": self.client.sign_state()},
            "log": list(self.log[-40:]),
            "server_time": int(time.time() * 1000),
            "last_event": self.bus.last_id() if self.bus is not None else 0,
        }

    def stop_events(self):
        self.events_stop.set()

    def net_state(self, max_age=3.0):
        """The machine's network picture, cached briefly: reading it shells out."""
        with self.lock:
            now = time.time()
            if getattr(self, "_net_cache", None) and now - self._net_at < max_age:
                return self._net_cache
        if netinfo is None:
            return {"error": "وحدة الشبكة مش مثبتة (qareeb_net.py)"}
        try:
            snap = netinfo.snapshot()
        except Exception as exc:
            return {"error": "مش قادر أقرا الشبكة: %s" % exc}
        with self.lock:
            self._net_cache = snap
            self._net_at = time.time()
        return snap

    def log_event(self, text, key=None, **args):
        """One line in the connection log.

        ``text`` is the Arabic line the log has always carried; ``key`` names
        the same line in the page's table so English mode can render it
        without the log ever knowing which language the window is in.
        """
        entry = {"ts": int(time.time() * 1000), "text": text}
        if key:
            entry["key"] = key
            entry["args"] = args
        with self.lock:
            self.log.append(entry)
            if len(self.log) > 300:
                del self.log[:100]
        if getattr(self, "bus", None) is not None:
            self.bus.publish("log", entry)

    # -- desktop notifications ---------------------------------------------

    def set_focus(self, focused):
        """The page says whether it is the window he is looking at right now."""
        self.window_focused = bool(focused)
        self.focus_at = time.time()
        return {"ok": True, "focused": self.window_focused}

    def window_in_front(self):
        """True while the page says it is focused and that report is recent.

        A closed window stops reporting, so a stale report counts as unfocused:
        that is exactly when a notification is worth showing.
        """
        if not self.window_focused:
            return False
        return (time.time() - self.focus_at) < 40.0

    # Desktop notifications are written by the server, so they carry their own
    # two wordings and pick one by the window's language, the same as the page.
    NOTIFY_TEXT = {
        "notify.call.video": ("مكالمة فيديو", "Video call"),
        "notify.call.voice": ("مكالمة صوت", "Voice call"),
        "notify.call.from": ("من {name}", "from {name}"),
        "notify.file.in": ("وصل ملف", "File received"),
        "notify.file.name": ("{name}", "{name}"),
        "notify.device": ("جهاز", "a device"),
        "notify.file": ("ملف", "a file"),
    }

    def tr(self, key, **args):
        """One notification phrase in the window's language."""
        arabic, english = self.NOTIFY_TEXT[key]
        text = english if self.lang == "en" else arabic
        return text.format(**args) if args else text

    def notify_desktop(self, title, body):
        """A desktop notification, unless he is already looking at the window."""
        if not self.notify_on or self.window_in_front():
            return False
        threading.Thread(target=desktop_notify, args=(title, body), daemon=True).start()
        return True

    # -- a session kept open for the phone ---------------------------------

    def keepalive_targets(self):
        """Paired phones this machine knows an address for, and when they were last heard.

        Only a device that was paired (its certificate pinned) is dialled: an open
        session is authority, and this must never knock on a stranger's door.
        """
        if self.registry is None:
            return []
        now = time.time()
        out = []
        try:
            rows = self.registry.snapshot(now=now)
        except Exception:
            return []
        for row in rows:
            if not row.get("trusted"):
                continue
            host = row.get("ip") or ""
            port = int(row.get("port") or 0)
            if not host or not port:
                continue
            age = row.get("age_s")
            if age is not None and age > KEEPALIVE_FRESH:
                continue
            out.append((row["id"], host, port, row.get("name") or row["id"]))
        return out

    def keepalive_once(self, now=None):
        """One pass: dial the paired phones that are not connected right now."""
        now = time.time() if now is None else float(now)
        dialled = []
        for peer_id, host, port, name in self.keepalive_targets():
            conn = self.client.conns.get(peer_id)
            if conn is not None and not conn.closed:
                self.keepalive.pop(peer_id, None)
                continue
            slot = self.keepalive.setdefault(peer_id, {"next": now, "gap": self.keepalive_gap})
            if now < slot["next"]:
                continue
            try:
                self.client.connect({"id": peer_id, "host": host, "port": port, "name": name})
            except Exception as exc:
                slot["gap"] = min(KEEPALIVE_MAX_GAP, slot["gap"] * 2)
                slot["next"] = now + slot["gap"]
                self.keepalive_last_error = "%s: %s" % (name, exc)
                continue
            self.keepalive.pop(peer_id, None)
            self.keepalive_dials += 1
            self.log_event("فتحت جلسة مع %s" % name, "log.keepalive", name=name)
            dialled.append(peer_id)
        return dialled

    def _keepalive_loop(self):
        while True:
            time.sleep(self.keepalive_tick)
            try:
                self.keepalive_once()
            except Exception as exc:
                self.keepalive_last_error = "loop: %s" % exc

    # -- device registry ---------------------------------------------------

    def remember_device(self, device_id, **fields):
        """One line in the registry: who this device is and when it was last here.

        Nothing is invented: a field the phone did not send is left out, and the
        registry keeps what it already had.
        """
        if self.registry is None or not device_id:
            return None
        clean = {key: value for key, value in fields.items() if value not in (None, "")}
        try:
            return self.registry.record(device_id, **clean)
        except (ValueError, OSError):
            return None

    def rename_device(self, device_id, name):
        """The name he chose for a device, kept in the registry."""
        if self.registry is None:
            return {"error": "no registry"}
        row = self.registry.rename(device_id, name)
        if row is None:
            return {"error": "unknown device"}
        self.log_event("سميت الجهاز %s" % (row.get("name") or device_id),
                       "log.device.renamed", name=row.get("name") or device_id)
        return {"ok": True, "device": row}

    def forget_device(self, device_id):
        """Drop a device from the registry. The phone itself is untouched."""
        if self.registry is None:
            return {"error": "no registry"}
        gone = self.registry.get(device_id) or {}
        if not self.registry.remove(device_id):
            return {"error": "unknown device"}
        self.log_event("شلت الجهاز %s" % (gone.get("name") or device_id),
                       "log.device.forgot", name=gone.get("name") or device_id)
        return {"ok": True}

    # -- transfer queue ----------------------------------------------------

    def _transfer_runner(self, job, on_progress, should_stop):
        """Move one file: a phone file pulled here, or a local file sent there.

        The bytes come from the same FTP the phone already runs, in chunks, so a
        pause stops it in the middle of the file instead of at the end. A paused
        pull leaves a .part file and the resumed job starts that file again from
        zero: this is the one place where the queue is honest about restarting
        rather than continuing.
        """
        peer = self.find_peer(job.peer) if job.peer else {}
        host = (peer or {}).get("host") or ""
        if not host and self.registry is not None:
            known = self.registry.get(job.peer) or {}
            host = known.get("ip") or ""
        if not host:
            raise IOError("الجهاز مش موجود على الشبكة")
        user, pin = self.settings_login()
        port = int((peer or {}).get("ftp_port") or core.FTP_PORT)
        if job.direction == "in":
            return self._pull_one(job, host, port, user, pin, on_progress, should_stop)
        return self._push_one(job, host, port, user, pin, on_progress, should_stop)

    def _pull_one(self, job, host, port, user, pin, on_progress, should_stop):
        """One file from the phone, continuing a partial one where it stopped.

        The .part file on disk is the truth about how much arrived, not the job's
        counter: a pause, a crash or a closed window all leave whatever reached
        the disk, and the next run asks the server to start again from that byte
        (REST). A server that refuses REST starts the file over instead of
        failing it.
        """
        name = os.path.basename(job.remote_path.rstrip("/")) or job.name
        folder = os.path.dirname(job.path) or self.recv
        os.makedirs(folder, exist_ok=True)
        local = os.path.join(folder, name)
        part = local + ".part"
        # A file of that name already here is not overwritten: the same size means
        # it is the same file and the job is already done, and a different size
        # gets a numbered name so pulling two files that share a name loses
        # neither. An interrupted pull keeps its own name, so it can still resume.
        if not os.path.isfile(part) and os.path.isfile(local):
            if job.size and os.path.getsize(local) == job.size:
                return {"path": local, "done": job.size, "already": True}
            local = core.free_path(local)
            part = local + ".part"
        offset = 0
        if os.path.isfile(part):
            try:
                offset = os.path.getsize(part)
            except OSError:
                offset = 0
        if job.size and offset > job.size:
            offset = 0
        written = offset
        client = core.ftp_client()
        client.connect(host, port, timeout=20)
        core.ftp_login(client, user, pin)
        try:
            if job.size:
                on_progress(offset, job.size)
            try:
                return self._pull_into(client, job, part, local, offset, on_progress,
                                       should_stop, written)
            except core.ftplib.error_perm:
                # No REST on that server: the file starts again from zero.
                if offset:
                    self.log_event("السيرفر ما بيدعمش الاستكمال، هنزّل %s من الأول" % name,
                                   "log.transfer.restart", name=name)
                return self._pull_into(client, job, part, local, 0, on_progress,
                                       should_stop, 0)
        finally:
            try:
                client.quit()
            except Exception:
                pass

    def _pull_into(self, client, job, part, local, offset, on_progress, should_stop, written):
        """The transfer itself, from `offset` to the end."""
        with open(part, "ab" if offset else "wb") as handle:
            def sink(chunk):
                nonlocal written
                if should_stop():
                    raise IOError("paused")
                handle.write(chunk)
                written += len(chunk)
                on_progress(written, job.size or None)
            try:
                client.retrbinary("RETR " + job.remote_path, sink, rest=offset or None)
            except IOError:
                if should_stop():
                    return {"paused": True, "path": part, "done": written}
                raise
        os.replace(part, local)
        return {"path": local, "done": written}

    def _push_one(self, job, host, port, user, pin, on_progress, should_stop):
        """One file to the phone, continuing a half-sent one when the server says how much it has.

        An upload has no .part to consult, so the server is asked (SIZE) how many
        bytes of that name it already holds; those bytes are skipped locally and
        the rest is appended (APPE). A server that answers neither starts the
        file over rather than failing it.
        """
        remote = job.remote_path or job.name
        size = job.size or (os.path.getsize(job.path) if os.path.isfile(job.path) else 0)
        client = core.ftp_client()
        client.connect(host, port, timeout=20)
        core.ftp_login(client, user, pin)
        sent = 0
        try:
            offset = 0
            if job.done:
                try:
                    have = client.size(remote)
                except Exception:
                    have = None
                if have and 0 < have < size:
                    offset = int(have)
                    self.log_event("بكمّل %s من %d بايت" % (job.name, offset),
                                   "log.transfer.resumed", name=job.name, done=offset)
            sent = offset
            if size:
                on_progress(offset, size)
            with open(job.path, "rb") as handle:
                handle.seek(offset)

                class Source:
                    """What ftplib reads from: the file, with a stop check on every chunk."""

                    def read(self, amount=-1):
                        nonlocal sent
                        if should_stop():
                            raise IOError("paused")
                        chunk = handle.read(amount if amount and amount > 0 else 65536)
                        if chunk:
                            sent += len(chunk)
                            on_progress(sent, size or None)
                        return chunk

                command = ("APPE " if offset else "STOR ") + remote
                try:
                    client.storbinary(command, Source())
                except IOError:
                    if should_stop():
                        return {"paused": True, "path": job.path, "done": sent}
                    raise
        finally:
            try:
                client.quit()
            except Exception:
                pass
        return {"path": job.path, "done": sent}

    def secure_state(self):
        """This machine's TLS identity: what the phone pins, and whether we can do TLS."""
        if secureinfo is None:
            return {"available": False, "error": "qareeb_secure.py is missing",
                    "fingerprint": None}
        if self._secure is None:
            self._secure = secureinfo.ensure_identity(self.name or "qareeb")
        state = dict(self._secure)
        state["available"] = bool(state.get("cert"))
        state["sign"] = self.client.sign_state()
        state["require_sig"] = bool(self.client.require_sig)
        return state

    def transfer_state(self):
        if self.queue is None:
            return {"available": False, "jobs": [], "counts": {}}
        return {"available": True, "jobs": self.queue.snapshot(),
                "counts": self.queue.counts()}

    def transfer_action(self, action, payload):
        """The queue's buttons, from the window."""
        if self.queue is None:
            return {"error": "no queue"}
        job_id = payload.get("id")
        if action == "pause":
            return {"job": self.queue.pause(job_id)}
        if action == "resume":
            return {"job": self.queue.resume(job_id)}
        if action == "retry":
            return {"job": self.queue.retry(job_id)}
        if action == "remove":
            return {"ok": self.queue.remove(job_id)}
        if action == "clear":
            self.queue.clear_finished()
            return {"ok": True}
        if action == "add":
            peer_id = payload.get("peer") or ""
            remote = str(payload.get("remote") or "")
            local = str(payload.get("local") or "")
            if local:
                # The laptop's own file, on its way to the phone.
                if not os.path.isfile(local):
                    return {"error": "no file"}
                name = os.path.basename(local)
                job = self.queue.add(name, local, size=os.path.getsize(local), direction="out",
                                     remote_path="/" + name, peer=peer_id)
                self.log_event("حطيت %s في طابور النقل" % name, "log.transfer.queued", name=name)
                return {"job": job}
            if not remote:
                return {"error": "no file"}
            name = os.path.basename(remote.rstrip("/")) or remote
            # The Files panel says where a file should land ("هينزل فين"). The queue
            # used to ignore it and drop everything in the receive folder, so a queued
            # pull landed somewhere other than the folder he chose.
            folder = str(payload.get("dest") or "").strip()
            if folder:
                folder = os.path.abspath(os.path.expanduser(folder))
                try:
                    os.makedirs(folder, exist_ok=True)
                except OSError as exc:
                    return {"error": "مش قادر أعمل المجلد: %s" % exc}
            else:
                folder = self.recv
            job = self.queue.add(name, os.path.join(folder, name),
                                 size=int(payload.get("size") or 0), direction="in",
                                 remote_path=remote, peer=peer_id)
            self.log_event("حطيت %s في طابور النقل" % name, "log.transfer.queued", name=name)
            return {"job": job}
        return {"error": "unknown action"}

    def _remember_from_peers(self, live):
        """Write down what the beacons say, so a phone that is only heard is described.

        A phone on the network that has never been connected still has a name, an
        address and, from 0.2.13 on, what it is. The registry gets that without
        the last-seen churn: a record is rewritten when something descriptive
        changed, or every half minute so 'last seen' stays honest.
        """
        if self.registry is None:
            return
        now = time.time()
        for peer in live.values():
            known = self.registry.get(peer["id"]) or {}
            descriptive = (peer.get("name"), peer.get("host"), peer.get("port"),
                           peer.get("app"), peer.get("kind"), tuple(peer.get("caps") or ()))
            stored = (known.get("name"), known.get("ip"), known.get("port"),
                      known.get("app"), known.get("kind"), tuple(known.get("caps") or ()))
            stale = (now - float(known.get("last_seen") or 0)) >= 30
            if descriptive == stored and not stale:
                continue
            self.remember_device(peer["id"], name=peer.get("name"), ip=peer.get("host"),
                                 port=peer.get("port") or None, app=peer.get("app"),
                                 kind=peer.get("kind"), caps=peer.get("caps"))

    def devices_snapshot(self):
        """Every known device, with the live ones marked by the discovery list."""
        if self.registry is None:
            return {"available": False, "devices": []}
        live = {}
        for peer in self.peers():
            live[peer["id"]] = peer
        self._remember_from_peers(live)
        rows = []
        for row in self.registry.snapshot():
            seen = live.get(row["id"])
            row = dict(row)
            row["online"] = bool((seen and (seen.get("online") or seen.get("connected")))
                                 or row.get("online"))
            row["name"] = row.get("name") or (seen or {}).get("name") or row["id"]
            if seen:
                row["rtt_ms"] = seen.get("rtt_ms") or row.get("rtt_ms")
                row["ip"] = seen.get("ip") or row.get("ip")
                row["connected"] = bool(seen.get("connected"))
            rows.append(row)
        rows.sort(key=lambda item: (not item["online"], item["name"]))
        return {"available": True, "devices": rows}

    # -- identity ----------------------------------------------------------

    def _identity(self, args, settings):
        cfg = core.load_config()
        changed = False
        if not cfg.get("id"):
            cfg["id"] = uuid.uuid4().hex
            changed = True
        name = (args.name or settings.get("name") or cfg.get("name") or core.default_name()).strip()
        if name != cfg.get("name"):
            cfg["name"] = name
            changed = True
        if changed:
            core.save_config(cfg)
        return cfg["id"], name

    # -- ftp ---------------------------------------------------------------

    def start_ftp(self):
        if self.ftp_server is not None:
            return self.ftp_port
        for attempt in range(4):
            server = core.FtpServer(self.recv, self.ftp_wanted_port, self.ftp_user or None,
                                    self.ftp_pin or None, quiet=True)
            try:
                self.ftp_port = server.start()
                self.ftp_server = server
                return self.ftp_port
            except OSError:
                # The previous listener can take a moment to let go of the port.
                time.sleep(0.25 * (attempt + 1))
        self.ftp_port = 0
        self.ftp_server = None
        return 0

    def stop_ftp(self):
        if self.ftp_server is not None:
            self.ftp_server.stop()
            self.ftp_server = None
            self.ftp_port = 0

    # -- events from the protocol ------------------------------------------

    def on_event(self, event):
        kind = event.get("kind")
        peer = event.get("peer")
        if kind in ("list-result", "trust-reply"):
            handler = getattr(self.files, "on_event", None)
            if handler is not None:
                handler(event)
            # A pairing reply may carry the key that signs every later
            # administrative command; it is kept beside the device, never shown.
            if kind == "trust-reply" and event.get("pair_key"):
                self.store_pair_key(peer, str(event.get("pair_key")))
            return
        if kind in ("admin-sign", "admin-refused"):
            name = event.get("name") or self.peer_names.get(peer) or self.tr("notify.device")
            if kind == "admin-refused":
                self.log_event("%s: أمر إداري %s اترفض (%s)"
                               % (name, event.get("frame") or "", event.get("why") or ""),
                               "log.admin.refused", name=name, frame=event.get("frame") or "",
                               why=event.get("why") or "")
            elif event.get("signed"):
                self.log_event("%s: أمر إداري %s موقّع وصحيح"
                               % (name, event.get("frame") or ""),
                               "log.admin.signed", name=name, frame=event.get("frame") or "")
            else:
                self.log_event("%s: أمر إداري %s غير موقّع (%s)"
                               % (name, event.get("frame") or "", event.get("why") or ""),
                               "log.admin.unsigned", name=name, frame=event.get("frame") or "",
                               why=event.get("why") or "")
            return
        # A call or a file that lands while he is in another window is worth a
        # notification; when the window is in front it would only be noise.
        if kind == "call-invite":
            self.notify_desktop(self.tr("notify.call.video" if event.get("video")
                                         else "notify.call.voice"),
                                self.tr("notify.call.from",
                                        name=event.get("name") or self.tr("notify.device")))
        elif kind == "file":
            self.notify_desktop(self.tr("notify.file.in"),
                                str(event.get("name") or self.tr("notify.file")))
        if kind == "file-start" and self.pull_queue:
            self._pull_started(event.get("name", ""), event.get("size"))
        elif kind == "file" and self.pull_queue:
            self._pull_finished(event.get("name", ""), event.get("path", ""), event.get("size"))
        elif kind == "file-reject" and self.pull_queue:
            self._pull_rejected(event.get("path"), event.get("error"))
        elif kind == "file-incomplete" and self.pull_queue:
            self._pull_interrupted(event.get("name", ""), event.get("have"), event.get("size"))
        with self.lock:
            if event.get("name"):
                self.peer_names[peer] = event["name"]
            if kind == "text":
                msg_id = str(event.get("id") or "")
                text = event.get("text", "")
                # The same id twice is one message: the phone resends what it was not
                # sure about, and a second bubble for it would be a lie about the chat.
                duplicate = bool(msg_id) and (peer, msg_id) in self.seen_texts
                if msg_id:
                    self.seen_texts.add((peer, msg_id))
                    if len(self.seen_texts) > 400:
                        self.seen_texts.clear()
                        self.seen_texts.add((peer, msg_id))
                if not duplicate:
                    self.add(peer, {"mine": False, "kind": "text", "text": text, "id": msg_id,
                                    "ts": event.get("ts") or int(time.time() * 1000)})
                self.text_log.append({"id": msg_id, "peer": peer,
                                      "name": event.get("name", peer),
                                      "ts": int(time.time() * 1000),
                                      "chars": len(text), "stored": not duplicate})
                del self.text_log[:-40]
                if duplicate:
                    self.log_event("رسالة مكررة من %s (%s)" % (event.get("name", peer), msg_id),
                                   "log.msg.dup", name=event.get("name", peer), id=msg_id)
                else:
                    self.log_event("رسالة من %s%s" % (event.get("name", peer),
                                                      (" (%s)" % msg_id) if msg_id else ""),
                                   "log.msg.in", name=event.get("name", peer), id=msg_id)
            elif kind == "file-progress":
                # The bytes that have arrived so far, while the file is still coming.
                record = self._pull_record(event.get("name") or "")
                if record is not None:
                    record["received"] = int(event.get("received") or 0)
                    if event.get("size"):
                        record["size"] = int(event["size"])
            elif kind == "file-start":
                self.add(peer, {"mine": False, "kind": "file", "pending": True,
                                "name": event.get("name", "file"), "size": event.get("size", 0),
                                "ts": int(time.time() * 1000)})
            elif kind == "file":
                self.log_event("وصل ملف: %s" % event.get("name", ""),
                              "log.file.in", name=event.get("name", ""))
                for item in reversed(self.chats.get(peer, [])):
                    if item.get("kind") == "file" and item.get("pending"):
                        item.update({"pending": False, "name": event.get("name", item.get("name")),
                                     "size": event.get("size", item.get("size")),
                                     "path": event.get("path", "")})
                        break
                else:
                    self.add(peer, {"mine": False, "kind": "file", "name": event.get("name", "file"),
                                    "size": event.get("size", 0), "path": event.get("path", ""),
                                    "ts": int(time.time() * 1000)})
            elif kind == "file-incomplete":
                for item in reversed(self.chats.get(peer, [])):
                    if item.get("kind") == "file" and item.get("pending"):
                        item.update({"pending": False, "paused": True,
                                     "received": int(event.get("have") or 0),
                                     "size": int(event.get("size") or item.get("size") or 0)})
                        break
                self.log_event("انقطع نقل %s عند %s" % (
                    event.get("name", ""), core.human(int(event.get("have") or 0))),
                    "log.transfer.broken", name=event.get("name", ""),
                    size=core.human(int(event.get("have") or 0)))
            elif kind == "connected":
                self.add(peer, {"mine": False, "kind": "system", "text": "اتصل",
                                "key": "chat.sys.connected",
                                "ts": int(time.time() * 1000)})
                self.log_event("اتصال بـ %s" % event.get("name", peer),
                              "log.connect", name=event.get("name", peer))
                conn_here = self.client.conns.get(peer)
                self.remember_device(peer, name=event.get("name"),
                                     ip=event.get("host") or event.get("ip")
                                     or getattr(conn_here, "host", ""),
                                     port=event.get("port")
                                     or getattr(conn_here, "peer_port", 0) or None,
                                     app=getattr(conn_here, "peer_app", ""),
                                     kind=getattr(conn_here, "peer_type", ""),
                                     caps=getattr(conn_here, "peer_caps", None))
            elif kind == "disconnected":
                self.add(peer, {"mine": False, "kind": "system", "text": "انقطع الاتصال",
                                "key": "chat.sys.disconnected",
                                "ts": int(time.time() * 1000)})
                self.log_event("انقطع الاتصال بـ %s" % event.get("name", peer),
                              "log.disconnect", name=event.get("name", peer))
                with self.call_cond:
                    in_call = self.call["state"] != "idle" and self.call["peer"] == peer
                if in_call:
                    self.push_signal("ended", reason="انقطع الاتصال")
                    self._call_reset("انقطع الاتصال بالجهاز")
                    self.add(peer, {"mine": False, "kind": "system", "text": "المكالمة اتقطعت",
                                    "key": "chat.sys.call.dropped",
                                    "ts": int(time.time() * 1000)})
            elif kind == "call-invite":
                name = event.get("name") or self.peer_names.get(peer, "")
                with self.call_cond:
                    busy = self.call["state"] != "idle"
                    if not busy:
                        now = int(time.time() * 1000)
                        self.call.update({"state": "incoming", "peer": peer, "name": name,
                                          "video": bool(event.get("video")), "muted": False,
                                          "camera": bool(event.get("video")), "error": "",
                                          "since": now, "started": now})
                        self.call_cond.notify_all()
                if busy:
                    conn = self.client.conns.get(peer)
                    if conn is not None:
                        self.client.send_control(conn, core.CALL_DECLINE, {})
                    self.log_event("مكالمة من %s اترفضت: في مكالمة شغالة" % name,
                                   "log.call.busy", name=name)
                else:
                    self.push_signal("invite", peer=peer, name=name, video=bool(event.get("video")))
                    self.log_event("مكالمة %s جاية من %s" % (
                        "فيديو" if event.get("video") else "صوت", name),
                        "log.call.in.video" if event.get("video") else "log.call.in.voice",
                        name=name)
            elif kind == "call-accepted":
                with self.call_cond:
                    live = self.call["state"] == "outgoing" and self.call["peer"] == peer
                    if live:
                        self.call["state"] = "connecting"
                        self.call_cond.notify_all()
                if live:
                    self.push_signal("accepted", peer=peer)
                    self.log_event("%s رد على المكالمة" % event.get("name", peer),
                                  "log.call.accepted", name=event.get("name", peer))
            elif kind == "call-sdp":
                with self.call_cond:
                    live = self.call["state"] != "idle" and self.call["peer"] == peer
                    if live and str(event.get("type") or "") == "answer":
                        self.call["answered_at"] = time.time()
                        self.call_cond.notify_all()
                if live:
                    self.push_signal("sdp", peer=peer, kind=event.get("type", "offer"),
                                     sdp=event.get("sdp", ""))
            elif kind == "call-ice":
                with self.call_cond:
                    live = self.call["state"] != "idle" and self.call["peer"] == peer
                if live:
                    self.push_signal("ice", peer=peer, mid=event.get("mid", ""),
                                     index=event.get("index", 0),
                                     candidate=event.get("candidate", ""))
            elif kind == "call-declined":
                with self.call_cond:
                    live = self.call["state"] != "idle" and self.call["peer"] == peer
                if live:
                    self.push_signal("declined", peer=peer)
                    self._call_reset("الجهاز رفض المكالمة")
                    self.log_event("%s رفض المكالمة" % event.get("name", peer),
                                  "log.call.declined", name=event.get("name", peer))
            elif kind == "call-ended":
                with self.call_cond:
                    live = self.call["state"] != "idle" and self.call["peer"] == peer
                if live:
                    self.push_signal("ended", reason="الطرف التاني قفل")
                    self._call_reset("المكالمة خلصت")
                    self.log_event("%s قفل المكالمة" % event.get("name", peer),
                                  "log.call.ended", name=event.get("name", peer))

    def add(self, peer, item):
        self.chats.setdefault(peer, []).append(item)
        if len(self.chats[peer]) > 500:
            del self.chats[peer][:100]

    # -- peers -------------------------------------------------------------

    def peers(self):
        found = {}
        now = time.time()
        for peer in self.discovery.snapshot():
            seen_at = peer.get("last_seen") or now
            found[peer["id"]] = {
                "id": peer["id"], "name": peer["name"], "host": peer["host"], "ip": peer["host"],
                "port": peer["port"], "ftp": peer.get("ftp", 0),
                "source": peer.get("source", ""),
                "online": True, "connected": False,
                "seen": max(0, int(now - seen_at)), "seen_at": int(seen_at * 1000),
                "connected_at": 0, "rtt_ms": 0, "last_activity": None,
                "protocol": "QRB1 v1", "state": "على الشبكة",
                "beacons": peer.get("beacons", 0), "loss_pct": peer.get("loss_pct"),
                "loss_exact": peer.get("loss_exact", False),
                "app": peer.get("app", ""), "kind": peer.get("type", ""),
                "caps": peer.get("caps") or [],
            }
        for peer_id, conn in list(self.client.conns.items()):
            if conn.closed:
                continue
            entry = found.setdefault(peer_id, {
                "id": peer_id, "name": conn.peer_name or self.peer_names.get(peer_id, peer_id),
                "host": conn.host, "ip": conn.host, "port": conn.port, "ftp": 0,
                "source": "connection", "online": True, "seen": 0,
                "seen_at": int(time.time() * 1000),
            })
            last = conn.last_rx or conn.connected_at
            entry.update({
                # conn.port is the port the other side happened to send from, which
                # nothing can dial. The port it listens on came in its HELLO; keep the
                # one already known when the HELLO did not say.
                "host": conn.host, "ip": conn.host,
                "port": conn.peer_port or entry.get("port") or 0,
                "remote_port": conn.port,
                "ftp": entry.get("ftp", 0), "connected": True, "online": True,
                "seen": max(0, int(now - last)), "seen_at": int(last * 1000),
                "connected_at": int(conn.connected_at * 1000),
                "rtt_ms": conn.rtt_ms,
                "last_activity": max(0, int(now - last)),
                "protocol": "QRB1 v1", "state": "متصل",
                "name": conn.peer_name or entry.get("name") or peer_id,
                "app": conn.peer_app or entry.get("app", ""),
                "kind": conn.peer_type or entry.get("kind", ""),
                "caps": conn.peer_caps or entry.get("caps") or [],
                "tls": bool(getattr(conn, "tls", False)),
            })
        for peer_id, name in self.peer_names.items():
            found.setdefault(peer_id, {"id": peer_id, "name": name, "host": "", "ip": "", "port": 0,
                                       "ftp": 0, "source": "", "online": False, "connected": False,
                                       "seen": None, "seen_at": 0, "connected_at": 0, "rtt_ms": 0,
                                       "last_activity": None, "protocol": "QRB1 v1",
                                       "state": "غير متصل"})
        for peer_id, entry in found.items():
            entry["first_seen"] = self.first_seen.setdefault(peer_id, int(now * 1000))
            entry["ftp_port"] = entry.get("ftp") or core.FTP_PORT
            entry["ftp_known"] = bool(entry.get("ftp"))
            entry["state"] = ("متصل" if entry.get("connected")
                              else ("على الشبكة" if entry.get("online") else "غير متصل"))
            entry.setdefault("source", "")
        return sorted(found.values(), key=lambda p: (not p["connected"], not p["online"], p["name"]))

    def find_peer(self, peer_id):
        for peer in self.peers():
            if peer["id"] == peer_id:
                return peer
        raise LookupError("الجهاز مش موجود على الشبكة دلوقتي")

    def ensure_conn(self, peer_id):
        conn = self.client.conns.get(peer_id)
        if conn is not None and not conn.closed:
            return conn
        peer = self.find_peer(peer_id)
        if not peer.get("host"):
            raise LookupError("الجهاز مش موجود على الشبكة دلوقتي")
        return self.client.connect(peer)

    # -- actions -----------------------------------------------------------

    def _renew_link(self, peer_id, conn):
        """Throw away a link that went quiet, so the next send opens a fresh one."""
        try:
            conn.close()
        except OSError:
            pass
        with self.client.lock:
            if self.client.conns.get(peer_id) is conn:
                del self.client.conns[peer_id]
        self.log_event("الرابط كان واقع، قفلته وفتحت واحد جديد", "log.link.renewed",
                       name=getattr(conn, "peer_name", "") or peer_id)

    def send_text(self, peer_id, text):
        conn = self.ensure_conn(peer_id)
        try:
            self.client.send_text(conn, text)
        except (OSError, core.ProtocolError):
            # A phone that went to sleep or moved to another Wi-Fi leaves a socket
            # that still looks open: nothing tells until something is written to it.
            # One fresh link, one retry, instead of handing him a failed message.
            self._renew_link(peer_id, conn)
            conn = self.ensure_conn(peer_id)
            self.client.send_text(conn, text)
        self.log_event("رسالة لـ %s" % conn.peer_name, "log.msg.out", name=conn.peer_name)
        with self.lock:
            self.add(peer_id, {"mine": True, "kind": "text", "text": text,
                               "ts": int(time.time() * 1000)})
        return {"ok": True}

    def send_file(self, peer_id, path, name=None):
        peer = self.find_peer(peer_id)
        route = "الرابط"
        user, pin = self.settings_login()
        ftp_port = self.phone_ftp_port(peer)
        if peer.get("host") and core.ftp_open(peer["host"], ftp_port):
            try:
                core.ftp_upload(peer["host"], path, name, port=ftp_port,
                                user=user, password=pin)
                route = "FTP"
            except core.ftplib.all_errors:
                route = "الرابط"
        if route != "FTP":
            conn = self.ensure_conn(peer_id)
            self.client.send_file(conn, path, name)
        self.log_event("ملف لـ %s: %s (%s)" % (peer["name"], name or os.path.basename(path), route),
                       "log.file.out", name=peer["name"],
                       file=name or os.path.basename(path), route=route)
        with self.lock:
            self.add(peer_id, {"mine": True, "kind": "file", "name": name or os.path.basename(path),
                               "size": os.path.getsize(path), "route": route,
                               "ts": int(time.time() * 1000)})
        return {"ok": True, "route": route}

    def settings_login(self):
        settings = load_settings()
        user = settings.get("phone_user") or "qareeb"
        pin = settings.get("phone_pin") or ""
        return (user, pin) if pin else (None, None)

    def phone_ftp_port(self, peer):
        """The port the phone says its FTP is on, or the one this app has always used.

        The phone advertises its FTP port in HELLO and in its beacon. Using the
        fixed default while the phone says something else is a silent failure:
        the list comes back empty and the app looks broken.
        """
        try:
            port = int(peer.get("ftp_port") or 0)
        except (TypeError, ValueError):
            port = 0
        return port or core.FTP_PORT

    def ftp_list(self, peer_id, path=""):
        """What is in one folder on the phone, folders included.

        The phone's FTP now serves the folders its owner shared, so the top level
        is folders. A listing that cannot say which entry is a folder leaves
        everything inside them out of reach.
        """
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        entries = core.ftp_entries(peer["host"], path or "", port=self.phone_ftp_port(peer),
                                   user=user, password=pin)
        for entry in entries:
            entry["path"] = core.ftp_join(path or "", entry["name"])
        return entries

    def ftp_get(self, peer_id, remote):
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        return core.ftp_download(peer["host"], remote, self.recv, port=self.phone_ftp_port(peer),
                                 user=user, password=pin)

    def ftp_put(self, peer_id, path, name=None):
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        return core.ftp_upload(peer["host"], path, name, port=self.phone_ftp_port(peer),
                               user=user, password=pin)

    def disconnect(self, peer_id):
        conn = self.client.conns.get(peer_id)
        if conn is None:
            raise LookupError("مفيش اتصال بالجهاز ده دلوقتي")
        conn.close()
        self.log_event("فصلت الاتصال بـ %s" % (conn.peer_name or peer_id),
                       "log.disconnected", name=conn.peer_name or peer_id)
        return {"ok": True}

    def reconnect(self, peer_id):
        """Drop the link and build a fresh one, the button beside disconnect.

        A device that is not broadcasting right now can still be dialled on the
        address the registry last saw it at: that is the difference between a
        device that is merely quiet and one that is gone.
        """
        peer = None
        try:
            peer = self.find_peer(peer_id)
        except LookupError:
            peer = {"id": peer_id, "name": self.peer_names.get(peer_id, peer_id),
                    "host": "", "port": 0}
        if not peer.get("host"):
            known = (self.registry.get(peer_id) if self.registry else None) or {}
            if known.get("ip") and known.get("port"):
                peer = dict(peer, host=known["ip"], port=int(known["port"]),
                            name=peer.get("name") or known.get("name") or peer_id)
                self.log_event("هجرب أوصل %s على آخر عنوان في السجل (%s:%d)"
                               % (peer["name"], peer["host"], peer["port"]),
                               "log.reconnect.registry", name=peer["name"],
                               addr="%s:%d" % (peer["host"], peer["port"]))
        if not peer.get("host"):
            raise LookupError("الجهاز مش موجود على الشبكة دلوقتي")
        old = self.client.conns.get(peer_id)
        if old is not None:
            old.close()
            deadline = time.time() + 2.0
            while time.time() < deadline and not old.closed:
                time.sleep(0.05)
        conn = self.client.connect(peer)
        self.log_event("عاودت الاتصال بـ %s (%s:%d)" % (conn.peer_name or peer["name"],
                                                       conn.host, conn.port),
                       "log.reconnected", name=conn.peer_name or peer["name"],
                       addr="%s:%d" % (conn.host, conn.port))
        return {"ok": True, "peer": conn.peer_id, "name": conn.peer_name,
                "host": conn.host, "port": conn.port, "rtt_ms": conn.rtt_ms}

    # -- calls -------------------------------------------------------------

    def _call_watchdog(self):
        """Check the call deadlines a few times a second."""
        while True:
            time.sleep(0.25)
            try:
                self._call_deadlines()
            except Exception:
                pass

    def _call_deadlines(self):
        """Has any wait in the running call run out?

        Three waits matter: the phone never accepts our invite, it accepts and
        then never answers the offer, or our window rings with nobody picking up.
        Each one ends the call here and tells the phone, so neither side is left
        holding a call the other side has already forgotten.
        """
        now = time.time()
        limits = self.call_limits
        give_up = None
        resend = False
        with self.call_cond:
            state = self.call["state"]
            if state == "idle":
                return
            since = (self.call.get("since") or 0) / 1000.0
            offer_at = self.call.get("offer_sent") or 0
            answer_at = self.call.get("answered_at") or 0
            waited = now - since if since else 0.0
            if state == "outgoing" and waited >= limits["ring"]:
                give_up = (core.CALL_END, "الموبايل مردّش على المكالمة",
                           "المكالمة اتقفلت: الموبايل مردّش")
            elif state == "incoming" and waited >= limits["incoming"]:
                give_up = (core.CALL_DECLINE, "محدش رد على المكالمة",
                           "المكالمة اتقفلت: محدش رد")
            elif state == "connecting":
                if offer_at and not answer_at:
                    if now - offer_at >= limits["answer"]:
                        give_up = (core.CALL_END, "الموبايل مابعتش رد الوسائط، جرّب تاني",
                                   "المكالمة اتقفلت: مفيش رد وسائط من الموبايل")
                    elif now - offer_at >= limits["retry"] and not self.call.get("retried"):
                        self.call["retried"] = True
                        resend = True
                else:
                    started = answer_at or since
                    if started and now - started >= limits["connect"]:
                        give_up = (core.CALL_END, "الصوت مابوصلش، جرّب تاني",
                                   "المكالمة اتقفلت: الوسائط مابوصلتش")
        if give_up:
            self._call_give_up(*give_up)
        elif resend:
            self.push_signal("retry-offer")
            self.log_event("عدت إرسال العرض للموبايل", "log.offer.resent")

    def _call_give_up(self, frame, message, log_text):
        """End a call that ran out of time: tell the phone, then the window."""
        with self.call_cond:
            peer_id = self.call["peer"]
        conn = self.client.conns.get(peer_id) if peer_id else None
        alive = conn is not None and not conn.closed
        quiet = int(time.time() - conn.last_rx) if alive and conn.last_rx else None
        if alive:
            self.client.send_control(conn, frame, {})
        self._call_reset(message)
        self.push_signal("failed", reason=message)
        # Whether the phone's link was still up when we gave up is the one fact
        # that separates "it never rang" from "it rang and nobody answered".
        self.log_event(log_text, "log.call.giveup.link",
                       link="واصل" if alive else "واقع", quiet=quiet or 0)

    def call_snapshot(self):
        with self.call_cond:
            snap = dict(self.call)
            snap["seq"] = self.sig_seq
        if not snap.get("name") and snap.get("peer"):
            snap["name"] = self.peer_names.get(snap["peer"], "")
        return snap

    def push_signal(self, signal_type, **fields):
        with self.call_cond:
            self.sig_seq += 1
            item = {"seq": self.sig_seq, "type": signal_type}
            item.update(fields)
            self.signals.append(item)
            if len(self.signals) > 400:
                del self.signals[:200]
            self.call_cond.notify_all()
            return item

    def wait_signals(self, since=0, timeout=12.0):
        """Long poll: hand the window the call frames that arrived since `since`."""
        deadline = time.time() + max(0.0, min(float(timeout or 0), 25.0))
        with self.call_cond:
            while True:
                fresh = [item for item in self.signals if item["seq"] > int(since or 0)]
                if fresh or time.time() >= deadline:
                    return {"seq": self.sig_seq, "signals": fresh, "call": self.call_snapshot()}
                self.call_cond.wait(max(0.05, deadline - time.time()))

    def _call_reset(self, error=""):
        with self.call_cond:
            self.call.update({"state": "idle", "peer": "", "name": "", "video": False,
                              "muted": False, "camera": False, "error": error,
                              "since": 0, "started": 0,
                              "offer_sent": 0, "answered_at": 0, "retried": False})
            self.call_cond.notify_all()

    def _call_peer_conn(self):
        with self.call_cond:
            peer_id = self.call["peer"]
            state = self.call["state"]
        if state == "idle" or not peer_id:
            raise LookupError("مفيش مكالمة شغالة")
        conn = self.client.conns.get(peer_id)
        if conn is None or conn.closed:
            raise LookupError("الاتصال بالجهاز انقطع، جرّب تاني")
        return peer_id, conn

    def start_call(self, peer_id, video=False):
        if not peer_id:
            raise LookupError("اختار جهاز الأول")
        with self.call_cond:
            if self.call["state"] != "idle":
                raise ValueError("في مكالمة شغالة بالفعل")
        conn = self.ensure_conn(peer_id)
        peer = self.find_peer(peer_id)
        name = peer.get("name") or conn.peer_name
        quiet = int(time.time() - conn.last_rx) if conn.last_rx else None
        self.log_event("الرابط بالموبايل", "log.call.link",
                       host=conn.host, port=conn.port, quiet=quiet or 0)
        with self.call_cond:
            now = int(time.time() * 1000)
            self.call.update({"state": "outgoing", "peer": peer_id, "name": name,
                              "video": bool(video), "muted": False, "camera": bool(video),
                              "error": "", "since": now, "started": now})
            self.call_cond.notify_all()
        if not self.client.send_control(conn, core.CALL_INVITE, {"video": bool(video)}):
            self._call_reset("مش قادر أبعت طلب المكالمة")
            raise ValueError("مش قادر أبعت طلب المكالمة")
        self.log_event("مكالمة %s لـ %s" % ("فيديو" if video else "صوت", name),
                       "log.call.out.video" if video else "log.call.out.voice", name=name)
        return self.call_snapshot()

    def accept_call(self):
        peer_id, conn = self._call_peer_conn()
        with self.call_cond:
            if self.call["state"] != "incoming":
                raise ValueError("مفيش مكالمة جاية أرد عليها")
            self.call["state"] = "connecting"
            self.call_cond.notify_all()
        if not self.client.send_control(conn, core.CALL_ACCEPT, {}):
            self._call_reset("مش قادر أرد على المكالمة")
            raise ValueError("مش قادر أرد على المكالمة")
        self.log_event("رديت على مكالمة %s" % self.peer_names.get(peer_id, peer_id),
                       "log.call.i.accepted", name=self.peer_names.get(peer_id, peer_id))
        return self.call_snapshot()

    def decline_call(self):
        peer_id, conn = self._call_peer_conn()
        self.client.send_control(conn, core.CALL_DECLINE, {})
        self.log_event("رفضت مكالمة %s" % self.peer_names.get(peer_id, peer_id),
                       "log.call.i.declined", name=self.peer_names.get(peer_id, peer_id))
        self._call_reset("رفضت المكالمة")
        return self.call_snapshot()

    def end_call(self):
        with self.call_cond:
            peer_id = self.call["peer"]
            active = self.call["state"] != "idle"
        if active and peer_id:
            conn = self.client.conns.get(peer_id)
            if conn is not None and not conn.closed:
                self.client.send_control(conn, core.CALL_END, {})
            self.log_event("قفلت مكالمة %s" % self.peer_names.get(peer_id, peer_id),
                           "log.call.i.ended", name=self.peer_names.get(peer_id, peer_id))
        self._call_reset()
        return self.call_snapshot()

    def send_sdp(self, kind, sdp):
        peer_id, conn = self._call_peer_conn()
        kind = "answer" if str(kind) == "answer" else "offer"
        if not sdp:
            raise ValueError("SDP فاضي")
        # A description that never left the laptop used to be reported as sent, so
        # the call sat in "connecting" with nothing to show for it.
        if not self.client.send_control(conn, core.CALL_SDP, {"type": kind, "sdp": str(sdp)}):
            self.log_event("وصف الوسائط ما اتبعتش للموبايل: الرابط واقع", "log.call.sdp.failed")
            raise ValueError("مش قادر أبعت وصف الوسائط، الرابط بالجهاز وقع")
        with self.call_cond:
            if kind == "offer":
                self.call["offer_sent"] = time.time()
                self.call["answered_at"] = 0
                self.call["retried"] = False
            else:
                self.call["answered_at"] = time.time()
            self.call_cond.notify_all()
        return {"ok": True}

    def send_ice(self, mid, index, candidate):
        peer_id, conn = self._call_peer_conn()
        if not candidate:
            return {"ok": True}
        sent = self.client.send_control(conn, core.CALL_ICE, {
            "mid": str(mid or ""), "index": int(index or 0), "candidate": str(candidate)})
        if not sent and not self.call.get("ice_failed"):
            # One line for the whole call: forty candidates failing is one fact.
            with self.call_cond:
                self.call["ice_failed"] = True
            self.log_event("المرشحات ما اتبعتش للموبايل: الرابط واقع", "log.call.ice.failed")
        return {"ok": bool(sent)}

    def call_media_state(self, state, error=""):
        """The window reports what the media side is doing: connected, failed, muted, camera."""
        with self.call_cond:
            live = self.call["state"] != "idle"
            if live:
                if state == "active":
                    if self.call["state"] != "active":
                        self.call["since"] = int(time.time() * 1000)
                    self.call["state"] = "active"
                elif state == "failed":
                    self.call["error"] = error or "المكالمة فشلت"
                self.call_cond.notify_all()
        if state == "failed" and live:
            self.log_event("المكالمة فشلت: %s" % (error or ""), "log.call.failed", error=error or "")
            self._call_reset(error or "المكالمة فشلت")
        return self.call_snapshot()

    def call_flags(self, muted=None, camera=None):
        with self.call_cond:
            if muted is not None:
                self.call["muted"] = bool(muted)
            if camera is not None:
                self.call["camera"] = bool(camera)
            self.call_cond.notify_all()
        return self.call_snapshot()

    def ftp_pullall(self, peer_id, path="", depth=3):
        """Every file under this folder on the phone, under the same names here.

        The phone's root holds the folders its owner shared, so pulling the root
        has to walk into them: taking only the root's own files would report zero
        and look broken while the files sit one level down. The walk stops at
        `depth` so a deep tree cannot turn one click into an hour of copying, and
        every folder it could not read is reported instead of being swallowed.
        """
        user, pin = self.settings_login()
        peer = self.find_peer(peer_id)
        pulled, failed = [], []

        def walk(folder, left):
            try:
                entries = core.ftp_entries(peer["host"], folder, port=self.phone_ftp_port(peer),
                                           user=user, password=pin)
            except core.ftplib.all_errors as exc:
                failed.append("%s: %s" % (folder or "/", exc))
                return
            for entry in entries:
                remote = core.ftp_join(folder, entry["name"])
                if entry["dir"]:
                    if left > 0:
                        walk(remote, left - 1)
                    continue
                parts = [core.local_name(part) for part in remote.split("/")[:-1]]
                target = os.path.join(self.recv, *parts) if parts else self.recv
                try:
                    os.makedirs(target, exist_ok=True)
                    local = core.ftp_download(peer["host"], remote, target,
                                              port=self.phone_ftp_port(peer), user=user, password=pin)
                    pulled.append(os.path.relpath(local, self.recv))
                except core.ftplib.all_errors as exc:
                    failed.append("%s: %s" % (remote, exc))

        walk(path or "", max(0, int(depth)))
        self.log_event("سحبت %d ملف من %s" % (len(pulled), peer["name"]),
                       "log.pulled", count=len(pulled), name=peer["name"])
        return {"ok": True, "count": len(pulled), "files": pulled, "failed": failed[:5]}

    def open_file(self, path):
        import shutil
        real = os.path.realpath(path or "")
        root = os.path.realpath(self.recv) + os.sep
        if not real.startswith(root) or not os.path.isfile(real):
            raise LookupError("الملف مش موجود في مجلد الاستقبال")
        opener = None
        for name in ("xdg-open", "gio", "open"):
            opener = shutil.which(name)
            if opener:
                break
        if not opener:
            raise LookupError("مفيش برنامج لفتح الملفات على النظام ده")
        if opener.endswith("gio"):
            args = [opener, "open", real]
        else:
            args = [opener, real]
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.log_event("فتحت %s" % os.path.basename(real), "log.opened",
                       file=os.path.basename(real))
        return {"ok": True}

    # -- files off the phone ----------------------------------------------

    def start_transfer(self, name, size, dest, reader):
        """One file off the phone, written in the background.

        The reader is anything that yields byte chunks: today the demo folder, later
        the socket frames the phone sends. The writing, the .part rename and the
        never-overwrite naming are the same either way.
        """
        with self.lock:
            self.transfer_seq += 1
            transfer_id = "f%d" % self.transfer_seq
        transfer = None
        try:
            transfer = Transfer(transfer_id, name, size, dest, self._transfer_changed)
        except OSError as exc:
            raise LookupError("مش قادر أكتب في المجلد: %s" % exc)
        with self.lock:
            self.downloads[transfer_id] = transfer

        def run():
            try:
                for chunk in reader():
                    transfer.write(chunk)
                transfer.finish()
                self.log_event("نزلت %s (%s)" % (transfer.name, core.human(transfer.size)),
                               "log.downloaded", file=transfer.name,
                               size=core.human(transfer.size))
            except Exception as exc:
                transfer.fail(exc)
                self.log_event("فشل سحب %s: %s" % (transfer.name, exc),
                               "log.download.failed", file=transfer.name, error=str(exc))

        threading.Thread(target=run, daemon=True).start()
        return transfer

    def _transfer_changed(self, transfer):
        with self.lock:
            self.downloads[transfer.id] = transfer

    def files_state(self):
        with self.lock:
            transfers = [t.snapshot() for t in self.downloads.values()][-40:]
            transfers += [dict(record) for record in self.pull_records.values()][-40:]
        return {
            "wired": bool(getattr(self.files, "wired", False)),
            "trust": self.files.trust(),
            "dest": self.files_dest,
            "home": os.path.expanduser("~"),
            "transfers": transfers,
            "asked": list(self.pull_sent),
            "demo": bool(getattr(self.files, "demo", False)),
        }

    def files_list(self, path=""):
        return self.files.list(path)

    def files_trust(self, action):
        action = str(action or "status")
        if action == "request":
            result = self.files.request_trust()
            self.log_event("طلبت توثيق اللابتوب على الموبايل", "log.trust.asked")
            return {"trust": result}
        if action == "revoke":
            self.log_event("شلت توثيق اللابتوب من الموبايل", "log.trust.removed")
            return {"trust": self.files.revoke_trust()}
        return {"trust": self.files.trust()}

    def files_pull(self, paths, dest=""):
        chosen = os.path.abspath(os.path.expanduser(str(dest or self.files_dest)))
        try:
            os.makedirs(chosen, exist_ok=True)
        except OSError as exc:
            raise LookupError("مش قادر أعمل المجلد: %s" % exc)
        self.files_dest = chosen
        settings = load_settings()
        settings["files_dest"] = chosen
        save_settings(settings)
        result = self.files.pull([str(p) for p in (paths or [])], chosen)
        result["dest"] = chosen
        return result

    def files_open(self, path=""):
        target = os.path.abspath(os.path.expanduser(str(path or self.files_dest)))
        if not os.path.isdir(target):
            raise LookupError("المجلد مش موجود")
        opener = None
        for name in ("xdg-open", "gio", "open"):
            opener = shutil.which(name)
            if opener:
                break
        if not opener:
            raise LookupError("مفيش برنامج لفتح المجلدات على النظام ده")
        args = [opener, "open", target] if opener.endswith("gio") else [opener, target]
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "path": target}

    def local_list(self, path=""):
        """One folder on this laptop, files and folders, for the local pane."""
        target = os.path.abspath(os.path.expanduser(str(path or self.files_dest)))
        if not os.path.isdir(target):
            raise LookupError("المجلد مش موجود")
        entries = []
        try:
            for name in sorted(os.listdir(target), key=str.lower):
                if name.startswith("."):
                    continue
                full = os.path.join(target, name)
                try:
                    is_dir = os.path.isdir(full)
                    size = 0 if is_dir else os.path.getsize(full)
                except OSError:
                    continue
                entries.append({"name": name, "path": full, "dir": is_dir, "size": size})
        except OSError as exc:
            raise LookupError("مش قادر أقرا المجلد: %s" % exc)
        parent = os.path.dirname(target)
        return {"path": target, "parent": parent if parent != target else "",
                "entries": entries}

    def local_dirs(self, path=""):
        """The laptop's own folders, for picking where pulled files land."""
        target = os.path.abspath(os.path.expanduser(str(path or os.path.expanduser("~"))))
        if not os.path.isdir(target):
            raise LookupError("المجلد مش موجود")
        dirs = []
        try:
            for name in sorted(os.listdir(target), key=str.lower):
                if name.startswith("."):
                    continue
                full = os.path.join(target, name)
                if os.path.isdir(full):
                    dirs.append({"name": name, "path": full})
        except OSError as exc:
            raise LookupError("مش قادر أقرا المجلد: %s" % exc)
        parent = os.path.dirname(target)
        return {"path": target, "parent": parent if parent != target else "",
                "dirs": dirs, "writable": os.access(target, os.W_OK)}

    # -- the phone side of the files panel --------------------------------

    def files_peer(self):
        with self.lock:
            live = [(pid, conn) for pid, conn in self.client.conns.items() if not conn.closed]
        if not live:
            raise LookupError("وصّل الموبايل الأول من قايمة الأجهزة")
        return live[0]

    def remember_token(self, peer_id, token):
        """The phone approved this laptop: keep the token, and pin the phone's key.

        The approval is the one moment the user sees the fingerprint, so it is
        also the moment the certificate is written down: from now on this device
        may present that certificate and nothing else.
        """
        self.tokens[peer_id] = token
        self.client.tokens[peer_id] = token
        settings = load_settings()
        settings["tokens"] = self.tokens
        save_settings(settings)
        self.pin_device(peer_id)

    def store_pair_key(self, peer_id, key):
        """Keep the key the phone handed over at pairing, beside its device id."""
        if not peer_id or not key:
            return ""
        self.pair_keys[peer_id] = key
        # From now on this device's administrative frames are signed with it, and
        # the ones it sends us are checked against it.
        self.client.set_pair_key(peer_id, key)
        settings = load_settings()
        settings["pair_keys"] = self.pair_keys
        save_settings(settings)
        self.log_event("خزّنت مفتاح اقتران لـ %s" % self.peer_names.get(peer_id, peer_id),
                       "log.pair.key", name=self.peer_names.get(peer_id, peer_id))
        return key

    def signed_command(self, peer_id, action, payload):
        """One administrative command, signed with the key that device gave us."""
        key = self.pair_keys.get(peer_id)
        if not key or secureinfo is None:
            return dict(payload or {})
        body = dict(payload or {})
        body.update(secureinfo.sign(key, action, payload))
        return body

    def pin_device(self, peer_id):
        """Remember the certificate this device presented, and refuse any other."""
        conn = self.client.conns.get(peer_id)
        seen = getattr(conn, "peer_tls_seen", "") if conn else ""
        if not seen or self.registry is None:
            return ""
        self.registry.record(peer_id, fingerprint=seen, trusted=True)
        self.client.pinned[peer_id] = seen
        self.log_event("ثبّتت بصمة %s (%s)" % (self.peer_names.get(peer_id, peer_id), seen),
                       "log.tls.pinned", name=self.peer_names.get(peer_id, peer_id),
                       print=seen)
        return seen

    def load_pins(self):
        """Every fingerprint approved at pairing, loaded before any connection."""
        if self.registry is None:
            return {}
        pins = {}
        for row in self.registry.snapshot():
            if row.get("fingerprint") and row.get("trusted"):
                pins[row["id"]] = row["fingerprint"]
        self.client.pinned = dict(pins)
        for peer_id, key in (self.pair_keys or {}).items():
            self.client.set_pair_key(peer_id, key)
        return pins

    def forget_token(self, peer_id):
        self.tokens.pop(peer_id, None)
        self.client.tokens.pop(peer_id, None)
        settings = load_settings()
        settings["tokens"] = self.tokens
        save_settings(settings)
        self.log_event("شلت توثيق اللابتوب عند %s" % peer_id, "log.trust.removed.peer", name=peer_id)

    def begin_pull(self, dest, paths):
        self.pull_dest = dest
        # The phone starts a stream the moment a PULL arrives, with no queue of its
        # own: two requests at once means two FILE_STARTs on one socket, and the
        # receiver keeps one open file at a time. So the desktop asks for the next
        # file only when the one before it has ended.
        self.pull_paths = [str(p) for p in paths]
        self.pull_queue = [os.path.basename(p) for p in paths]
        with self.lock:
            for path in paths:
                name = core.local_name(os.path.basename(path))
                self.pull_records[name] = {"id": "p-" + name, "name": name, "size": 0,
                                           "received": 0, "state": "queued", "path": "",
                                           "dest": dest, "error": ""}

    def _pull_record(self, name):
        return self.pull_records.get(core.local_name(name))

    def _pull_next(self):
        """Ask the phone for the next file in the list, one at a time."""
        if not self.pull_paths:
            return False
        path = self.pull_paths.pop(0)
        name = os.path.basename(path)
        try:
            peer_id, conn = self.files_peer()
        except LookupError as exc:
            self._pull_rest_failed(str(exc))
            return False
        if not self.client.send_control(conn, core.PULL, {"path": path}):
            self._pull_rest_failed("الرابط انقطع قبل ما أطلب %s" % name)
            return False
        self.pull_sent.append(name)
        del self.pull_sent[:-20]
        return True

    def _pull_rest_failed(self, why):
        """Whatever is left in the list will not arrive: say so instead of waiting."""
        for path in self.pull_paths:
            self._pull_failed(os.path.basename(path), why)
        self.pull_paths = []

    def _pull_sink(self, peer_id, name, size):
        """The phone is sending a file we asked for: write it where he picked."""
        if not self.pull_queue:
            return None
        record = self._pull_record(name)
        # A partial from an earlier attempt is the same transfer: keep its name so the
        # resume finds it instead of starting a second copy beside it.
        path = core.find_partial(self.pull_dest, name, size) or unique_path(self.pull_dest, name)
        if record is not None:
            record.update({"state": "running", "size": int(size or 0), "path": path})
        return path

    def _pull_started(self, name, size):
        record = self._pull_record(name)
        if record is not None:
            record.update({"state": "running", "size": int(size or record.get("size") or 0)})

    def _pull_finished(self, name, path, size):
        record = self._pull_record(name)
        if record is not None:
            record.update({"state": "done", "received": int(size or record.get("size") or 0),
                           "path": path})
        if self.pull_queue and self.pull_queue[0] == core.local_name(name):
            self.pull_queue.pop(0)
        self._pull_next()

    def _pull_interrupted(self, name, have, size):
        """The link dropped mid-file: the partial stays and the next try resumes it."""
        self._pull_rest_failed("انقطع النقل")
        record = self._pull_record(name)
        if record is not None:
            record.update({"state": "paused", "received": int(have or 0),
                           "size": int(size or record.get("size") or 0),
                           "error": "انقطع النقل، جرّب تاني وهاي كمّل من مكانه"})
        self.log_event("انقطع نقل %s عند %s" % (name, core.human(int(have or 0))),
                       "log.transfer.broken", name=name, size=core.human(int(have or 0)))

    def _pull_failed(self, name, error):
        record = self._pull_record(name)
        if record is not None:
            record.update({"state": "failed", "error": str(error or "فشل")})
        if self.pull_queue:
            self.pull_queue.pop(0)
        self._pull_next()

    def _pull_rejected(self, path, error):
        name = os.path.basename(str(path or "")) or (self.pull_queue[0] if self.pull_queue else "")
        reason = {"untrusted": "الموبايل مش واثق في اللابتوب",
                  "outside": "المسار خارج مجلد الموبايل",
                  "not_found": "الملف مش موجود على الموبايل",
                  "failed": "الموبايل فشل في قراية الملف"}.get(error, error or "رفض الموبايل الملف")
        self._pull_failed(name, reason)

    def state(self):
        with self.lock:
            chats = {peer: list(items) for peer, items in self.chats.items()}
        settings = load_settings()
        ip = core.local_ip()
        return {
            "name": self.name,
            "id": self.id,
            "port": self.port,
            "folder": self.recv,
            "peers": self.peers(),
            "devices": self.devices_snapshot()["devices"],
            "chats": chats,
            "texts": list(self.text_log),
            "keepalive": {"dials": self.keepalive_dials,
                          "waiting": sorted(self.keepalive),
                          "error": self.keepalive_last_error},
            "protocol": "QRB1 v1",
            "call": self.call_snapshot(),
            "files": self.files_state(),
            "log": list(self.log[-120:]),
            "ftp": {
                "on": self.ftp_server is not None,
                "port": self.ftp_port,
                "url": ("ftp://%s:%d/" % (ip, self.ftp_port)) if self.ftp_port else "",
                "user": self.ftp_user,
                "pin": self.ftp_pin,
            },
            "settings": {
                "name": self.name,
                "mode": self.theme_mode,
                "accent": self.theme_accent,
                "ftp_on": self.ftp_on,
                "ftp_port": self.ftp_wanted_port,
                "ftp_user": self.ftp_user,
                "ftp_pin": self.ftp_pin,
                "notify": self.notify_on,
                "require_sig": bool(self.client.require_sig),
                "sign": self.client.sign_state(),
                "lang": self.lang,
                "folder": self.recv,
                "phone_user": settings.get("phone_user") or "qareeb",
                "phone_pin": settings.get("phone_pin") or "",
            },
        }

    def apply_settings(self, payload):
        settings = load_settings()
        if payload.get("name"):
            self.name = str(payload["name"]).strip()[:40]
            self.discovery.my_name = self.name
            cfg = core.load_config()
            cfg["name"] = self.name
            core.save_config(cfg)
            settings["name"] = self.name
        if payload.get("folder"):
            folder = os.path.abspath(os.path.expanduser(str(payload["folder"])))
            try:
                os.makedirs(folder, exist_ok=True)
                self.recv = folder
                self.client.recv_dir = folder
                settings["folder"] = folder
                if self.ftp_server is not None:
                    self.stop_ftp()
                    self.start_ftp()
            except OSError:
                pass
        if payload.get("require_sig") is not None:
            self.client.require_sig = bool(payload["require_sig"])
            settings["require_sig"] = self.client.require_sig
            save_settings(settings)
        if payload.get("mode") is not None:
            mode = str(payload.get("mode") or "dark").lower()
            if mode in ("system", "light", "dark", "space"):
                self.theme_mode = mode
                settings["mode"] = mode
        if payload.get("accent") is not None:
            accent = str(payload.get("accent") or "teal").lower()
            if accent in ("teal", "blue", "purple", "amber", "rose"):
                self.theme_accent = accent
                settings["accent"] = accent
        if payload.get("lang") is not None:
            self.lang = "en" if str(payload.get("lang")).lower() == "en" else "ar"
            settings["lang"] = self.lang
        if "notify" in payload:
            self.notify_on = bool(payload["notify"])
            settings["notify"] = self.notify_on
        if "ftp_on" in payload:
            self.ftp_on = bool(payload["ftp_on"])
            settings["ftp_on"] = self.ftp_on
            if self.ftp_on:
                self.start_ftp()
            else:
                self.stop_ftp()
        restart = False
        if payload.get("ftp_port") and int(payload["ftp_port"]) != self.ftp_wanted_port:
            self.ftp_wanted_port = int(payload["ftp_port"])
            settings["ftp_port"] = self.ftp_wanted_port
            restart = True
        for key in ("ftp_user", "ftp_pin"):
            if key in payload and str(payload[key] or "") != getattr(self, key):
                setattr(self, key, str(payload[key] or ""))
                settings[key] = getattr(self, key)
                restart = True
        if restart and self.ftp_server is not None:
            self.stop_ftp()
            self.start_ftp()
        if "phone_user" in payload:
            settings["phone_user"] = str(payload["phone_user"] or "qareeb")
        if "phone_pin" in payload:
            settings["phone_pin"] = str(payload["phone_pin"] or "")
        save_settings(settings)
        self.discovery.ftp_port = self.ftp_port
        return {"ok": True}



# --------------------------------------------------------------- phone files

class FilesUnwired(LookupError):
    """The phone's file frames are not in this build yet."""


def device_fingerprint(device_id):
    """The same string the phone shows: the first 4 bytes of SHA-256 of the device
    id, uppercase hex, in two groups - 3F9A-C21D - so the two screens can be read
    side by side."""
    digest = hashlib.sha256(str(device_id or "").encode("utf-8")).hexdigest().upper()
    return digest[:4] + "-" + digest[4:8]


def unique_path(folder, name):
    """name.ext, then name (2).ext, name (3).ext - never overwrite what is already there."""
    base = core.local_name(name)
    stem, dot, suffix = base.rpartition(".")
    if not dot:
        stem, suffix = base, ""
    candidate = os.path.join(folder, base)
    counter = 2
    while os.path.exists(candidate):
        tail = ("%s (%d)" % (stem, counter)) + (("." + suffix) if suffix else "")
        candidate = os.path.join(folder, tail)
        counter += 1
    return candidate


class Transfer:
    """One file coming off the phone: written to a .part file, renamed when complete."""

    def __init__(self, transfer_id, name, size, dest, on_change):
        self.id = transfer_id
        # The phone's own name, spaces and Arabic included: a photo he pulled
        # should be findable under the name he saw on the phone.
        self.name = core.local_name(name)
        self.size = int(size or 0)
        self.dest = dest
        self.on_change = on_change
        self.received = 0
        self.state = "running"
        self.error = ""
        os.makedirs(dest, exist_ok=True)
        self.path = unique_path(dest, self.name)
        self.part = self.path + ".part"
        self.handle = open(self.part, "wb")

    def write(self, chunk):
        self.handle.write(chunk)
        self.received += len(chunk)
        self.on_change(self)

    def finish(self):
        try:
            self.handle.flush()
            os.fsync(self.handle.fileno())
        finally:
            self.handle.close()
        os.replace(self.part, self.path)
        self.state = "done"
        self.on_change(self)
        return self.path

    def fail(self, reason):
        self.error = str(reason or "فشل")
        self.state = "failed"
        try:
            self.handle.close()
        except OSError:
            pass
        try:
            if os.path.exists(self.part):
                os.remove(self.part)
        except OSError:
            pass
        self.on_change(self)

    def snapshot(self):
        return {"id": self.id, "name": self.name, "size": self.size, "received": self.received,
                "state": self.state, "path": self.path if self.state == "done" else "",
                "dest": self.dest, "error": self.error}


class PhoneFiles:
    """The phone's folders, over the Qareeb link.

    Listing folders and pulling files from a device the phone has trusted is being
    added to the Android side right now. Until those frames are in hand this
    adapter refuses to invent a protocol: it reports itself unwired and the panel
    says the phone needs the newer build. The panel, the destination folder and the
    writing of the files are finished and tested through DemoPhoneFiles below.
    """

    wired = False
    demo = False

    def __init__(self, app):
        self.app = app

    def trust(self):
        return {"wired": False, "trusted": False, "pending": False, "name": "", "fingerprint": ""}

    def request_trust(self):
        raise FilesUnwired("الموبايل محتاج نسخة قريب الجديدة عشان توثّق اللابتوب")

    def revoke_trust(self):
        return {"ok": True}

    def list(self, path=""):
        raise FilesUnwired("قايمة ملفات الموبايل محتاجة نسخة قريب الجديدة")

    def pull(self, paths, dest):
        raise FilesUnwired("سحب الملفات من الموبايل محتاج نسخة قريب الجديدة")


class LivePhoneFiles:
    """The phone's folders over the Qareeb link, for a device the phone has paired.

    Frames as the Android side documents them: TRUST_REQUEST(15) with our id and
    name, TRUST_REPLY(16) back with a token, then the token rides HELLO and the
    phone lists and pulls with nothing shown on it. LIST_DIR(17) / LIST_RESULT(18),
    and PULL(19) answered with the ordinary FILE_START / FILE_CHUNK / FILE_END.
    """

    wired = True
    demo = False

    ERRORS = {"untrusted": "الموبايل مش واثق في اللابتوب، اضغط وثّق الأول",
              "outside": "المسار ده خارج مجلد الموبايل",
              "not_found": "المجلد مش موجود على الموبايل",
              "not_dir": "ده مش مجلد"}

    def __init__(self, app):
        self.app = app
        self.cond = threading.Condition()
        self.pending = False
        self.last_list = None
        self.trust_reply = None

    def on_event(self, event):
        with self.cond:
            if event.get("kind") == "list-result":
                self.last_list = event
            elif event.get("kind") == "trust-reply":
                self.trust_reply = event
                self.pending = False
            self.cond.notify_all()

    def _wait(self, take, timeout):
        deadline = time.time() + timeout
        with self.cond:
            while True:
                value = take()
                if value is not None:
                    return value
                left = deadline - time.time()
                if left <= 0:
                    return None
                self.cond.wait(left)

    def trust(self):
        try:
            peer_id, conn = self.app.files_peer()
        except LookupError:
            return {"wired": True, "trusted": False, "pending": self.pending,
                    "name": "", "fingerprint": "", "connected": False}
        return {"wired": True, "trusted": bool(self.app.tokens.get(peer_id)),
                "pending": self.pending, "name": conn.peer_name,
                "fingerprint": device_fingerprint(peer_id), "connected": True}

    def request_trust(self):
        peer_id, conn = self.app.files_peer()
        with self.cond:
            self.trust_reply = None
            self.pending = True
        self.app.client.send_control(conn, core.TRUST_REQUEST,
                                     {"id": self.app.id, "name": self.app.name})
        reply = self._wait(lambda: self.trust_reply, 90.0)
        if reply is None:
            self.pending = False
            raise LookupError("الموبايل مردش على طلب التوثيق. اتأكد إن التطبيق مفتوح وجرب تاني")
        if not reply.get("granted"):
            raise LookupError("الموبايل رفض التوثيق")
        token = reply.get("token") or ""
        if not token:
            raise LookupError("الموبايل وافق من غير token")
        self.app.remember_token(peer_id, token)
        self.app.log_event("اتوثّق اللابتوب على %s" % (conn.peer_name or peer_id),
                               "log.trusted.peer", name=conn.peer_name or peer_id)
        return self.trust()

    def revoke_trust(self):
        try:
            peer_id, conn = self.app.files_peer()
        except LookupError:
            return self.trust()
        self.app.forget_token(peer_id)
        return self.trust()

    def list(self, path=""):
        peer_id, conn = self.app.files_peer()
        path = str(path or "").strip("/")
        with self.cond:
            self.last_list = None
        self.app.client.send_control(conn, core.LIST_DIR, {"path": path})
        reply = self._wait(lambda: self.last_list, 12.0)
        if reply is None:
            raise LookupError("الموبايل مردش على طلب القايمة")
        if reply.get("error"):
            raise LookupError(self.ERRORS.get(reply["error"], reply["error"]))
        entries = [{"name": str(i.get("name") or ""), "dir": bool(i.get("dir")),
                    "size": int(i.get("size") or 0), "mtime": int(i.get("mtime") or 0)}
                   for i in reply.get("entries") or []]
        parent = "/".join(path.split("/")[:-1]) if path else ""
        return {"path": path, "parent": parent, "entries": entries}

    def pull(self, paths, dest):
        peer_id, conn = self.app.files_peer()
        if not self.app.tokens.get(peer_id):
            raise LookupError("الموبايل لسه مش واثق في اللابتوب، اضغط وثّق الأول")
        self.app.begin_pull(dest, [str(p) for p in paths])
        if not self.app._pull_next():
            raise LookupError("الرابط انقطع قبل ما أطلب الملف")
        return {"ok": True, "count": len(paths)}


class DemoPhoneFiles:
    """A local folder standing in for the phone, for the tests and for trying the panel.

    Only reachable with --files-demo, never in a normal run, and the panel says it
    is a stand-in at the top so nobody mistakes it for his phone.
    """

    wired = True
    demo = True

    def __init__(self, app, root):
        self.app = app
        self.root = os.path.abspath(os.path.expanduser(root))
        os.makedirs(self.root, exist_ok=True)
        self.trusted = False
        self.pending = False

    def _inside(self, path):
        clean = os.path.normpath("/" + str(path or "").strip("/"))
        full = os.path.abspath(os.path.join(self.root, clean.lstrip("/")))
        if full != self.root and not full.startswith(self.root + os.sep):
            raise LookupError("المسار ده خارج مجلد الموبايل")
        return full, clean

    def trust(self):
        return {"wired": True, "trusted": self.trusted, "pending": self.pending,
                "name": self.app.name, "fingerprint": device_fingerprint(self.app.id),
                "demo": True}

    def request_trust(self):
        self.pending = True
        threading.Timer(1.2, self._approve).start()
        return self.trust()

    def _approve(self):
        self.pending = False
        self.trusted = True
        self.app.log_event("وثّقت اللابتوب على الموبايل (تجريبي)", "log.trusted.demo")

    def revoke_trust(self):
        self.trusted = False
        return self.trust()

    def list(self, path=""):
        full, clean = self._inside(path)
        if not os.path.isdir(full):
            raise LookupError("المجلد مش موجود على الموبايل")
        entries = []
        for name in sorted(os.listdir(full), key=lambda n: (not os.path.isdir(os.path.join(full, n)), n.lower())):
            if name.startswith("."):
                continue
            target = os.path.join(full, name)
            try:
                stat = os.stat(target)
            except OSError:
                continue
            entries.append({"name": name, "dir": os.path.isdir(target),
                            "size": 0 if os.path.isdir(target) else stat.st_size,
                            "mtime": int(stat.st_mtime * 1000)})
        parent = "/".join(clean.strip("/").split("/")[:-1])
        return {"path": clean.strip("/"), "parent": parent, "entries": entries,
                "trusted": self.trusted}

    def pull(self, paths, dest):
        if not self.trusted:
            raise LookupError("الموبايل لسه مش واثق في اللابتوب، وثّقه الأول")
        queue = []
        for path in paths:
            full, clean = self._inside(path)
            if not os.path.isfile(full):
                raise LookupError("الملف مش موجود: %s" % path)
            queue.append((full, os.path.basename(full)))
        for full, name in queue:
            self.app.start_transfer(name, os.path.getsize(full), dest,
                                    reader=lambda f=full: self._chunks(f))
        return {"ok": True, "count": len(queue)}

    @staticmethod
    def _chunks(path):
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(core.CHUNK_SIZE)
                if not chunk:
                    return
                yield chunk


# ------------------------------------------------------------------ web layer

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl" data-mode="dark" data-accent="teal">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>قريب</title>
<style>
  /* The app's own theme, read from Theme.kt: three bases (light, true-black dark,
     deep-navy space) and the five accents, with the same container colours. */
  :root {
    --radius-card: 26px; --radius-row: 22px; --radius-item: 18px;
    --gap: 12px; --pad-card: 16px;
    --primary: #0B6B5B; --on-primary: #FFFFFF; --primary-soft: #C8E8DF;
    --bg: #FAF9F6; --surface: #FFFFFF; --text: #1A1C1B; --muted: #4A4F4D;
    --variant: #EFEDE7; --outline: #C9C6BE; --error: #B3261E;
    --card-fill: #FFFFFF; --card-line: #C9C6BE; --header-fill: #FFFFFF; --header-ink: #1A1C1B;
  }
  /* Pure black, for an AMOLED panel: nothing is drawn as a lighter grey slab.
     The glass fill is dropped here and the contrast comes from the 1px outlines,
     so the cards stay readable without lighting up the whole screen. */
  html[data-mode="dark"] {
    --bg: #000000; --surface: #000000; --text: #EDEDED; --muted: #B5B5B5;
    --variant: #101010; --outline: #3A3A3A; --error: #F2B8B5;
    --card-fill: #000000; --card-line: #2A2A2A;
    --header-fill: #000000; --header-ink: #EDEDED;
  }
  html[data-mode="dark"] .card { background: #000000; border-color: var(--card-line); }
  html[data-mode="dark"] header { border-bottom: 1px solid var(--card-line); }
  html[data-mode="dark"] header .pill { background: transparent; border: 1px solid var(--card-line); }
  html[data-mode="dark"] .tab { background: transparent; }
  html[data-mode="dark"] .tab.active { background: #000000; }
  html[data-mode="dark"] .bubble { background: #000000; border-color: var(--card-line); }
  html[data-mode="dark"] .toast { background: #EDEDED; color: #000000; }
  html[data-mode="space"] {
    --bg: #060A14; --surface: #0D1526; --text: #E4EAF6; --muted: #AEBBD1;
    --variant: #1A2438; --outline: #2C3A54; --error: #FFB4AB;
    --card-fill: rgba(255,255,255,.06); --card-line: rgba(255,255,255,.10);
    --header-fill: rgba(255,255,255,.05); --header-ink: #E4EAF6;
  }
  html[data-accent="teal"][data-mode="light"] { --primary: #0B6B5B; --primary-soft: #C8E8DF; --on-primary: #FFFFFF; }
  html[data-accent="teal"][data-mode="dark"], html[data-accent="teal"][data-mode="space"] { --primary: #6FD3BC; --primary-soft: #005046; --on-primary: #00140F; }
  html[data-accent="blue"][data-mode="light"] { --primary: #1B5E9E; --primary-soft: #D3E4FF; --on-primary: #FFFFFF; }
  html[data-accent="blue"][data-mode="dark"], html[data-accent="blue"][data-mode="space"] { --primary: #8FC2FF; --primary-soft: #0B3A6B; --on-primary: #00140F; }
  html[data-accent="purple"][data-mode="light"] { --primary: #6236A8; --primary-soft: #EADCFF; --on-primary: #FFFFFF; }
  html[data-accent="purple"][data-mode="dark"], html[data-accent="purple"][data-mode="space"] { --primary: #CDB6FF; --primary-soft: #3B2168; --on-primary: #00140F; }
  html[data-accent="amber"][data-mode="light"] { --primary: #8A5A00; --primary-soft: #FFDFA0; --on-primary: #FFFFFF; }
  html[data-accent="amber"][data-mode="dark"], html[data-accent="amber"][data-mode="space"] { --primary: #F2C069; --primary-soft: #5C4200; --on-primary: #00140F; }
  html[data-accent="rose"][data-mode="light"] { --primary: #8C2F49; --primary-soft: #FFD9E1; --on-primary: #FFFFFF; }
  html[data-accent="rose"][data-mode="dark"], html[data-accent="rose"][data-mode="space"] { --primary: #FFB1C4; --primary-soft: #6E243A; --on-primary: #00140F; }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text); height: 100vh;
    font-family: "Noto Naskh Arabic", "Noto Sans Arabic", "Cantarell", "DejaVu Sans", system-ui, sans-serif;
    display: flex; flex-direction: column; font-size: 15px;
  }
  #sky { position: fixed; inset: 0; width: 100%; height: 100%; z-index: 0; display: none; }
  html[data-mode="space"] #sky { display: block; }
  html[data-mode="space"] body { background: transparent; }
  .app { position: relative; z-index: 1; display: flex; flex-direction: column; height: 100vh; }
  header { display: flex; align-items: center; gap: 12px; padding: 12px 18px;
    background: var(--header-fill); color: var(--header-ink); direction: inherit;
    border-bottom: 1px solid var(--card-line); }
  header .brand { font-size: 20px; font-weight: 700; letter-spacing: .5px; }
  header .me { opacity: .9; font-size: 13px; }
  header .spacer { flex: 1; }
  header .pill { background: rgba(255,255,255,.18); border-radius: 999px; padding: 4px 10px; font-size: 12px; }
  /* The device list keeps the right side in both languages: the row is laid out
     physically (ltr) and the list is ordered last, so only the text inside flips
     with the language. The divider is the list's own left edge, always. */
  main { flex: 1; display: flex; min-height: 0; direction: ltr; }
  /* The device list sits on the right, next to the tabs, with the divider on its
     left edge. main stays ltr so the two children keep this order on any locale. */
  aside { width: 300px; background: var(--surface); border-left: 1px solid var(--outline);
    order: 2; display: flex; flex-direction: column; min-height: 0; }
  .aside-head { display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-bottom: 1px solid var(--outline); }
  .aside-head h2 { font-size: 15px; margin: 0; flex: 1; }
  .devices { overflow-y: auto; flex: 1; }
  .device { display: flex; align-items: center; gap: 10px; padding: 12px 14px; cursor: pointer;
    border-bottom: 1px solid var(--card-line); border-radius: var(--radius-row); }
  .device:hover { background: var(--variant); }
  .device.active { background: var(--primary-soft); }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--outline); flex: none; }
  .dot.on { background: #1FA971; box-shadow: 0 0 0 3px rgba(31,169,113,.18); }
  .device .meta { min-width: 0; flex: 1; }
  .device .n { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .device .a { font-size: 12px; color: var(--muted); }
  section { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .tabs { display: flex; gap: 4px; padding: 10px 16px 0; background: var(--surface); border-bottom: 1px solid var(--outline); }
  .tab { padding: 8px 14px; border-radius: 10px 10px 0 0; cursor: pointer; color: var(--muted); font-size: 14px; }
  .tab.active { background: var(--bg); color: var(--primary); font-weight: 700; }
  .panel { flex: 1; min-height: 0; display: none; flex-direction: column; padding: 14px 16px; gap: 10px; overflow-y: auto; }
  .panel.active { display: flex; }
  .messages { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding: 4px; }
  .messages.drag { outline: 2px dashed var(--primary); outline-offset: -6px; border-radius: 14px; background: var(--primary-soft); }
  /* fit-content, because a two-word message was being drawn as a 70%-wide box:
     the column stretches its children and max-width only capped the stretch. */
  .bubble { max-width: 70%; width: fit-content; padding: 9px 13px; border-radius: 14px; background: var(--surface); border: 1px solid var(--outline); line-height: 1.5; word-wrap: break-word; }
  .bubble.mine { align-self: flex-start; background: var(--primary-soft); border-color: transparent; }
  /* The other side's messages sit at the far edge, so the two sides are told apart
     by position and not only by colour. Logical edges, so Arabic and English
     mirror each other instead of one of them looking wrong. */
  .bubble:not(.mine):not(.system) { align-self: flex-end; }
  .bubble.system { align-self: center; background: transparent; border: none; color: var(--muted); font-size: 12px; }
  .bubble .time { display: block; font-size: 11px; color: var(--muted); margin-top: 4px; }
  /* A message is laid out in the direction it was written: a link stays a left to
     right block instead of wrapping ragged inside the Arabic page. */
  .bubble .txt { display: block; text-align: start; }
  .bubble .fname { font-weight: 600; }
  .bubble button { padding: 4px 10px; font-size: 12px; margin-top: 6px; }
  .composer { display: flex; gap: 8px; align-items: center; }
  input[type=text], input[type=password], input[type=number] {
    flex: 1; padding: 11px 13px; border-radius: 12px; border: 1px solid var(--outline);
    background: var(--surface); color: var(--text); font: inherit; outline: none; }
  input:focus { border-color: var(--primary); }
  button { font: inherit; cursor: pointer; border-radius: 12px; border: 1px solid var(--outline);
    background: var(--surface); color: var(--text); padding: 10px 14px; }
  button.primary { background: var(--primary); color: var(--on-primary); border-color: transparent; font-weight: 700; }
  button.danger { color: var(--error); border-color: var(--error); }
  button:disabled { opacity: .5; cursor: default; }
  .row { display: flex; gap: 10px; align-items: center; }
  .card { background: var(--card-fill); border: 1px solid var(--card-line); border-radius: var(--radius-card);
    padding: var(--pad-card); display: flex; flex-direction: column; gap: 10px; }
  html[data-mode="light"] .card { background: var(--surface); border-color: var(--outline); }
  .card h3 { margin: 0; font-size: 14px; color: var(--primary); font-weight: 700; }
  .hint { font-size: 12px; color: var(--muted); line-height: 1.6; }
  .filelist { display: flex; flex-direction: column; gap: 6px; max-height: 34vh; overflow-y: auto; }
  .topo { background: rgba(255,255,255,.02); border: 1px solid var(--line); border-radius: 14px;
          padding: 8px; overflow: auto; }
  .topo svg { display: block; width: 100%; height: auto; }
  .topo-legend { display: flex; gap: 18px; flex-wrap: wrap; margin: 10px 2px 4px; font-size: 12.5px;
                 color: var(--muted); }
  .topo-legend span { display: inline-flex; align-items: center; gap: 6px; }
  .topo-legend .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
  .topo-legend .dot.connected { background: #35d6a4; }
  .topo-legend .dot.online { background: #f0b429; }
  .topo-legend .dot.offline { background: #6b7280; }
  .fileitem { display: flex; align-items: center; gap: 8px; padding: 8px 10px;
    border: 1px solid var(--card-line); border-radius: var(--radius-item); }
  .fileitem .grow { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  /* A name is drawn the way it was written, so the Latin extension stays at its
     end: in the RTL page «صورة 1.jpg» was laid out as «jpg.1 صورة», which reads as
     if the extension came first. Display only - the stored name is untouched. */
  .nm { direction: ltr; unicode-bidi: isolate; text-align: right; }
  html[dir="ltr"] .nm { text-align: left; }
  .empty { color: var(--muted); text-align: center; margin: auto; font-size: 13px; line-height: 1.9; }
  label.switch { display: flex; align-items: center; gap: 8px; cursor: pointer; }
  code { background: var(--variant); padding: 3px 7px; border-radius: 7px; font-size: 13px; direction: ltr; display: inline-block; }
  .toast { position: fixed; inset-inline-start: 50%; transform: translateX(-50%); bottom: 22px; background: var(--text); color: var(--bg); padding: 10px 16px; border-radius: 12px; opacity: 0; transition: opacity .2s; pointer-events: none; font-size: 13px; z-index: 9; }
  .toast.show { opacity: .95; }
  table.kv { width: 100%; border-collapse: collapse; font-size: 13px; }
  table.kv td { padding: 5px 4px; border-bottom: 1px solid var(--variant); }
  table.kv td:first-child { color: var(--muted); width: 42%; }
  table.kv td:last-child { direction: ltr; text-align: left; }
  .log { display: flex; flex-direction: column; gap: 4px; max-height: 28vh; overflow-y: auto; font-size: 12px; }
  .log div { display: flex; gap: 8px; border-bottom: 1px solid var(--variant); padding: 4px 2px; }
  /* The transfer queue: one row per file, a bar for how far it got. */
  .queue { display: flex; flex-direction: column; gap: 8px; }
  .queue .job { display: flex; align-items: center; gap: 10px; padding: 10px 12px;
    border: 1px solid var(--card-line); border-radius: var(--radius-item); }
  .queue .job .meta { flex: 1; min-width: 0; }
  .queue .job .n { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .queue .job .a { color: var(--muted); font-size: 12px; }
  .queue .job .bar { width: 120px; height: 6px; border-radius: 3px; background: var(--variant); overflow: hidden; }
  .queue .job .bar span { display: block; height: 100%; background: var(--primary); }
  .queue .job.failed .bar span { background: var(--error); }
  .queue .job .acts { display: flex; gap: 6px; }
  /* The two panes: the phone on one side, this laptop on the other. */
  .panes { display: grid; grid-template-columns: 1fr auto 1fr; gap: 10px; align-items: start; }
  .panes .pane { min-width: 0; }
  .panes .filelist { max-height: 260px; overflow: auto; }
  .panes .arrows { display: flex; flex-direction: column; gap: 8px; padding-top: 34px; }
  .panes .arrows button { font-size: 18px; padding: 6px 12px; }
  .log .t { color: var(--muted); flex: none; direction: ltr; }
  .badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; background: var(--variant); color: var(--muted); }
  .badge.on { background: var(--primary-soft); color: var(--primary); }
  .callbar { padding: 2px 2px 8px; }
  .callbar button { padding: 8px 12px; font-size: 13px; }
  .callbtn { display: flex; flex-direction: column; align-items: center; gap: 1px;
    padding: 7px 16px; line-height: 1.15; min-width: 92px; }
  .callbtn .big { font-size: 15px; font-weight: 700; }
  .callbtn small { font-size: 10.5px; opacity: .8; }
  .call-overlay { position: fixed; inset: 0; background: rgba(8,12,11,.88); display: none;
    align-items: center; justify-content: center; z-index: 20; }
  .call-overlay.show { display: flex; }
  .call-box { width: min(880px, 94vw); background: var(--surface); border: 1px solid var(--outline);
    border-radius: 20px; padding: 16px; display: flex; flex-direction: column; gap: 12px; direction: inherit; }
  .call-head { display: flex; align-items: center; gap: 10px; }
  .call-head .t { font-weight: 700; flex: 1; }
  .call-head .timer { font-variant-numeric: tabular-nums; color: var(--muted); direction: ltr; }
  .call-videos { position: relative; background: #0B0F0E; border-radius: 14px; overflow: hidden;
    min-height: 240px; display: flex; align-items: center; justify-content: center; }
  .call-videos video { width: 100%; max-height: 50vh; background: #0B0F0E; display: block; object-fit: contain; }
  .call-videos #localVideo { position: absolute; inset-inline-end: 12px; bottom: 12px; width: 26%;
    max-width: 190px; border-radius: 12px; border: 1px solid rgba(255,255,255,.28); background: #000; }
  .call-videos.voice #remoteVideo, .call-videos.voice #localVideo { display: none; }
  .call-videos.voice { min-height: 150px; background: transparent; }
  .call-avatar { display: none; flex-direction: column; align-items: center; gap: 8px; }
  .call-videos.voice .call-avatar { display: flex; }
  .call-avatar b { width: 92px; height: 92px; border-radius: 50%; display: grid; place-items: center;
    font-size: 34px; font-weight: 700; color: var(--primary); background: var(--primary-soft);
    border: 1px solid var(--outline); }
  .call-avatar small { color: var(--muted); font-size: 12px; }
  .call-msg { text-align: center; color: var(--muted); font-size: 13px; min-height: 18px; }
  .call-controls { display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }
  .call-controls button { min-width: 104px; }
  .call-controls button.on { background: var(--primary-soft); color: var(--primary);
    border-color: transparent; font-weight: 700; }
  .call-devices { display: flex; gap: 12px; flex-wrap: wrap; justify-content: center;
    font-size: 12px; color: var(--muted); }
  .call-devices select { font: inherit; padding: 7px 9px; border-radius: 10px; border: 1px solid var(--outline);
    background: var(--surface); color: var(--text); max-width: 44vw; }
</style>
</head>
<body>
<canvas id="sky"></canvas>
<div class="app">
<header>
  <div class="brand">قريب</div>
  <div class="me" id="me"></div>
  <div class="spacer"></div>
  <button id="langBtn" class="pill" style="cursor:pointer">English</button>
  <div class="pill" id="livePill" data-i18n-title="live.title"></div>
  <div class="pill" id="ftpPill"></div>
</header>
<main>
  <aside>
    <div class="aside-head">
      <h2 data-i18n="devices"></h2>
      <button id="refresh" data-i18n="refresh" data-i18n-title="refresh_title"></button>
    </div>
    <div class="devices" id="devices"></div>
  </aside>
  <section>
    <div class="tabs">
      <div class="tab active" data-tab="chat" data-i18n="tab.chat"></div>
      <div class="tab" data-tab="files" data-i18n="tab.files"></div>
      <div class="tab" data-tab="transfer" data-i18n="tab.transfer"></div>
      <div class="tab" data-tab="admin" data-i18n="tab.admin"></div>
      <div class="tab" data-tab="topology" data-i18n="tab.topology"></div>
      <div class="tab" data-tab="net" data-i18n="tab.net"></div>
      <div class="tab" data-tab="settings" data-i18n="tab.settings"></div>
    </div>
    <div class="panel active" id="panel-chat">
      <div class="row callbar">
        <span class="hint" id="peerHint" data-i18n="pick.device"></span>
        <span style="flex:1"></span>
        <button id="callVoice" class="callbtn" data-i18n-title="call.voice.title">
          <span class="big" data-i18n="call.voice"></span><small data-i18n="call.voice.sub"></small></button>
        <button id="callVideo" class="callbtn primary" data-i18n-title="call.video.title">
          <span class="big" data-i18n="call.video"></span><small data-i18n="call.video.sub"></small></button>
      </div>
      <div class="messages" id="messages"><div class="empty" data-i18n="pick.device"></div></div>
      <div class="composer">
        <button id="attach" data-i18n="send.file" data-i18n-title="send.file.title"></button>
        <input type="file" id="fileInput" style="display:none">
        <input type="text" id="text" data-i18n-placeholder="composer.hint" autocomplete="off">
        <button class="primary" id="send" data-i18n="send"></button>
      </div>
    </div>
    <div class="panel" id="panel-files">
      <div class="card">
        <h3 data-i18n="files.title"></h3>
        <div class="row">
          <span class="badge" id="trustBadge">-</span>
          <span class="grow hint" id="trustHint"></span>
          <button id="trustBtn" data-i18n="trust.button"></button>
        </div>
        <div class="hint" data-i18n="files.trust.hint"></div>
      </div>
      <div class="card">
        <div class="row">
          <button id="filesUp" data-i18n-title="files.up">⬆</button>
          <code class="grow" id="filesPath" style="overflow:hidden;text-overflow:ellipsis">/</code>
          <button id="filesRefresh" data-i18n="files.refresh"></button>
        </div>
        <div class="filelist" id="phoneFiles"><div class="empty" data-i18n="files.open.panel"></div></div>
        <div class="row">
          <label class="switch"><input type="checkbox" id="filesAll"> <span data-i18n="files.pickall"></span></label>
          <span class="hint grow" id="filesPicked"><span id="filesPickedText"></span> <span class="mono" id="filesPickedSize" dir="ltr"></span></span>
        </div>
      </div>
      <div class="card">
        <h3 data-i18n="files.dest"></h3>
        <div class="row"><input type="text" id="filesDest" data-i18n-placeholder="files.destpath"><button id="filesPick" data-i18n="files.pickfolder"></button></div>
        <div id="dirPicker" style="display:none">
          <div class="row"><button id="dirUp">⬆</button><code class="grow" id="dirPath" style="overflow:hidden;text-overflow:ellipsis"></code><button id="dirUse" data-i18n="files.usedest"></button></div>
          <div class="filelist" id="dirList"></div>
        </div>
        <div class="row"><button class="primary" id="filesPull" data-i18n="files.pullselected"></button>
          <button id="filesQueue" data-i18n="files.queue"></button>
          <button id="filesOpenFolder" data-i18n="files.openfolder"></button>
          <span class="hint" id="filesHint"></span></div>
      </div>
      <div class="card">
        <h3 data-i18n="files.downloaded"></h3>
        <div class="log" id="transfers"><div class="empty" data-i18n="files.nothing"></div></div>
      </div>
      <div class="card">
        <h3 data-i18n="files.ftp.title"></h3>
        <div class="row"><code id="myFtp">-</code><button id="copyFtp" data-i18n="files.copy"></button></div>
        <div class="hint"><span id="ftpHint"></span> <code id="myFolder"></code></div>
        <div class="row"><button id="ftpPut" data-i18n="files.upload"></button><input type="file" id="ftpInput" style="display:none">
          <span class="hint" id="ftpPeerHint" data-i18n="pick.first"></span></div>
        <div class="hint" data-i18n="files.ftp.port"></div>
      </div>
    </div>
    <div class="panel" id="panel-transfer">
      <div class="card">
        <h3 data-i18n="panes.title"></h3>
        <div class="panes">
          <div class="pane">
            <div class="row"><button id="phoneUp" data-i18n-title="panes.up">⬆</button>
              <code class="grow" id="phonePath">/</code>
              <button id="phoneRefresh" data-i18n-title="panes.refresh">⟳</button></div>
            <div class="filelist" id="phonePane"><div class="empty" data-i18n="panes.pick"></div></div>
            <div class="hint" id="phoneSelHint"></div>
          </div>
          <div class="arrows">
            <button id="toLaptop" data-i18n-title="panes.to.laptop">→</button>
            <button id="toPhone" data-i18n-title="panes.to.phone">←</button>
          </div>
          <div class="pane">
            <div class="row"><button id="localUp" data-i18n-title="panes.up">⬆</button>
              <code class="grow" id="localPath">~</code>
              <button id="localRefresh" data-i18n-title="panes.refresh">⟳</button></div>
            <div class="filelist" id="localPane"><div class="empty" data-i18n="panes.empty"></div></div>
            <div class="hint" id="localSelHint"></div>
          </div>
        </div>
      </div>
      <div class="card">
        <h3 data-i18n="transfer.title"></h3>
        <div class="row"><span class="grow hint" data-i18n="transfer.hint"></span>
          <button id="transferClear" data-i18n="transfer.clear"></button></div>
        <div class="hint" id="transferCounts">-</div>
        <div class="queue" id="transferJobs"><div class="empty" data-i18n="transfer.empty"></div></div>
      </div>
    </div>
    <div class="panel" id="panel-admin">
      <div class="card">
        <h3 data-i18n="admin.title"></h3>
        <table class="kv" id="deviceInfo"><tr><td data-i18n="admin.pick"></td><td></td></tr></table>
        <div class="row"><input id="deviceName" type="text" maxlength="40" data-i18n-ph="admin.name.ph">
          <button id="deviceSave" data-i18n="admin.rename"></button>
          <button class="danger" id="deviceForget" data-i18n="admin.forget"></button></div>
        <div class="row"><button class="danger" id="disconnect" data-i18n="admin.disconnect"></button>
          <button id="reconnect" data-i18n="admin.reconnect"></button>
          <span class="hint" data-i18n="admin.disconnect.hint2"></span></div>
      </div>
      <div class="card">
        <h3 data-i18n="admin.files.title"></h3>
        <div class="row"><button id="ftpRefresh" data-i18n="admin.files.refresh"></button><button id="pullAll" data-i18n="admin.files.pullall"></button>
          <span class="hint" id="pullHint"></span></div>
        <div class="filelist" id="ftpFiles"><div class="empty" data-i18n="pick.first"></div></div>
        <div class="hint" data-i18n="admin.files.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="admin.log"></h3>
        <div class="log" id="log"></div>
      </div>
    </div>
    <div class="panel" id="panel-topology">
      <div class="card">
        <h3 data-i18n="topo.title"></h3>
        <div class="row">
          <span class="hint grow" id="topoSummary">-</span>
          <button id="topoRefresh" data-i18n="refresh"></button>
        </div>
        <div class="topo" id="topoBox" dir="ltr"><div class="empty" data-i18n="topo.loading"></div></div>
        <div class="topo-legend">
          <span><i class="dot connected"></i><span data-i18n="topo.connected"></span></span>
          <span><i class="dot online"></i><span data-i18n="topo.online"></span></span>
          <span><i class="dot offline"></i><span data-i18n="topo.offline"></span></span>
        </div>
        <div class="hint" data-i18n="topo.hint"></div>
      </div>
    </div>
    <div class="panel" id="panel-net">
      <div class="card">
        <h3 data-i18n="net.title"></h3>
        <div class="row"><button id="netRefresh" data-i18n="net.refresh"></button>
          <span class="hint" id="netHint"></span></div>
        <table class="kv" id="netTable"><tr><td>لسه</td><td></td></tr></table>
      </div>
      <div class="card">
        <h3 data-i18n="wifi.title"></h3>
        <div class="row">
          <span class="badge" id="wifiNow">لسه</span>
          <span class="badge" id="wifiStats">لسه</span>
          <span class="badge" id="wifiDistance">لسه</span>
          <span class="badge" id="wifiFtm">لسه</span>
        </div>
        <canvas id="wifiChart" height="180" style="width:100%;height:180px"></canvas>
        <div class="hint" id="wifiNote" data-i18n="wifi.hint"></div>
        <div class="log" id="wifiChanges"></div>
      </div>
      <div class="card">
        <h3 data-i18n="net.tools"></h3>
        <div class="hint">القراءة بأدوات النظام الموجودة، وبدون root قدر الإمكان. اللي مش متاح بيظهر مش متاح، مش برقم مزيف.</div>
        <table class="kv" id="netTools"><tr><td>لسه</td><td></td></tr></table>
      </div>
      <div class="card">
        <h3 data-i18n="net.ifaces"></h3>
        <div class="filelist" id="netIfaces"><div class="empty">لسه</div></div>
      </div>
    </div>
    <div class="panel" id="panel-settings">
      <div class="card">
        <h3 data-i18n="settings.lang"></h3>
        <div class="row" id="langRow" style="gap:6px;flex-wrap:wrap">
          <button data-lang="ar" data-i18n="lang.arabic"></button>
          <button data-lang="en" data-i18n="lang.english"></button>
        </div>
        <div class="hint" data-i18n="lang.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="theme.title"></h3>
        <div class="row" id="modeRow" style="gap:6px;flex-wrap:wrap">
          <button data-mode="system" data-i18n="theme.system"></button>
          <button data-mode="light" data-i18n="theme.light"></button>
          <button data-mode="dark" data-i18n="theme.dark"></button>
          <button data-mode="space" data-i18n="theme.space"></button>
        </div>
        <div class="hint" data-i18n="theme.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="accent.title"></h3>
        <div class="row" id="accentRow" style="gap:8px"></div>
        <div class="hint" data-i18n="accent.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="name.title"></h3>
        <div class="row"><input type="text" id="setName"></div>
        <div class="hint" data-i18n="name.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="notify.title"></h3>
        <label class="switch"><input type="checkbox" id="setNotify"> <span data-i18n="notify.switch"></span></label>
        <div class="hint" data-i18n="notify.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="sign.title"></h3>
        <label class="switch"><input type="checkbox" id="setRequireSig"> <span data-i18n="sign.require"></span></label>
        <div class="hint" data-i18n="sign.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="ftp.title"></h3>
        <label class="switch"><input type="checkbox" id="setFtpOn"> <span data-i18n="ftp.on"></span></label>
        <div class="row"><span data-i18n="set.port"></span><input type="number" id="setFtpPort" style="max-width:110px"></div>
        <div class="row"><span data-i18n="set.user"></span><input type="text" id="setFtpUser" data-i18n-ph="set.optional"></div>
        <div class="row"><span data-i18n="set.pin"></span><input type="password" id="setFtpPin" data-i18n-ph="set.optional"></div>
        <div class="hint" data-i18n="ftp.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="phone.ftp.title"></h3>
        <div class="row"><span data-i18n="set.user"></span><input type="text" id="setPhoneUser" placeholder="qareeb"></div>
        <div class="row"><span data-i18n="set.pin"></span><input type="password" id="setPhonePin" data-i18n-ph="phone.pin.ph"></div>
        <div class="hint" data-i18n="phone.ftp.hint"></div>
      </div>
      <div class="card">
        <h3 data-i18n="folder.title"></h3>
        <div class="row"><input type="text" id="setFolder"></div>
      </div>
      <div class="card">
        <h3 data-i18n="secure.title"></h3>
        <table class="kv">
          <tr><td data-i18n="secure.state"></td><td><span class="badge" id="secureBadge">-</span></td></tr>
          <tr><td data-i18n="secure.fingerprint"></td><td><code id="secureFingerprint" dir="ltr">-</code></td></tr>
        </table>
        <div class="hint" data-i18n="secure.hint"></div>
      </div>
      <div class="row"><button class="primary" id="saveSettings" data-i18n="set.save"></button><span class="hint" id="saveHint"></span></div>
    </div>
  </section>
</main>
</div>
<div class="call-overlay" id="callOverlay">
  <div class="call-box">
    <div class="call-head"><span class="t" id="callTitle">مكالمة</span><span class="timer" id="callTimer"></span></div>
    <div class="call-videos" id="callVideos">
      <video id="remoteVideo" autoplay playsinline></video>
      <video id="localVideo" autoplay playsinline muted></video>
      <div class="call-avatar" id="callAvatar"><b id="callAvatarText">ق</b><small id="callAvatarHint">مكالمة صوت</small></div>
    </div>
    <div class="call-msg" id="callMsg"></div>
    <div class="call-controls" id="callControls"></div>
    <div class="call-devices" id="callDevices">
      <label>المايك <select id="micSelect"></select></label>
      <label>الكاميرا <select id="camSelect"></select></label>
    </div>
  </div>
</div>
<div class="toast" id="toast"></div>
<script>
/* ------------------------------------------------------------------ i18n */
/* One table, both languages, and the direction follows the language: Arabic is
   right-to-left and mirrors the whole layout, English is left-to-right. Arabic
   here is plain standard Arabic, not a dialect. */
const I18N = {
 "devices": {
  "ar": "الأجهزة",
  "en": "Devices"
 },
 "refresh": {
  "ar": "تحديث",
  "en": "Refresh"
 },
 "refresh_title": {
  "ar": "بحث من جديد",
  "en": "Search again"
 },
 "tab.chat": {
  "ar": "المحادثة",
  "en": "Chat"
 },
 "tab.files": {
  "ar": "الملفات",
  "en": "Files"
 },
 "tab.admin": {
  "ar": "الإدارة",
  "en": "Admin"
 },
 "tab.net": {
  "ar": "الشبكة",
  "en": "Network"
 },
 "tab.settings": {
  "ar": "الإعدادات",
  "en": "Settings"
 },
 "pick.device": {
  "ar": "اختار جهاز من القائمة",
  "en": "Pick a device from the list"
 },
 "call.voice": {
  "ar": "صوت",
  "en": "Voice"
 },
 "call.voice.sub": {
  "ar": "بدون كاميرا",
  "en": "No camera"
 },
 "call.video": {
  "ar": "فيديو",
  "en": "Video"
 },
 "call.video.sub": {
  "ar": "بالكاميرا",
  "en": "With camera"
 },
 "call.voice.title": {
  "ar": "مكالمة صوتية، بدون كاميرا",
  "en": "Voice call, no camera"
 },
 "call.video.title": {
  "ar": "مكالمة فيديو، بالكاميرا في الاتجاهين",
  "en": "Video call, camera both ways"
 },
 "send.file": {
  "ar": "+ ملف",
  "en": "+ File"
 },
 "send.file.title": {
  "ar": "إرسال ملف",
  "en": "Send a file"
 },
 "composer.hint": {
  "ar": "اكتب رسالة، أو أفلت ملفًا هنا",
  "en": "Write a message, or drop a file here"
 },
 "send": {
  "ar": "إرسال",
  "en": "Send"
 },
 "files.title": {
  "ar": "ملفات الموبايل",
  "en": "Phone files"
 },
 "trust.button": {
  "ar": "وثّق اللابتوب",
  "en": "Trust this computer"
 },
 "files.trust.hint": {
  "ar": "التوثيق مرة واحدة على الموبايل. بعدها اللابتوب ده يقدر يشوف مجلدات الموبايل ويسحب منها من غير ما توافق على كل ملف.",
  "en": "Trusted once on the phone. After that this computer can list the phone\"s folders and pull files without approving each one."
 },
 "admin.title": {
  "ar": "تفاصيل الجهاز",
  "en": "Device details"
 },
 "admin.pick": {
  "ar": "اختار جهاز",
  "en": "Pick a device"
 },
 "admin.disconnect": {
  "ar": "قطع الاتصال",
  "en": "Disconnect"
 },
 "admin.reconnect": {
  "ar": "إعادة الاتصال",
  "en": "Reconnect"
 },
 "admin.disconnect.hint": {
  "ar": "القطع ينهي الرابط الحالي فقط، ويبقى الجهاز ظاهرًا. إعادة الاتصال تنشئ رابطًا جديدًا.",
  "en": "Disconnecting ends the current link only; the device stays listed. Reconnecting builds a new link."
 },
 "admin.log": {
  "ar": "سجل الاتصال والنقل",
  "en": "Connection and transfer log"
 },
 "net.title": {
  "ar": "الشبكة دلوقتي",
  "en": "Network now"
 },
 "net.refresh": {
  "ar": "اقرأ تاني",
  "en": "Read again"
 },
 "wifi.title": {
  "ar": "الواي فاي مع الوقت",
  "en": "Wi-Fi over time"
 },
 "wifi.hint": {
  "ar": "الإشارة بالـdBm على الوقت. المسافة تقديرية، والنطاق يوضح الفرق.",
  "en": "Signal in dBm over time. The distance is an estimate, and the range shows the uncertainty."
 },
 "net.tools": {
  "ar": "الأدوات والصلاحيات",
  "en": "Tools and privileges"
 },
 "net.tools.hint": {
  "ar": "القراءة بأدوات النظام الموجودة، وبدون root قد الإمكان. اللي مش متاح بيظهر مش متاح، مش برقم مزيف.",
  "en": "Read with the system tools that are available, without root where possible. What cannot be read shows as unavailable, never as a made-up number."
 },
 "net.ifaces": {
  "ar": "الواجهات",
  "en": "Interfaces"
 },
 "theme.title": {
  "ar": "المظهر",
  "en": "Appearance"
 },
 "theme.system": {
  "ar": "حسب النظام",
  "en": "System"
 },
 "theme.light": {
  "ar": "فاتح",
  "en": "Light"
 },
 "theme.dark": {
  "ar": "داكن",
  "en": "Dark"
 },
 "theme.space": {
  "ar": "فضائي",
  "en": "Space"
 },
 "theme.hint": {
  "ar": "نفس أوضاع التطبيق: فاتح، داكن بأسود حقيقي، وفضائي بالنجوم.",
  "en": "The same modes the app has: light, dark on true black, and space with stars."
 },
 "accent.title": {
  "ar": "اللون الأساسي",
  "en": "Accent colour"
 },
 "accent.hint": {
  "ar": "نفس الخمس ألوان اللي في التطبيق.",
  "en": "The same five colours the app uses."
 },
 "name.title": {
  "ar": "اسمي على الشبكة",
  "en": "My name on the network"
 },
 "name.hint": {
  "ar": "ده الاسم اللي بيظهر في تطبيق الموبايل.",
  "en": "The name the phone app shows."
 },
 "notify.title": {
  "ar": "إشعارات سطح المكتب",
  "en": "Desktop notifications"
 },
 "notify.label": {
  "ar": "إشعار لما الموبايل يتصل أو يبعت ملف والنافذة مش في المقدمة",
  "en": "Notify when the phone calls or sends a file while the window is not in front"
 },
 "notify.hint": {
  "ar": "مفيش إشعار وانت شغال في النافذة؛ الإشعار بيطلع بس لما تكون في حاجة تانية أو النافذة مقفولة.",
  "en": "No notification while you are working in the window; it only shows when you are somewhere else or the window is closed."
 },
 "ftp.title": {
  "ar": "نقل الملفات (FTP)",
  "en": "File transfer (FTP)"
 },
 "ftp.on": {
  "ar": "تشغيل خادم FTP على الحاسوب",
  "en": "Run the FTP server on this computer"
 },
 "ftp.port": {
  "ar": "المنفذ",
  "en": "Port"
 },
 "ftp.user": {
  "ar": "المستخدم",
  "en": "User"
 },
 "ftp.optional": {
  "ar": "اختياري",
  "en": "optional"
 },
 "ftp.pin": {
  "ar": "الرقم السري",
  "en": "PIN"
 },
 "folder.title": {
  "ar": "مجلد الملفات",
  "en": "Files folder"
 },
 "settings.save": {
  "ar": "حفظ الإعدادات",
  "en": "Save settings"
 },
 "settings.lang": {
  "ar": "اللغة",
  "en": "Language"
 },
 "wifi.signal": {
  "ar": "الإشارة: {value} dBm",
  "en": "Signal: {value} dBm"
 },
 "wifi.unavailable": {
  "ar": "الإشارة: غير متاحة",
  "en": "Signal: unavailable"
 },
 "wifi.channel": {
  "ar": "قناة {n}",
  "en": "channel {n}"
 },
 "wifi.width": {
  "ar": "عرض {n} MHz",
  "en": "width {n} MHz"
 },
 "wifi.speed": {
  "ar": "{n} Mbit/s",
  "en": "{n} Mbit/s"
 },
 "wifi.stats": {
  "ar": "متوسط {avg} · أفضل {best} · أضعف {worst} ({n} قراءة)",
  "en": "Average {avg} · best {best} · worst {worst} ({n} readings)"
 },
 "wifi.nostats": {
  "ar": "مفيش قراءات لسه",
  "en": "No readings yet"
 },
 "wifi.distance": {
  "ar": "المسافة للراوتر: تقدير {m} م (بين {low} و{high} م)",
  "en": "Distance to the router: about {m} m (between {low} and {high} m)"
 },
 "wifi.nodistance": {
  "ar": "المسافة: مش متاحة (مفيش قراءة إشارة)",
  "en": "Distance: unavailable, no signal reading"
 },
 "wifi.ftm.yes": {
  "ar": "الكارت بيدعم FTM: {role}",
  "en": "Card supports FTM: {role}"
 },
 "wifi.ftm.no": {
  "ar": "FTM مش متاح: {why}",
  "en": "FTM unavailable: {why}"
 },
 "wifi.lastread": {
  "ar": "آخر قراءة: {time}",
  "en": "Last read: {time}"
 },
 "devices.empty": {
  "ar": "مفيش أجهزة ظاهرة. افتح التطبيق على الموبايل واقعد على شاشة الأجهزة، وبعدين اضغط تحديث.",
  "en": "No devices visible. Open the app on the phone, stay on the devices screen, then press Refresh."
 },
 "devices.searching": {
  "ar": "بدور على الأجهزة...",
  "en": "Searching for devices"
 },
 "call.incoming": {
  "ar": "مكالمة جاية",
  "en": "Incoming call"
 },
 "call.ringing": {
  "ar": "بجرس على الموبايل...",
  "en": "Ringing the phone"
 },
 "call.connecting": {
  "ar": "بجهّز الصوت والصورة...",
  "en": "Setting up audio and video"
 },
 "call.active": {
  "ar": "المكالمة شغالة",
  "en": "Call in progress"
 },
 "call.accept": {
  "ar": "أرد",
  "en": "Answer"
 },
 "call.decline": {
  "ar": "أرفض",
  "en": "Decline"
 },
 "call.ok": {
  "ar": "تمام",
  "en": "Done"
 },
 "call.mute": {
  "ar": "كتم المايك",
  "en": "Mute"
 },
 "call.muted": {
  "ar": "المايك مقفول",
  "en": "Mic muted"
 },
 "call.cam.on": {
  "ar": "الكاميرا شغالة",
  "en": "Camera on"
 },
 "call.cam.off": {
  "ar": "الكاميرا مقفولة",
  "en": "Camera off"
 },
 "call.end": {
  "ar": "إنهاء",
  "en": "End"
 },
 "call.voice.title2": {
  "ar": "مكالمة صوت",
  "en": "Voice call"
 },
 "call.video.title2": {
  "ar": "مكالمة فيديو",
  "en": "Video call"
 },
 "lang.arabic": {
  "ar": "العربية",
  "en": "Arabic"
 },
 "lang.english": {
  "ar": "English",
  "en": "English"
 },
 "lang.hint": {
  "ar": "تغيير لغة الواجهة. لوحة الأجهزة تبقى على اليمين في الحالتين.",
  "en": "Changes the interface language. The device list stays on the right in both."
 },
 "admin.name": {
  "ar": "الاسم",
  "en": "Name"
 },
 "admin.id": {
  "ar": "المعرّف",
  "en": "Identifier"
 },
 "admin.ip": {
  "ar": "عنوان IP",
  "en": "IP address"
 },
 "admin.port": {
  "ar": "بورت قريب",
  "en": "Qareeb port"
 },
 "admin.ftp.port": {
  "ar": "بورت FTP",
  "en": "FTP port"
 },
 "admin.protocol": {
  "ar": "البروتوكول",
  "en": "Protocol"
 },
 "admin.state": {
  "ar": "حالة الاتصال",
  "en": "Connection state"
 },
 "admin.seen": {
  "ar": "آخر ظهور",
  "en": "Last seen"
 },
 "admin.linked": {
  "ar": "الرابط مفتوح من",
  "en": "Link open since"
 },
 "admin.rtt": {
  "ar": "زمن الـHELLO",
  "en": "HELLO round trip"
 },
 "admin.source": {
  "ar": "مصدر الاكتشاف",
  "en": "Discovery source"
 },
 "admin.first": {
  "ar": "أول ما شفته",
  "en": "First seen"
 },
 "admin.from.beacon": {
  "ar": "بث UDP",
  "en": "UDP broadcast"
 },
 "admin.from.link": {
  "ar": "رابط TCP",
  "en": "TCP link"
 },
 "admin.ftp.advertised": {
  "ar": "من البث",
  "en": "advertised"
 },
 "admin.ftp.default": {
  "ar": "افتراضي",
  "en": "default"
 },
 "admin.connected": {
  "ar": "متصل",
  "en": "Connected"
 },
 "admin.online": {
  "ar": "على الشبكة، مفيش رابط مفتوح",
  "en": "On the network, no open link"
 },
 "admin.offline": {
  "ar": "غير متصل",
  "en": "Offline"
 },
 "admin.lastactivity": {
  "ar": "آخر نشاط",
  "en": "last activity"
 },
 "chat.empty": {
  "ar": "مفيش رسايل لسه. اكتب تحت وابعت، أو اسحب ملف على الشات.",
  "en": "No messages yet. Write below and send, or drop a file on the chat."
 },
 "file.pending": {
  "ar": "بيوصل...",
  "en": "Receiving"
 },
 "file.open": {
  "ar": "افتح",
  "en": "Open"
 },
 "file.opened": {
  "ar": "اتفتح",
  "en": "Opened"
 },
 "file.open.failed": {
  "ar": "مش قادر أفتحه",
  "en": "Could not open it"
 },
 "log.empty": {
  "ar": "مفيش أحداث لسه",
  "en": "No events yet"
 },
 "pick.first": {
  "ar": "اختار جهاز الأول",
  "en": "Pick a device first"
 },
 "ftp.off": {
  "ar": "FTP مقفول",
  "en": "FTP off"
 },
 "trust.demo": {
  "ar": "وضع تجريبي",
  "en": "demo mode"
 },
 "trust.trusted": {
  "ar": "الموبايل واثق في اللابتوب",
  "en": "The phone trusts this computer"
 },
 "trust.revoke": {
  "ar": "شيل التوثيق",
  "en": "Remove trust"
 },
 "trust.waiting": {
  "ar": "مستني موافقتك على الموبايل",
  "en": "Waiting for your approval on the phone"
 },
 "trust.newphone": {
  "ar": "محتاج نسخة الموبايل الجديدة",
  "en": "Needs the newer phone build"
 },
 "files.picked": {
  "ar": "مختار {n} ملف",
  "en": "{n} selected"
 },
 "files.pick.hint": {
  "ar": "اختار ملفات من القايمة",
  "en": "Pick files from the list"
 },
 "files.refresh": {
  "ar": "تحديث",
  "en": "Refresh"
 },
 "files.nolist": {
  "ar": "مفيش قايمة لسه",
  "en": "No list yet"
 },
 "files.empty": {
  "ar": "المجلد فاضي، أو اضغط تحديث",
  "en": "The folder is empty, or press Refresh"
 },
 "files.open.panel": {
  "ar": "افتح اللوحة عشان تشوف ملفات الموبايل",
  "en": "Open the panel to see the phone's files"
 },
 "files.folder": {
  "ar": "مجلد",
  "en": "Folder"
 },
 "files.dirs.empty": {
  "ar": "مفيش مجلدات جوه ده",
  "en": "No folders in here"
 },
 "files.state.done": {
  "ar": "خلص",
  "en": "Done"
 },
 "files.state.failed": {
  "ar": "فشل: {error}",
  "en": "Failed: {error}"
 },
 "files.ftp.title": {
  "ar": "أو عن طريق FTP",
  "en": "Or over FTP"
 },
 "files.copy": {
  "ar": "نسخ",
  "en": "Copy"
 },
 "files.ftp.hint": {
  "ar": "افتح العنوان ده من مدير الملفات على الموبايل أو أي جهاز على نفس الشبكة. الملفات بتتحفظ في",
  "en": "Open this address from the phone's file manager or any device on the same network. Files are saved in"
 },
 "files.ftp.port": {
  "ar": "بيروح على مجلد الاستقبال في التطبيق عن طريق FTP على البورت 2221.",
  "en": "It goes to the app's incoming folder over FTP on port 2221."
 },
 "trust.nowire": {
  "ar": "قايمة مجلدات الموبايل والسحب من غير موافقة كل مرة محتاجين نسخة قريب الجديدة على الموبايل. لحد ما تنزل، سحب الملفات شغال من تاب الإدارة عن طريق FTP بالـPIN.",
  "en": "Listing the phone's folders and pulling without approving each file needs the newer phone build. Until it lands, pulling files still works from the Admin tab over FTP with the PIN."
 },
 "trust.ask.once": {
  "ar": "اضغط وثّق، وبعدين وافق على «{name}» من تطبيق الموبايل مرة واحدة.",
  "en": "Press trust, then approve «{name}» from the phone app once."
 },
 "trust.ask.phone": {
  "ar": "روح للموبايل: الإدارة ← الأجهزة الموثوقة، ووافق على «{name}» ({fingerprint}).",
  "en": "On the phone: Admin, then Trusted devices, and approve «{name}» ({fingerprint})."
 },
 "trust.none": {
  "ar": "غير موثّق",
  "en": "Not trusted"
 },
 "trust.laptop": {
  "ar": "اللابتوب",
  "en": "this computer"
 },
 "trust.waiting.short": {
  "ar": "استنى شوية…",
  "en": "Waiting…"
 },
 "files.pickall": {
  "ar": "تحديد الكل",
  "en": "Select all"
 },
 "files.dest": {
  "ar": "هينزل فين",
  "en": "Downloads to"
 },
 "files.destpath": {
  "ar": "مسار المجلد على اللاب",
  "en": "Folder path on this computer"
 },
 "files.pickfolder": {
  "ar": "اختار مجلد",
  "en": "Choose a folder"
 },
 "files.usedest": {
  "ar": "استخدم ده",
  "en": "Use this"
 },
 "files.pullselected": {
  "ar": "اسحب المحدد",
  "en": "Pull selected"
 },
 "files.openfolder": {
  "ar": "افتح المجلد",
  "en": "Open folder"
 },
 "files.downloaded": {
  "ar": "اللي نزل",
  "en": "Downloaded"
 },
 "files.nothing": {
  "ar": "لسه مفيش ملفات نزلت",
  "en": "Nothing downloaded yet"
 },
 "files.up": {
  "ar": "مجلد فوق",
  "en": "Up one folder"
 },
 "files.upload": {
  "ar": "ارفع ملف للموبايل",
  "en": "Upload a file to the phone"
 },
 "call.busy": {
  "ar": "في مكالمة شغالة بالفعل",
  "en": "There is already a call in progress"
 },
 "call.nodevice": {
  "ar": "المتصفح مش بيدعم المايك والكاميرا",
  "en": "The browser does not support the microphone and camera"
 },
 "call.media.failed": {
  "ar": "الوسائط مش قادرة تعدي",
  "en": "The media cannot get through"
 },
 "call.media.lost": {
  "ar": "الإشارة بتقطع...",
  "en": "The signal is breaking up"
 },
 "call.link.dropped": {
  "ar": "الرابط اتقطع",
  "en": "The link dropped"
 },
 "call.peer.declined": {
  "ar": "الجهاز رفض المكالمة",
  "en": "The device declined the call"
 },
 "call.finished": {
  "ar": "المكالمة خلصت",
  "en": "The call ended"
 },
 "call.stopped": {
  "ar": "المكالمة وقفت",
  "en": "The call stopped"
 },
 "call.stopped.reason": {
  "ar": "المكالمة وقفت",
  "en": "The call stopped"
 },
 "call.video.arrived": {
  "ar": "وصل فيديو من الطرف التاني",
  "en": "Video arrived from the other side"
 },
 "call.mic.changed": {
  "ar": "المايك اتغير",
  "en": "Microphone changed"
 },
 "call.cam.changed": {
  "ar": "الكاميرا اتغيرت",
  "en": "Camera changed"
 },
 "call.cam": {
  "ar": "كاميرا",
  "en": "Camera"
 },
 "call.mic": {
  "ar": "مايك",
  "en": "Microphone"
 },
 "call.started.voice": {
  "ar": "بدأت مكالمة صوت (من غير كاميرا)",
  "en": "Started a voice call without the camera"
 },
 "call.started.video": {
  "ar": "بدأت مكالمة فيديو",
  "en": "Started a video call"
 },
 "theme.save.failed": {
  "ar": "مش قادر أحفظ المظهر",
  "en": "Could not save the appearance"
 },
 "media.none": {
  "ar": "مفيش وسائط",
  "en": "No media"
 },
 "media.audio": {
  "ar": "صوت",
  "en": "audio"
 },
 "media.video": {
  "ar": "فيديو",
  "en": "video"
 },
 "admin.files.title": {
  "ar": "ملفات الموبايل - سحب مباشر من غير سؤال على الموبايل",
  "en": "Phone files, pulled directly without asking the phone"
 },
 "admin.files.refresh": {
  "ar": "تحديث القائمة",
  "en": "Refresh list"
 },
 "admin.files.pullall": {
  "ar": "سحب الكل",
  "en": "Pull all"
 },
 "admin.files.hint": {
  "ar": "بيمشي على FTP بالـPIN اللي في الإعدادات، فمفيش أي موافقة مطلوبة من ناحية الموبايل.",
  "en": "Works over FTP with the PIN from the settings, so no approval is needed on the phone."
 },
 "admin.disconnect.hint2": {
  "ar": "الفصل بيقطع الرابط الحالي بس، الجهاز بيفضل ظاهر. إعادة الاتصال بتقفل الرابط وتبني واحد جديد.",
  "en": "Disconnecting ends the current link only and the device stays listed. Reconnecting builds a new one."
 },
 "log.msg.in": {
  "ar": "رسالة من {name}",
  "en": "Message from {name}"
 },
 "log.link.renewed": {
  "ar": "الرابط كان واقع، قفلته وفتحت واحد جديد",
  "en": "The link was dead: closed it and opened a new one"
 },
 "log.keepalive": {
  "ar": "فتحت جلسة مع {name}",
  "en": "Opened a session with {name}"
 },
 "log.msg.dup": {
  "ar": "رسالة مكررة من {name} ({id}) — ما اتضافتش تاني",
  "en": "Duplicate message from {name} ({id}) - not added twice"
 },
 "log.msg.out": {
  "ar": "رسالة لـ {name}",
  "en": "Message to {name}"
 },
 "log.file.in": {
  "ar": "وصل ملف: {name}",
  "en": "File received: {name}"
 },
 "log.file.out": {
  "ar": "ملف لـ {name}: {file} ({route})",
  "en": "File to {name}: {file} ({route})"
 },
 "log.transfer.broken": {
  "ar": "انقطع نقل {name} عند {size}",
  "en": "Transfer of {name} stopped at {size}"
 },
 "log.connect": {
  "ar": "اتصال بـ {name}",
  "en": "Connected to {name}"
 },
 "log.disconnect": {
  "ar": "انقطع الاتصال بـ {name}",
  "en": "Disconnected from {name}"
 },
 "log.disconnected": {
  "ar": "فصلت الاتصال بـ {name}",
  "en": "You disconnected {name}"
 },
 "log.reconnected": {
  "ar": "عاودت الاتصال بـ {name} ({addr})",
  "en": "Reconnected to {name} ({addr})"
 },
 "log.call.in.video": {
  "ar": "مكالمة فيديو جاية من {name}",
  "en": "Video call incoming from {name}"
 },
 "log.call.in.voice": {
  "ar": "مكالمة صوت جاية من {name}",
  "en": "Voice call incoming from {name}"
 },
 "log.call.out.video": {
  "ar": "مكالمة فيديو لـ {name}",
  "en": "Video call to {name}"
 },
 "log.call.out.voice": {
  "ar": "مكالمة صوت لـ {name}",
  "en": "Voice call to {name}"
 },
 "log.call.busy": {
  "ar": "مكالمة من {name} اترفضت: في مكالمة شغالة",
  "en": "Call from {name} declined: another call is running"
 },
 "log.call.accepted": {
  "ar": "{name} رد على المكالمة",
  "en": "{name} accepted the call"
 },
 "log.call.declined": {
  "ar": "{name} رفض المكالمة",
  "en": "{name} declined the call"
 },
 "log.call.ended": {
  "ar": "{name} قفل المكالمة",
  "en": "{name} ended the call"
 },
 "log.call.i.accepted": {
  "ar": "رديت على مكالمة {name}",
  "en": "You accepted the call from {name}"
 },
 "log.call.i.declined": {
  "ar": "رفضت مكالمة {name}",
  "en": "You declined the call from {name}"
 },
 "log.call.i.ended": {
  "ar": "قفلت مكالمة {name}",
  "en": "You ended the call with {name}"
 },
 "log.call.failed": {
  "ar": "المكالمة فشلت: {error}",
  "en": "The call failed: {error}"
 },
 "log.call.link": {
  "ar": "الرابط بالموبايل {host}:{port} · آخر كلام منه قبل {quiet} ثانية",
  "en": "Link to the phone at {host}:{port}, last word from it {quiet}s ago"
 },
 "log.call.sdp.failed": {
  "ar": "وصف الوسائط ما اتبعتش للموبايل: الرابط واقع",
  "en": "The media description never reached the phone: the link is down"
 },
 "log.call.ice.failed": {
  "ar": "المرشحات ما اتبعتش للموبايل: الرابط واقع",
  "en": "The network candidates never reached the phone: the link is down"
 },
 "log.call.giveup.link": {
  "ar": "المكالمة اتقفلت والرابط كان {link} · آخر كلام من الموبايل قبل {quiet} ثانية",
  "en": "Gave up; the link was {link}, last word from the phone {quiet}s earlier"
 },
 "log.offer.resent": {
  "ar": "عدت إرسال العرض للموبايل",
  "en": "Sent the offer to the phone again"
 },
 "log.pulled": {
  "ar": "سحبت {count} ملف من {name}",
  "en": "Pulled {count} files from {name}"
 },
 "log.opened": {
  "ar": "فتحت {file}",
  "en": "Opened {file}"
 },
 "log.downloaded": {
  "ar": "نزلت {file} ({size})",
  "en": "Downloaded {file} ({size})"
 },
 "log.download.failed": {
  "ar": "فشل سحب {file}: {error}",
  "en": "Could not pull {file}: {error}"
 },
 "log.trust.asked": {
  "ar": "طلبت توثيق اللابتوب على الموبايل",
  "en": "Asked the phone to trust this laptop"
 },
 "log.trust.removed": {
  "ar": "شلت توثيق اللابتوب من الموبايل",
  "en": "Removed this laptop's trust on the phone"
 },
 "log.trust.removed.peer": {
  "ar": "شلت توثيق اللابتوب عند {name}",
  "en": "Removed this laptop's trust at {name}"
 },
 "log.trusted.peer": {
  "ar": "اتوثّق اللابتوب على {name}",
  "en": "The phone trusted this laptop ({name})"
 },
 "log.trusted.demo": {
  "ar": "وثّقت اللابتوب على الموبايل (تجريبي)",
  "en": "Trusted this laptop on the phone (demo mode)"
 },
 "chat.sys.connected": {
  "ar": "اتصل",
  "en": "Connected"
 },
 "chat.sys.disconnected": {
  "ar": "انقطع الاتصال",
  "en": "Disconnected"
 },
 "chat.sys.call.dropped": {
  "ar": "المكالمة اتقطعت",
  "en": "The call dropped"
 },
 "toast.opened": {
  "ar": "اتفتح",
  "en": "Opened"
 },
 "toast.open.failed": {
  "ar": "مش قادر أفتحه: {error}",
  "en": "Could not open it: {error}"
 },
 "toast.open.device.failed": {
  "ar": "مش قادر أفتح الجهاز ده: {error}",
  "en": "Could not open this device: {error}"
 },
 "toast.media.failed": {
  "ar": "مش قادر أفتح المايك أو الكاميرا: {error}",
  "en": "Could not open the microphone or camera: {error}"
 },
 "toast.call.start.failed": {
  "ar": "مش قادر أبدأ المكالمة: {error}",
  "en": "Could not start the call: {error}"
 },
 "toast.call.accept.failed": {
  "ar": "مش قادر أرد: {error}",
  "en": "Could not answer the call: {error}"
 },
 "toast.sdp.failed": {
  "ar": "وصف الوسائط مرفوض: {error}",
  "en": "The media description was rejected: {error}"
 },
 "toast.offer.failed": {
  "ar": "فشل تجهيز العرض: {error}",
  "en": "Could not prepare the offer: {error}"
 },
 "toast.media.no.camera": {
  "ar": "الكاميرا مش بتفتح، فالمكالمة صوت بس: {error}",
  "en": "The camera would not open, so this call is voice only: {error}"
 },
 "toast.theme.failed": {
  "ar": "مش قادر أحفظ المظهر: {error}",
  "en": "Could not save the theme: {error}"
 },
 "toast.list.failed": {
  "ar": "مش قادر أجيب القايمة: {error}",
  "en": "Could not fetch the list: {error}"
 },
 "toast.pick.file": {
  "ar": "اختار ملف الأول",
  "en": "Pick a file first"
 },
 "toast.pulling": {
  "ar": "بسحب {count} ملف إلى {dest}",
  "en": "Pulling {count} files into {dest}"
 },
 "toast.pull.failed": {
  "ar": "فشل السحب: {error}",
  "en": "Pull failed: {error}"
 },
 "toast.dest.set": {
  "ar": "هينزل في {path}",
  "en": "Will download into {path}"
 },
 "toast.folder.failed": {
  "ar": "مش قادر أقرا المجلد: {error}",
  "en": "Could not read the folder: {error}"
 },
 "toast.trust.revoked": {
  "ar": "شلت التوثيق",
  "en": "Trust removed"
 },
 "toast.trust.ask": {
  "ar": "اطلب الموافقة من الموبايل دلوقتي",
  "en": "Approve it on the phone now"
 },
 "toast.failed": {
  "ar": "مش قادر: {error}",
  "en": "Could not do it: {error}"
 },
 "toast.send.failed": {
  "ar": "مش قادر أبعت: {error}",
  "en": "Could not send: {error}"
 },
 "toast.sending": {
  "ar": "ببعت {file}...",
  "en": "Sending {file}..."
 },
 "toast.sent": {
  "ar": "اتبعت {file}{route}",
  "en": "Sent {file}{route}"
 },
 "toast.sent.via": {
  "ar": " عبر {route}",
  "en": " over {route}"
 },
 "toast.send.file.failed": {
  "ar": "فشل {file}: {error}",
  "en": "{file} failed: {error}"
 },
 "toast.downloaded.one": {
  "ar": "نزل: {file}",
  "en": "Downloaded: {file}"
 },
 "toast.download.failed": {
  "ar": "فشل التنزيل: {error}",
  "en": "Download failed: {error}"
 },
 "toast.pulling.all": {
  "ar": "بسحب كل الملفات...",
  "en": "Pulling every file..."
 },
 "toast.pulled.count": {
  "ar": "نزل {count} ملف",
  "en": "Downloaded {count} files"
 },
 "toast.save.failed": {
  "ar": "مش قادر أحفظ: {error}",
  "en": "Could not save: {error}"
 },
 "toast.disconnected": {
  "ar": "اتفصل",
  "en": "Disconnected"
 },
 "toast.disconnect.failed": {
  "ar": "مش قادر أفصل: {error}",
  "en": "Could not disconnect: {error}"
 },
 "toast.reconnected": {
  "ar": "اتصل تاني بـ {name} ({rtt} ms)",
  "en": "Reconnected to {name} ({rtt} ms)"
 },
 "toast.reconnect.failed": {
  "ar": "مش قادر أعيد الاتصال: {error}",
  "en": "Could not reconnect: {error}"
 },
 "toast.copied": {
  "ar": "اتنسخ: {text}",
  "en": "Copied: {text}"
 },
 "chat.pick.device": {
  "ar": "اختار جهاز من القائمة على اليمين",
  "en": "Pick a device from the list on the right"
 },
 "devices.online": {
  "ar": "متصل",
  "en": "online"
 },
 "notify.online": {
  "ar": "{name} بقى على الشبكة",
  "en": "{name} is online"
 },
 "notify.call.in.video": {
  "ar": "مكالمة فيديو من {name}",
  "en": "Video call from {name}"
 },
 "notify.call.in.voice": {
  "ar": "مكالمة صوت من {name}",
  "en": "Voice call from {name}"
 },
 "notify.device": {
  "ar": "جهاز",
  "en": "a device"
 },
 "ago.now": {
  "ar": "دلوقتي",
  "en": "now"
 },
 "ago.seconds": {
  "ar": "من {n} ثانية",
  "en": "{n} seconds ago"
 },
 "ago.minutes": {
  "ar": "من {n} دقيقة",
  "en": "{n} minutes ago"
 },
 "ago.hours": {
  "ar": "من {n} ساعة",
  "en": "{n} hours ago"
 },
 "ago.days": {
  "ar": "من {n} يوم",
  "en": "{n} days ago"
 },
 "devices.lastseen": {
  "ar": "آخر ظهور {ago}",
  "en": "last seen {ago}"
 },
 "admin.name.ph": {
  "ar": "اسم الجهاز",
  "en": "Device name"
 },
 "admin.rename": {
  "ar": "احفظ الاسم",
  "en": "Save name"
 },
 "admin.forget": {
  "ar": "شيل الجهاز",
  "en": "Forget device"
 },
 "admin.fingerprint": {
  "ar": "بصمة الجهاز",
  "en": "Fingerprint"
 },
 "admin.trust": {
  "ar": "الثقة",
  "en": "Trust"
 },
 "admin.trust.yes": {
  "ar": "موثوق",
  "en": "trusted"
 },
 "admin.trust.no": {
  "ar": "مش موثق",
  "en": "not trusted"
 },
 "admin.registry": {
  "ar": "في السجل",
  "en": "In the registry"
 },
 "admin.registry.known": {
  "ar": "مسجل",
  "en": "recorded"
 },
 "admin.registry.live": {
  "ar": "لسه مش مسجل",
  "en": "not recorded yet"
 },
 "toast.renamed": {
  "ar": "اتحفظ الاسم",
  "en": "Name saved"
 },
 "toast.rename.failed": {
  "ar": "مش قادر أحفظ الاسم: {error}",
  "en": "Could not save the name: {error}"
 },
 "toast.forgot": {
  "ar": "شلت الجهاز",
  "en": "Device forgotten"
 },
 "toast.forget.failed": {
  "ar": "مش قادر أشيل الجهاز: {error}",
  "en": "Could not forget the device: {error}"
 },
 "log.device.renamed": {
  "ar": "سميت الجهاز {name}",
  "en": "Named the device {name}"
 },
 "log.device.forgot": {
  "ar": "شلت الجهاز {name}",
  "en": "Forgot the device {name}"
 },
 "ago.second.one": {
  "ar": "من ثانية",
  "en": "1 second ago"
 },
 "ago.minute.one": {
  "ar": "من دقيقة",
  "en": "1 minute ago"
 },
 "ago.hour.one": {
  "ar": "من ساعة",
  "en": "1 hour ago"
 },
 "ago.day.one": {
  "ar": "من يوم",
  "en": "1 day ago"
 },
 "call.answer.sent": {
  "ar": "بعت الرد (answer)",
  "en": "Sent the answer"
 },
 "call.ice.restart": {
  "ar": "عملت ICE restart ({n}/{max}) - {why}",
  "en": "ICE restart ({n}/{max}) - {why}"
 },
 "call.ice.skip.gap": {
  "ar": "الإشارة بتقطع بس لسه بدري على restart ({ms} ms)",
  "en": "The link went quiet; too soon for another restart ({ms} ms)"
 },
 "call.ice.skip.max": {
  "ar": "المكالمة دي استهلكت الـ4 restart بتوعها",
  "en": "This call has used its 4 restarts"
 },
 "call.ice.skip.answerer": {
  "ar": "الإشارة بتقطع عند اللي رد، والـrestart من اللي بدأ",
  "en": "The link went quiet on the answering side; the caller restarts"
 },
 "call.ice.answer": {
  "ar": "وصل offer جديد (ufrag {ufrag}) - بعت answer من غير ما أقطع المكالمة",
  "en": "New offer (ufrag {ufrag}) - answered without dropping the call"
 },
 "call.ice.newgen": {
  "ar": "جيل candidates جديد ({ufrag}) - رميت اللي فات",
  "en": "New candidate generation ({ufrag}) - dropped the old one"
 },
 "call.ice.failed": {
  "ar": "ICE restart فشل: {error}",
  "en": "ICE restart failed: {error}"
 },
 "call.why.failed": {
  "ar": "الرابط فشل",
  "en": "the link failed"
 },
 "call.why.quiet": {
  "ar": "الإشارة بتقطع",
  "en": "the link went quiet"
 },
 "call.why.network": {
  "ar": "شبكة اللاب اتغيرت",
  "en": "the laptop's network changed"
 },
 "admin.loss": {
  "ar": "الفقد في إطارات HELLO",
  "en": "HELLO frame loss"
 },
 "admin.app": {
  "ar": "نسخة التطبيق على الموبايل",
  "en": "Phone app version"
 },
 "admin.kind": {
  "ar": "نوع الجهاز",
  "en": "Device type"
 },
 "log.reconnect.registry": {
  "ar": "هجرب أوصل {name} على آخر عنوان في السجل ({addr})",
  "en": "Trying {name} at the address the registry last saw ({addr})"
 },
 "tab.transfer": {
  "ar": "النقل",
  "en": "Transfer"
 },
 "files.queue": {
  "ar": "حط في الطابور",
  "en": "Add to queue"
 },
 "transfer.title": {
  "ar": "طابور النقل",
  "en": "Transfer queue"
 },
 "transfer.hint": {
  "ar": "ملف واحد في المرة، وكل ملف بيتحسب SHA-256 لما يوصل.",
  "en": "One file at a time, and every file is hashed with SHA-256 when it lands."
 },
 "transfer.clear": {
  "ar": "نضّف اللي خلص",
  "en": "Clear finished"
 },
 "transfer.empty": {
  "ar": "مفيش ملفات في الطابور",
  "en": "Nothing in the queue"
 },
 "transfer.counts": {
  "ar": "شغال {running} · مستني {queued} · واقف {paused} · خلص {done} · فشل {failed}",
  "en": "{running} running · {queued} waiting · {paused} paused · {done} done · {failed} failed"
 },
 "transfer.pause": {
  "ar": "وقّف",
  "en": "Pause"
 },
 "transfer.resume": {
  "ar": "كمّل",
  "en": "Resume"
 },
 "transfer.retry": {
  "ar": "جرّب تاني",
  "en": "Retry"
 },
 "transfer.remove": {
  "ar": "شيل",
  "en": "Remove"
 },
 "transfer.from.phone": {
  "ar": "من الموبايل",
  "en": "from the phone"
 },
 "transfer.to.phone": {
  "ar": "للموبايل",
  "en": "to the phone"
 },
 "transfer.state.queued": {
  "ar": "مستني",
  "en": "waiting"
 },
 "transfer.state.running": {
  "ar": "بيتنقل",
  "en": "moving"
 },
 "transfer.state.paused": {
  "ar": "واقف",
  "en": "paused"
 },
 "transfer.state.done": {
  "ar": "خلص",
  "en": "done"
 },
 "transfer.state.failed": {
  "ar": "فشل",
  "en": "failed"
 },
 "transfer.queued": {
  "ar": "حطيت {n} ملف في الطابور",
  "en": "Queued {n} files"
 },
 "log.transfer.queued": {
  "ar": "حطيت {name} في طابور النقل",
  "en": "Queued {name}"
 },
 "panes.title": {
  "ar": "الملفات: الموبايل واللابتوب",
  "en": "Files: phone and laptop"
 },
 "panes.pick": {
  "ar": "اختار جهاز من القايمة الأول",
  "en": "Pick a device from the list first"
 },
 "panes.empty": {
  "ar": "المجلد فاضي",
  "en": "This folder is empty"
 },
 "panes.up": {
  "ar": "مجلد فوق",
  "en": "Up one folder"
 },
 "panes.refresh": {
  "ar": "اقرأ المجلد تاني",
  "en": "Reload this folder"
 },
 "panes.selected": {
  "ar": "مختار {n}",
  "en": "{n} selected"
 },
 "panes.to.laptop": {
  "ar": "نزّلهم على اللابتوب",
  "en": "Bring them to the laptop"
 },
 "panes.to.phone": {
  "ar": "ابعتهم للموبايل",
  "en": "Send them to the phone"
 },
 "log.transfer.restart": {
  "ar": "السيرفر ما بيدعمش الاستكمال، هنزّل {name} من الأول",
  "en": "That server has no resume; {name} starts from the beginning"
 },
 "transfer.resumed": {
  "ar": "كمّل من {done}",
  "en": "continued from {done}"
 },
 "log.transfer.resumed": {
  "ar": "بكمّل {name} من {done} بايت",
  "en": "Continuing {name} from {done} bytes"
 },
 "secure.title": {
  "ar": "الاتصال الآمن",
  "en": "Secure connection"
 },
 "secure.state": {
  "ar": "حالة TLS",
  "en": "TLS"
 },
 "secure.ready": {
  "ar": "جاهز",
  "en": "ready"
 },
 "secure.missing": {
  "ar": "مش جاهز",
  "en": "not ready"
 },
 "secure.fingerprint": {
  "ar": "بصمة اللابتوب",
  "en": "This laptop's fingerprint"
 },
 "secure.hint": {
  "ar": "الموبايل بيوثق في البصمة دي مرة واحدة، وبعدها القناة بتتشفّر.",
  "en": "The phone trusts this fingerprint once, and the channel is encrypted from then on."
 },
 "admin.tls": {
  "ar": "تشفير القناة",
  "en": "Channel encryption"
 },
 "admin.tls.on": {
  "ar": "مشفّرة (TLS)",
  "en": "encrypted (TLS)"
 },
 "admin.tls.off": {
  "ar": "نص عادي",
  "en": "plain text"
 },
 "log.tls.pinned": {
  "ar": "ثبّتت بصمة {name} ({print})",
  "en": "Pinned {name}'s fingerprint ({print})"
 },
 "log.pair.key": {
  "ar": "خزّنت مفتاح اقتران لـ {name}",
  "en": "Stored a pairing key for {name}"
 },
 "sign.title": {
  "ar": "التوقيع على الأوامر الإدارية",
  "en": "Signing administrative commands"
 },
 "sign.require": {
  "ar": "ارفض أي أمر إداري من غير توقيع",
  "en": "Refuse any administrative command that is not signed"
 },
 "sign.hint": {
  "ar": "الأوامر الإدارية هي اللي بتغيّر حالة الجهاز أو بتقرا ملفاته: الاقتران، التسمية، الإزالة، سحب الثقة، عرض الملفات، السحب، وكتابة ملف على الموبايل. الرسايل والمكالمات مش إدارية. طول ما المفتاح مش موجود عند الطرفين، الأمر من غير توقيع بيتقبل وبيتسجل «غير موقّع».",
  "en": "Administrative commands are the ones that change the device or read its files: pairing, rename, remove, revoke, listing, pulling, and writing a file to the phone. Messages and calls are not administrative. Until both sides hold a key, an unsigned command is accepted and recorded as unsigned."
 },
 "admin.sign": {
  "ar": "توقيع الأوامر",
  "en": "Command signing"
 },
 "admin.sign.signed": {
  "ar": "موقّع",
  "en": "signed"
 },
 "admin.sign.unsigned": {
  "ar": "غير موقّع",
  "en": "unsigned"
 },
 "admin.sign.none": {
  "ar": "لسه مفيش أمر",
  "en": "no command yet"
 },
 "admin.sign.required": {
  "ar": "التوقيع إجباري",
  "en": "signature required"
 },
 "log.admin.signed": {
  "ar": "{name}: أمر إداري {frame} موقّع وصحيح",
  "en": "{name}: {frame} is signed and checks out"
 },
 "log.admin.unsigned": {
  "ar": "{name}: أمر إداري {frame} غير موقّع ({why})",
  "en": "{name}: {frame} is unsigned ({why})"
 },
 "log.admin.refused": {
  "ar": "{name}: أمر إداري {frame} اترفض ({why})",
  "en": "{name}: {frame} was refused ({why})"
 },
 "live.on": {
  "ar": "مباشر",
  "en": "Live"
 },
 "live.off": {
  "ar": "الستريم مقفول",
  "en": "Stream off"
 },
 "live.title": {
  "ar": "التحديث لحظي من السيرفر بدل ما الصفحة تسأل كل ثانية",
  "en": "Updates arrive live from the server instead of the page asking every second"
 },
 "notify.switch": {
  "ar": "إشعار لما الموبايل يتصل أو يبعت ملف والنافذة مش في المقدمة",
  "en": "Notify when the phone connects or sends a file while the window is behind"
 },
 "set.port": {
  "ar": "المنفذ",
  "en": "Port"
 },
 "set.user": {
  "ar": "مستخدم",
  "en": "User"
 },
 "set.pin": {
  "ar": "PIN",
  "en": "PIN"
 },
 "set.optional": {
  "ar": "اختياري",
  "en": "optional"
 },
 "set.save": {
  "ar": "حفظ الإعدادات",
  "en": "Save settings"
 },
 "ftp.hint": {
  "ar": "من غير مستخدم وPIN، السيرفر مفتوح لأي جهاز على نفس الشبكة. FTP مش مشفّر.",
  "en": "With no user and PIN the server is open to any device on the same network. FTP is not encrypted."
 },
 "phone.ftp.title": {
  "ar": "FTP الموبايل",
  "en": "Phone FTP"
 },
 "phone.pin.ph": {
  "ar": "الرقم اللي في إعدادات التطبيق",
  "en": "the number in the app's settings"
 },
 "phone.ftp.hint": {
  "ar": "بيهم تقدر تسحب ملفات من الموبايل من تبويب الإدارة.",
  "en": "With these you can pull files from the phone in the Admin tab."
 },
 "tab.topology": {
  "ar": "الطوبولوجيا",
  "en": "Topology"
 },
 "topo.title": {
  "ar": "شبكة البيت دلوقتي",
  "en": "The network right now"
 },
 "topo.loading": {
  "ar": "بجيب الشكل...",
  "en": "Drawing..."
 },
 "topo.failed": {
  "ar": "مش قادر أقرا الشكل دلوقتي",
  "en": "Could not read the picture right now"
 },
 "topo.router": {
  "ar": "الراوتر",
  "en": "Router"
 },
 "topo.router.unknown": {
  "ar": "مش معروف",
  "en": "unknown"
 },
 "topo.this": {
  "ar": "اللابتوب ده",
  "en": "this laptop"
 },
 "topo.connected": {
  "ar": "متصل دلوقتي",
  "en": "connected now"
 },
 "topo.online": {
  "ar": "على الشبكة",
  "en": "on the network"
 },
 "topo.offline": {
  "ar": "غير متصل",
  "en": "offline"
 },
 "topo.summary": {
  "ar": "{connected} متصل · {online} على الشبكة · {offline} غير متصل",
  "en": "{connected} connected · {online} on the network · {offline} offline"
 },
 "topo.hint": {
  "ar": "الحالة بتتقرا من مصدر واحد: «متصل» معناها فيه رابط TCP مفتوح دلوقتي، و«على الشبكة» معناها إن الاكتشاف لسه سامعه، وغير كده «غير متصل» حتى لو الجهاز متسجل عندنا.",
  "en": "One rule decides the state: connected means a TCP link is open right now, on the network means discovery still hears it, and anything else is offline even if the device is in our registry."
 },
 "admin.files.loading": {
  "ar": "بجيب القائمة...",
  "en": "Reading the list..."
 },
 "admin.files.empty": {
  "ar": "مفيش ملفات هنا",
  "en": "No files here"
 },
 "admin.files.download": {
  "ar": "نزّل",
  "en": "Download"
 },
 "admin.files.enter": {
  "ar": "افتح",
  "en": "Open"
 },
 "admin.files.up": {
  "ar": "ارجع",
  "en": "Back"
 },
 "admin.files.failed": {
  "ar": "اتأكد إن سيرفر الـFTP في التطبيق شغال، والـPIN مكتوب في الإعدادات.",
  "en": "Check that the FTP server in the app is running and its PIN is in the settings."
 }
};
let lang = "ar";
function t(key, vars) {
  const entry = I18N[key];
  let text = entry ? (entry[lang] || entry.ar || key) : key;
  if (vars) Object.keys(vars).forEach(name => { text = text.replace("{" + name + "}", vars[name]); });
  return text;
}
function applyLang() {
  const dir = lang === "ar" ? "rtl" : "ltr";
  document.documentElement.lang = lang;
  document.documentElement.dir = dir;
  // The device list stays on the right; only what is inside it turns with the text.
  document.querySelectorAll("aside, section, .call-box").forEach(el => { el.dir = dir; });
  document.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-title]").forEach(el => { el.title = t(el.dataset.i18nTitle); });
  document.querySelectorAll("[data-i18n-placeholder]").forEach(el => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll("[data-i18n-ph]").forEach(el => { el.placeholder = t(el.dataset.i18nPh); });
  const button = document.getElementById("langBtn");
  if (button) button.textContent = lang === "ar" ? "English" : "العربية";
  document.querySelectorAll("#langRow button").forEach(item => {
    item.classList.toggle("primary", item.dataset.lang === lang);
  });
  // The arrows point at the pane they move files to, and the panes swap sides
  // when the direction flips, so the arrows flip with them.
  const toLaptop = document.getElementById("toLaptop");
  const toPhone = document.getElementById("toPhone");
  if (toLaptop && toPhone) {
    toLaptop.textContent = dir === "rtl" ? "←" : "→";
    toPhone.textContent = dir === "rtl" ? "→" : "←";
  }
  if (typeof render === "function" && state) render();
}
function setLang(next, save) {
  lang = next === "en" ? "en" : "ar";
  applyLang();
  // The live pill carries a word, so it changes with the language like the rest.
  if (typeof liveBadge === "function") liveBadge();
  if (save) api("/api/settings", {lang: lang}).catch(() => {});
}
let state = null, selected = null, tab = "chat", ftpLoadedFor = null, knownOnline = {};

const SERVER_EN = {
 "سيرفر الـFTP على الموبايل عايز تسجيل دخول: اكتب الـPIN من إعدادات التطبيق في الإعدادات ← FTP الموبايل ← PIN":
   "The phone's FTP needs a login: put its PIN in Settings → Phone FTP → PIN",
 "انقطع الاتصال": "The connection dropped",
 "الجهاز مش موجود على الشبكة": "The phone is not on the network",
 "الجهاز مش موجود على الشبكة دلوقتي": "The phone is not on the network right now",
 "hash": "The file did not hash as promised",
 "hash mismatch": "The file did not hash as promised",
 "انقطع الاتصال بالجهاز": "The link to the phone dropped",
 "الجهاز رفض المكالمة": "The phone declined the call",
 "الطرف التاني قفل": "The other side hung up",
 "المكالمة خلصت": "The call ended",
 "في مكالمة شغالة بالفعل": "A call is already running",
 "مش قادر أبعت طلب المكالمة": "Could not send the call request",
 "مفيش مكالمة جاية أرد عليها": "There is no incoming call to answer",
 "مش قادر أرد على المكالمة": "Could not answer the call",
 "رفضت المكالمة": "You declined the call",
 "SDP فاضي": "The media description came back empty",
 "المكالمة فشلت": "The call failed",
 "انقطع النقل، جرّب تاني وهاي كمّل من مكانه": "The transfer broke; retry and it resumes where it stopped",
 "الموبايل مردّش على المكالمة": "The phone did not answer",
 "محدش رد على المكالمة": "Nobody answered the call",
 "الموبايل مابعتش رد الوسائط، جرّب تاني": "The phone sent no media answer; try again",
 "الصوت مابوصلش، جرّب تاني": "No audio is arriving; try again",
 "فشل": "Failed"};
function serverText(text) {
  if (lang !== "en") return text;
  return SERVER_EN[text] || text;
}
function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text; el.classList.add("show");
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), 2400);
}
function notify(text) {
  toast(text);
  try {
    if (window.Notification && Notification.permission === "granted") new Notification("قريب", {body: text});
  } catch (e) {}
}
function esc(s) { return (s || "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
// A name is drawn the way it was written. The whole name runs left to right (the
// .nm rule), and the Arabic part at its start is one right-to-left unit, so
// «صورة 1.jpg» ends with its extension instead of putting «1» before the word.
// Display only: the name itself is never changed.
const RTL_CHARS = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/;
function nameHtml(name) {
  const s = String(name == null ? "" : name);
  let cut = 0;
  while (cut < s.length && (RTL_CHARS.test(s[cut]) || /\s/.test(s[cut]))) cut++;
  if (!cut || cut === s.length) return esc(s);
  const head = s.slice(0, cut).replace(/\s+$/, "");
  return '<bdi dir="rtl">' + esc(head) + '</bdi>' + esc(s.slice(head.length));
}
function size(n) {
  if (!n) return "0 B";
  const u = ["B","KB","MB","GB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i ? v.toFixed(1) : v) + " " + u[i];
}
function clock(ms) {
  // The language decides the digits too: a chat time of "١٠:٥١ ص" in the English
  // window is the same defect as an Arabic label there.
  const locale = lang === "ar" ? "ar-EG" : "en-GB";
  return new Date(ms || Date.now()).toLocaleTimeString(locale, {hour: "2-digit", minute: "2-digit"});
}
async function api(path, body, isForm) {
  const opts = {method: body ? "POST" : "GET"};
  if (body) opts.body = isForm ? body : JSON.stringify(body);
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
/** One device as the window shows it: what the registry knows, with the live
 *  peer folded in. A phone that is switched off is still a device he can name,
 *  read about or forget, so the list is not limited to what discovery sees. */
function knownDevice(id) {
  const live = (state.peers || []).find(p => p.id === id);
  const known = (state.devices || []).find(d => d.id === id);
  if (!live && !known) return null;
  const row = Object.assign({}, known || {}, live || {});
  row.id = id;
  row.name = (known && known.name) || (live && live.name) || id;
  row.online = !!(live && (live.online || live.connected)) || !!(known && known.online);
  row.connected = !!(live && live.connected);
  row.age_s = (known && known.age_s !== undefined && known.age_s !== null) ? known.age_s
    : (live && live.seen !== undefined ? live.seen : null);
  row.known = !!known;
  row.live = !!live;
  row.trusted = !!(known && known.trusted);
  row.host = row.host || row.ip || "";
  row.fingerprint = (known && known.fingerprint) || "";
  return row;
}
function deviceList() {
  const rows = [];
  const seen = {};
  (state.peers || []).forEach(p => { seen[p.id] = true; rows.push(knownDevice(p.id)); });
  (state.devices || []).forEach(d => { if (!seen[d.id]) rows.push(knownDevice(d.id)); });
  return rows.filter(Boolean).sort((a, b) => (a.online === b.online ? 0 : a.online ? -1 : 1));
}
function renderPeers() {
  const box = document.getElementById("devices");
  const peers = state.peers || [];
  document.getElementById("me").textContent = state.name + " · " + state.id.slice(0, 8);
  peers.forEach(p => {
    const was = knownOnline[p.id];
    if (p.online && was === false) notify(t("notify.online", {name: p.name}));
    knownOnline[p.id] = p.online;
  });
  const rows = deviceList();
  if (!rows.length) {
    box.innerHTML = `<div class="empty">${esc(t("devices.empty"))}</div>`;
    return;
  }
  if (!selected || !rows.some(r => r.id === selected)) selected = rows[0].id;
  box.innerHTML = rows.map(p => `
    <div class="device ${p.id === selected ? "active" : ""}" data-id="${p.id}">
      <span class="dot ${p.online ? "on" : ""}"></span>
      <div class="meta">
        <div class="n">${esc(p.name)}</div>
        <div class="a">${p.connected ? esc(t("admin.connected")) + " · " + esc(p.host || "")
          : (p.online ? esc(p.host || "") : esc(t("devices.lastseen", {ago: agoText(p.age_s)})))}</div>
      </div>
    </div>`).join("");
  box.querySelectorAll(".device").forEach(el => el.onclick = () => {
    selected = el.dataset.id; ftpLoadedFor = null; render();
  });
}
function renderChat() {
  const box = document.getElementById("messages");
  const peer = (state.peers || []).find(p => p.id === selected);
  const hint = document.getElementById("peerHint");
  if (hint) hint.textContent = peer ? (peer.name + (peer.connected ? " · " + t("devices.online") : ""))
      : t("chat.pick.device");
  const items = (state.chats || {})[selected] || [];
  // A message that arrived is shown even when the phone has dropped off the device
  // list since: the chat used to fall back to "pick a device" with the messages
  // sitting right there in the state.
  if (!selected || (!peer && !items.length)) {
    box.innerHTML = `<div class="empty">${esc(t("chat.pick.device"))}</div>`; return;
  }
  if (!items.length) { box.innerHTML = `<div class="empty">${esc(t("chat.empty"))}</div>`; return; }
  box.innerHTML = items.map(m => {
    if (m.kind === "system") return `<div class="bubble system">${esc(m.key ? t(m.key, m.args || {}) : m.text)} · ${clock(m.ts)}</div>`;
    if (m.kind === "file") {
      const extra = m.pending ? t("file.pending") : (m.route ? "· " + esc(m.route) : "");
      const open = (!m.mine && m.path) ? ` <button class="open" data-path="${esc(m.path)}">افتح</button>` : "";
      return `<div class="bubble ${m.mine ? "mine" : ""}">
        <div class="fname">ملف: <span class="nm">${nameHtml(m.name)}</span></div>
        <div class="hint">${size(m.size)} ${extra}</div>${open}<span class="time">${clock(m.ts)}</span></div>`;
    }
    return `<div class="bubble ${m.mine ? "mine" : ""}"><span class="txt" dir="auto">${esc(m.text)}</span><span class="time">${clock(m.ts)}</span></div>`;
  }).join("");
  box.querySelectorAll(".open").forEach(b => b.onclick = async () => {
    try { await api("/api/open", {path: b.dataset.path}); toast(t("toast.opened")); }
    catch (e) { toast(t("toast.open.failed", {error: e.message})); }
  });
  box.scrollTop = box.scrollHeight;
}
function agoText(seconds) {
  if (seconds === null || seconds === undefined) return "-";
  if (seconds <= 1) return t("ago.now");
  if (seconds < 60) return t(Math.round(seconds) === 1 ? "ago.second.one" : "ago.seconds", {n: Math.round(seconds)});
  if (seconds < 3600) return t(Math.round(seconds / 60) === 1 ? "ago.minute.one" : "ago.minutes", {n: Math.round(seconds / 60)});
  if (seconds < 86400) return t(Math.round(seconds / 3600) === 1 ? "ago.hour.one" : "ago.hours", {n: Math.round(seconds / 3600)});
  return t(Math.round(seconds / 86400) === 1 ? "ago.day.one" : "ago.days", {n: Math.round(seconds / 86400)});
}
function timeText(ms) {
  // The clock follows the interface language, not the device locale.
  const locale = lang === "ar" ? "ar-EG" : "en-GB";
  return ms ? new Date(ms).toLocaleTimeString(locale, {hour: "2-digit", minute: "2-digit", second: "2-digit"}) : "-";
}
function dateTimeText(ms) {
  const locale = lang === "ar" ? "ar-EG" : "en-GB";
  return ms ? new Date(ms).toLocaleString(locale, {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}) : "-";
}
function renderAdmin() {
  const peer = knownDevice(selected);
  const sigState = (state.settings && state.settings.sign) || {peers: {}};
  const sigMine = peer ? ((sigState.peers || {})[peer.id] || null) : null;
  const sigOn = !!sigState.require_sig;
  const info = document.getElementById("deviceInfo");
  const nameBox = document.getElementById("deviceName");
  if (nameBox) nameBox.value = peer ? peer.name : "";
  if (!peer) { info.innerHTML = `<tr><td>${esc(t("admin.pick"))}</td><td></td></tr>`; }
  else {
    const ftp = peer.ftp_known ? (peer.ftp_port + " (" + t("admin.ftp.advertised") + ")")
      : (peer.ftp_port + " (" + t("admin.ftp.default") + ")");
    const live = peer.connected
      ? t("admin.connected") + " · " + agoText(peer.last_activity) + " " + t("admin.lastactivity")
      : ((peer.live && peer.online) ? t("admin.online") : t("admin.offline"));
    info.innerHTML = `
      <tr><td>${t("admin.name")}</td><td>${esc(peer.name)}</td></tr>
      <tr><td>${t("admin.id")}</td><td>${esc(peer.id)}</td></tr>
      <tr><td>${t("admin.ip")}</td><td>${esc(peer.host || peer.ip || "-")}</td></tr>
      <tr><td>${t("admin.port")}</td><td>${peer.port || "-"}</td></tr>
      <tr><td>${t("admin.ftp.port")}</td><td>${peer.ftp_port ? esc(ftp) : "-"}</td></tr>
      <tr><td>${t("admin.protocol")}</td><td>${esc(peer.protocol || "QRB1 v1")}</td></tr>
      <tr><td>${t("admin.state")}</td><td><span class="badge ${peer.connected ? "on" : ""}">${esc(live)}</span></td></tr>
      <tr><td>${t("admin.seen")}</td><td>${esc(agoText(peer.seen !== undefined && peer.seen !== null ? peer.seen : peer.age_s))}${peer.seen_at ? " · " + esc(timeText(peer.seen_at)) : ""}</td></tr>
      <tr><td>${t("admin.linked")}</td><td>${peer.connected_at ? dateTimeText(peer.connected_at) : "-"}</td></tr>
      <tr><td>${t("admin.rtt")}</td><td>${peer.rtt_ms ? peer.rtt_ms + " ms" : "-"}</td></tr>
      <tr><td>${t("admin.source")}</td><td>${esc(peer.source === "mdns" ? "mDNS" : peer.source === "beacon" ? t("admin.from.beacon") : peer.source === "connection" ? t("admin.from.link") : "-")}</td></tr>
      <tr><td>${t("admin.first")}</td><td>${dateTimeText(peer.first_seen)}</td></tr>`;
  }
  if (peer) {
    info.innerHTML += `
      <tr><td>${t("admin.fingerprint")}</td><td>${esc(peer.fingerprint || "-")}</td></tr>
      <tr><td>${t("admin.trust")}</td><td><span class="badge ${peer.trusted ? "on" : ""}">${esc(peer.trusted ? t("admin.trust.yes") : t("admin.trust.no"))}</span></td></tr>
      <tr><td>${t("admin.loss")}</td><td>${peer.loss_pct === null || peer.loss_pct === undefined ? "-" : peer.loss_pct + "%" + (peer.loss_exact ? "" : " (~)")}</td></tr>
      <tr><td>${t("admin.app")}</td><td>${esc(peer.app || "-")}</td></tr>
      <tr><td>${t("admin.kind")}</td><td>${esc(peer.kind || "-")}</td></tr>
      <tr><td>${t("admin.tls")}</td><td><span class="badge ${peer.tls ? "on" : ""}">${esc(peer.tls ? t("admin.tls.on") : t("admin.tls.off"))}</span></td></tr>
      <tr><td>${t("admin.sign")}</td><td><span class="badge ${sigMine && sigMine.signed ? "on" : ""}">${esc(sigMine && sigMine.signed ? t("admin.sign.signed") : (sigMine ? t("admin.sign.unsigned") : t("admin.sign.none")))}</span>${sigOn ? " · " + esc(t("admin.sign.required")) : ""}${sigMine && sigMine.why && !sigMine.signed ? " · " + esc(sigMine.why) : ""}</td></tr>
      <tr><td>${t("admin.registry")}</td><td>${peer.known ? t("admin.registry.known") : t("admin.registry.live")}</td></tr>`;
  }
  document.getElementById("disconnect").disabled = !(peer && peer.connected);
  document.getElementById("reconnect").disabled = !(peer && peer.host);
  document.getElementById("deviceSave").disabled = !peer;
  document.getElementById("deviceForget").disabled = !peer;
  const log = (state.log || []).slice().reverse();
  document.getElementById("log").innerHTML = log.length
    ? log.map(item => `<div><span class="t">${clock(item.ts)}</span><span>${esc(item.key ? t(item.key, item.args || {}) : item.text)}</span></div>`).join("")
    : `<div class="empty">${esc(t("log.empty"))}</div>`;
  document.getElementById("pullHint").textContent = peer ? peer.name : "";
}
// Which table key names each state, so every one of them is a literal the
// translation check can see rather than a string built at run time.
const STATE_KEYS = {queued: "transfer.state.queued", running: "transfer.state.running",
                    paused: "transfer.state.paused", done: "transfer.state.done",
                    failed: "transfer.state.failed"};
// The two panes: phone files on one side, this laptop on the other.
let phonePath = "/", localPath = "", phoneEntries = [], localEntries = [];
let phoneSel = new Set(), localSel = new Set(), transferLoaded = false;

async function loadPhonePane(path) {
  if (!selected) { document.getElementById("phonePane").innerHTML =
    `<div class="empty">${esc(t("panes.pick"))}</div>`; return; }
  try {
    const res = await api("/api/files/list", {path: path || ""});
    phonePath = res.path || "/";
    phoneEntries = res.entries || [];
    phoneSel = new Set();
  } catch (e) {
    phoneEntries = [];
    toast(t("toast.list.failed", {error: e.message}));
  }
  renderPhonePane();
}

async function loadLocalPane(path) {
  try {
    const res = await api("/api/local/list", {path: path === undefined ? localPath : path});
    localPath = res.path || "";
    localEntries = res.entries || [];
    localSel = new Set();
  } catch (e) {
    localEntries = [];
    toast(t("toast.list.failed", {error: e.message}));
  }
  renderLocalPane();
}

function paneRow(entry, side) {
  const picked = (side === "phone" ? phoneSel : localSel).has(entry.path);
  const box = entry.dir ? "" : `<input type="checkbox" class="pick" data-side="${side}" data-path="${esc(entry.path)}" data-size="${entry.size || 0}"${picked ? " checked" : ""}>`;
  return `<div class="fileitem" data-side="${side}" data-path="${esc(entry.path)}" data-dir="${entry.dir ? "1" : ""}">
    ${box}<span>${entry.dir ? "▸" : ""}</span><span class="grow nm">${nameHtml(entry.name)}</span>
    <span class="hint mono" dir="ltr">${entry.dir ? "" : humanSize(entry.size)}</span></div>`;
}

function wirePane(box, side) {
  box.querySelectorAll("[data-path]").forEach(row => {
    const path = row.dataset.path, isDir = row.dataset.dir === "1";
    row.onclick = ev => {
      if (ev.target.classList.contains("pick")) {
        const set = side === "phone" ? phoneSel : localSel;
        if (ev.target.checked) set.add(path); else set.delete(path);
        return;
      }
      if (isDir) { side === "phone" ? loadPhonePane(path) : loadLocalPane(path); }
    };
  });
}

function renderPhonePane() {
  const box = document.getElementById("phonePane");
  document.getElementById("phonePath").textContent = phonePath || "/";
  if (!selected) { box.innerHTML = `<div class="empty">${esc(t("panes.pick"))}</div>`; return; }
  if (!phoneEntries.length) { box.innerHTML = `<div class="empty">${esc(t("panes.empty"))}</div>`; return; }
  box.innerHTML = phoneEntries.map(e => paneRow(e, "phone")).join("");
  wirePane(box, "phone");
  document.getElementById("phoneSelHint").textContent = phoneSel.size ? t("panes.selected", {n: phoneSel.size}) : "";
}

function renderLocalPane() {
  const box = document.getElementById("localPane");
  document.getElementById("localPath").textContent = localPath || "~";
  if (!localEntries.length) { box.innerHTML = `<div class="empty">${esc(t("panes.empty"))}</div>`; return; }
  box.innerHTML = localEntries.map(e => paneRow(e, "local")).join("");
  wirePane(box, "local");
  document.getElementById("localSelHint").textContent = localSel.size ? t("panes.selected", {n: localSel.size}) : "";
}

function queueFromPane(side) {
  if (!selected) return toast(t("pick.first"));
  const picked = [...(side === "phone" ? phoneSel : localSel)];
  if (!picked.length) return toast(t("toast.pick.file"));
  picked.forEach(path => {
    const body = side === "phone"
      ? {action: "add", peer: selected, remote: path,
         size: Number((phoneEntries.find(e => e.path === path) || {}).size) || 0}
      : {action: "add", peer: selected, local: path};
    api("/api/transfers", body).catch(e => toast(t("toast.failed", {error: e.message})));
  });
  toast(t("transfer.queued", {n: picked.length}));
  setTimeout(pollTransfers, 400);
}

function renderTransfers() {
  const box = document.getElementById("transferJobs");
  const counts = document.getElementById("transferCounts");
  if (!box) return;
  const jobs = transferState.jobs || [];
  const c = transferState.counts || {};
  if (counts) counts.textContent = t("transfer.counts", {running: c.running || 0, queued: c.queued || 0,
                                                         paused: c.paused || 0, done: c.done || 0,
                                                         failed: c.failed || 0});
  if (!jobs.length) { box.innerHTML = `<div class="empty">${esc(t("transfer.empty"))}</div>`; return; }
  box.innerHTML = jobs.map(job => {
    const percent = job.percent === null || job.percent === undefined ? "" : job.percent + "%";
    const bar = `<span class="bar"><span style="width:${Math.max(0, Math.min(100, job.percent || 0))}%"></span></span>`;
    const speed = job.speed_bps ? core_human(job.speed_bps) + "/s" : "";
    const hash = job.sha256 ? `<code title="${esc(job.sha256)}">${esc(job.sha256.slice(0, 12))}…</code>` : "";
    const buttons = [];
    if (job.state === "running" || job.state === "queued") buttons.push(`<button data-act="pause" data-id="${job.id}">${esc(t("transfer.pause"))}</button>`);
    if (job.state === "paused") buttons.push(`<button data-act="resume" data-id="${job.id}">${esc(t("transfer.resume"))}</button>`);
    if (job.state === "failed") buttons.push(`<button data-act="retry" data-id="${job.id}">${esc(t("transfer.retry"))}</button>`);
    if (job.state !== "running") buttons.push(`<button data-act="remove" data-id="${job.id}">${esc(t("transfer.remove"))}</button>`);
    return `<div class="job ${job.state}" data-id="${job.id}">
      <div class="meta">
        <div class="n">${esc(job.name)} <span class="hint">${esc(job.direction === "in" ? t("transfer.from.phone") : t("transfer.to.phone"))}</span></div>
        <div class="a">${esc(t(STATE_KEYS[job.state] || "transfer.state.queued"))} ${percent} ${esc(speed)} ${hash} ${job.error ? esc("· " + serverText(job.error)) : ""}</div>
      </div>${bar}<div class="acts">${buttons.join("")}</div></div>`;
  }).join("");
  box.querySelectorAll("button[data-act]").forEach(el => el.onclick = async () => {
    try { await api("/api/transfers", {action: el.dataset.act, id: el.dataset.id}); } catch (e) {}
    pollTransfers();
  });
}
function core_human(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return (unit === 0 ? Math.round(value) : value.toFixed(1)) + " " + units[unit];
}
let transferState = {jobs: [], counts: {}};
let secureState = null;
async function pollSecure() {
  if (secureState) return;
  try { secureState = await api("/api/secure"); } catch (e) { return; }
  const badge = document.getElementById("secureBadge");
  const print = document.getElementById("secureFingerprint");
  if (badge) {
    badge.textContent = secureState.available ? t("secure.ready") : t("secure.missing");
    badge.classList.toggle("on", !!secureState.available);
  }
  if (print) print.textContent = secureState.fingerprint || "-";
}
async function pollTransfers() {
  try { transferState = await api("/api/transfers"); } catch (e) { return; }
  renderTransfers();
}
function queueSelectedFiles() {
  const picked = [...document.querySelectorAll("#phoneFiles input:checked")];
  if (!picked.length) return toast(t("toast.pick.file"));
  picked.forEach(el => {
    api("/api/transfers", {action: "add", peer: selected, remote: el.dataset.path,
                            dest: document.getElementById("filesDest").value.trim(),
                            size: Number(el.dataset.size) || 0}).catch(e => toast(t("toast.failed", {error: e.message})));
  });
  toast(t("transfer.queued", {n: picked.length}));
  setTimeout(pollTransfers, 400);
}
function renderFtp() {
  const peer = (state.peers || []).find(p => p.id === selected);
  document.getElementById("ftpPeerHint").textContent = peer ? peer.name : t("pick.first");
  document.getElementById("myFtp").textContent = state.ftp.url || t("ftp.off");
  document.getElementById("myFolder").textContent = state.folder;
  document.getElementById("ftpHint").textContent = t("files.ftp.hint");
  document.getElementById("ftpPill").textContent = state.ftp.on ? ("FTP " + state.ftp.port) : t("ftp.off");
  const s = state.settings;
  document.getElementById("setName").value = s.name;
  document.getElementById("setFtpOn").checked = s.ftp_on;
  document.getElementById("setNotify").checked = s.notify !== false;
  document.getElementById("setRequireSig").checked = !!s.require_sig;
  document.getElementById("setFtpPort").value = s.ftp_port;
  document.getElementById("setFtpUser").value = s.ftp_user || "";
  document.getElementById("setFtpPin").value = s.ftp_pin || "";
  document.getElementById("setPhoneUser").value = s.phone_user || "qareeb";
  document.getElementById("setPhonePin").value = s.phone_pin || "";
  document.getElementById("setFolder").value = s.folder;
}
/* ------------------------------------------------------------------- calls */
let call = {state: "idle", peer: "", name: "", video: false, muted: false, camera: false, error: ""};
let pc = null, localStream = null, signalSeq = 0, pollerOn = false;
let pendingIce = [], pendingSdp = null, micId = "", camId = "";
let acceptedEarly = false;
/* What the call is doing, in one place, so a real call reports itself in the log
   tab instead of leaving a guess behind: which devices are open, which tracks
   arrived, the ICE and connection states, and the counters that show whether
   media is actually moving. Everything here is read back through the log tab and
   through window.qareebCallDiag(). */
let diag = {candOut: 0, candIn: 0, candKinds: {}, remoteAudio: false, remoteVideo: false,
            playing: false, timer: null, lastKey: "", ticks: 0, stats: {}};
function resetDiag() {
  diag = {candOut: 0, candIn: 0, candKinds: {}, remoteAudio: false, remoteVideo: false,
          playing: false, timer: null, lastKey: "", ticks: 0, stats: {}};
}
function trackLine(track, what) {
  if (!track) return what + ": مفيش";
  let settings = {};
  try { settings = track.getSettings() || {}; } catch (e) {}
  return what + ": " + (track.label || settings.deviceId || "?") +
    " · " + track.readyState + (track.enabled ? "" : " · مقفول") +
    (track.muted ? " · مكتوم" : "") +
    (settings.sampleRate ? " · " + settings.sampleRate + "Hz" : "") +
    (settings.width ? " · " + settings.width + "x" + settings.height : "") +
    (settings.frameRate ? "@" + Math.round(settings.frameRate) : "");
}
/** One line naming the microphone and camera that are really open. */
function logDevices() {
  const mic = localStream && localStream.getAudioTracks()[0];
  const cam = localStream && localStream.getVideoTracks()[0];
  logCall("الأجهزة: " + trackLine(mic, "مايك") + " | " + trackLine(cam, "كاميرا"));
}
async function diagLine(force) {
  if (!pc) return;
  let stats;
  try { stats = await pc.getStats(); } catch (e) { return; }
  let inPkts = 0, inBytes = 0, inFrames = 0, outAudio = 0, outVideo = 0, rtt = null;
  stats.forEach(r => {
    if (r.type === "inbound-rtp" && r.kind === "audio") {
      inPkts = r.packetsReceived || 0; inBytes = r.bytesReceived || 0;
    }
    if (r.type === "inbound-rtp" && r.kind === "video") inFrames = r.framesDecoded || 0;
    if (r.type === "outbound-rtp" && r.kind === "audio") outAudio = r.bytesSent || 0;
    if (r.type === "outbound-rtp" && r.kind === "video") outVideo = r.bytesSent || 0;
    if (r.type === "candidate-pair" && r.state === "succeeded" && r.currentRoundTripTime) {
      rtt = Math.round(r.currentRoundTripTime * 1000);
    }
  });
  diag.stats = {inPkts: inPkts, inBytes: inBytes, inFrames: inFrames,
                outAudio: outAudio, outVideo: outVideo, rtt: rtt};
  const remote = document.getElementById("remoteVideo");
  diag.playing = !!(remote && !remote.paused && !remote.ended);
  const speaker = remote ? (diag.playing ? "شغالة" : "واقفة") +
        (remote.muted ? " ومكتومة" : "") + " · مستوى " + Math.round((remote.volume || 0) * 100) + "%"
        : "مفيش عنصر صوت";
  const key = [pc.iceConnectionState, pc.connectionState, diag.remoteAudio, diag.remoteVideo,
               inPkts > 0, inFrames > 0, diag.playing].join("/");
  diag.ticks += 1;
  if (!force && key === diag.lastKey && diag.ticks % 3 !== 0) return;
  diag.lastKey = key;
  logCall("الحالة: ICE " + pc.iceConnectionState + " · الوسائط " + pc.connectionState +
          (rtt !== null ? " · " + rtt + "ms" : "") +
          " · مرشحات " + diag.candOut + " خارج / " + diag.candIn + " داخل" +
          " · صوت داخل " + inPkts + " باكت" + (inBytes ? " (" + inBytes + " بايت)" : "") +
          " · صوت خارج " + outAudio + " بايت" +
          " · فيديو داخل " + inFrames + " فريم · فيديو خارج " + outVideo + " بايت" +
          " · السماعة " + speaker +
          " · " + (diag.remoteAudio ? "وصل صوت" : "مفيش صوت من الطرف التاني") +
          (call.video ? (diag.remoteVideo ? " · وصل فيديو" : " · مفيش فيديو من الطرف التاني") : ""));
}
function startDiag() {
  stopDiag();
  if (!pc) return;
  diag.lastKey = ""; diag.ticks = 0;
  diagLine(true);
  diag.timer = setInterval(() => { diagLine(false).catch(() => {}); }, 3000);
}
function stopDiag() { if (diag.timer) { clearInterval(diag.timer); diag.timer = null; } }
window.qareebCallDiag = () => JSON.stringify({
  state: call.state, video: call.video, muted: call.muted,
  ice: pc ? pc.iceConnectionState : "", conn: pc ? pc.connectionState : "",
  candOut: diag.candOut, candIn: diag.candIn, candKinds: diag.candKinds,
  remoteAudio: diag.remoteAudio, remoteVideo: diag.remoteVideo,
  mic: localStream && localStream.getAudioTracks()[0]
        ? {label: localStream.getAudioTracks()[0].label, ready: localStream.getAudioTracks()[0].readyState,
           enabled: localStream.getAudioTracks()[0].enabled, muted: localStream.getAudioTracks()[0].muted,
           settings: localStream.getAudioTracks()[0].getSettings()} : null,
  cam: localStream && localStream.getVideoTracks()[0]
        ? {label: localStream.getVideoTracks()[0].label, ready: localStream.getVideoTracks()[0].readyState,
           enabled: localStream.getVideoTracks()[0].enabled,
           settings: localStream.getVideoTracks()[0].getSettings()} : null,
  playing: diag.playing,
  speaker: (() => { const r = document.getElementById("remoteVideo");
                    return r ? {paused: r.paused, muted: r.muted, volume: r.volume,
                                hasStream: !!r.srcObject} : null; })(),
  stats: diag.stats
});
let callTicker = null, ringTimer = null, audioCtx = null, connectedAt = 0;
// ICE restart bookkeeping, mirroring the phone's 0.2.12 rules: at most one every
// 4 seconds, at most 4 in a call, and only the side that made the offer restarts
// a link that merely went quiet.
const ICE_RESTART_GAP_MS = 4000, ICE_RESTART_MAX = 4;
let iceRestarts = 0, lastIceRestartAt = 0, remoteUfrag = "";

const sleep = ms => new Promise(r => setTimeout(r, ms));
function peerName(id) { const p = (state.peers || []).find(x => x.id === id); return p ? p.name : ""; }
function callVisible(show) { document.getElementById("callOverlay").classList.toggle("show", show); }

/** Call events go to the window's log tab, so a bad call leaves a trail to read. */
function logCall(text) {
  api("/api/log", {text: "مكالمة: " + text}).catch(() => {});
}
function describeSdp(sdp) {
  const audio = /^m=audio/m.test(sdp || "") ? "صوت" : "";
  const video = /^m=video/m.test(sdp || "") ? "وفيديو" : "";
  return [audio, video].filter(Boolean).join(" و ") || "مفيش وسائط";
}

function callTitle() {
  return (call.name || peerName(call.peer) || t("call.voice.title2")) +
    (call.video ? " · " + t("call.video.title2") : " · " + t("call.voice.title2"));
}
function renderCall() {
  if (!callVisibleNow()) return;
  document.getElementById("callTitle").textContent = callTitle();
  const labels = {outgoing: t("call.ringing"), incoming: t("call.incoming"),
                  connecting: t("call.connecting"), active: t("call.active")};
  document.getElementById("callMsg").textContent = call.error ? serverText(call.error) : (labels[call.state] || "");
  document.getElementById("callVideos").classList.toggle("voice", !call.video);
  // A voice call has no picture to show: the peer's initial instead of a black slab.
  const who = (call.name || peerName(call.peer) || "قريب").trim();
  document.getElementById("callAvatarText").textContent = who.charAt(0);
  document.getElementById("callAvatarHint").textContent =
    call.video ? "مكالمة فيديو" : "مكالمة صوت";
  const controls = document.getElementById("callControls");
  const button = (id, text, cls) => `<button id="${id}" class="${cls || ""}">${text}</button>`;
  if (call.state === "incoming") {
    controls.innerHTML = button("acceptCall", t("call.accept"), "primary") + button("declineCall", t("call.decline"), "danger");
  } else if (call.state === "idle") {
    controls.innerHTML = button("closeCall", t("call.ok"));
  } else {
    controls.innerHTML = button("muteCall", call.muted ? t("call.muted") : t("call.mute"), call.muted ? "on" : "")
      + (call.video ? button("camCall", call.camera ? t("call.cam.on") : t("call.cam.off"), call.camera ? "on" : "") : "")
      + button("endCall", t("call.end"), "danger");
  }
  const devices = document.getElementById("callDevices");
  devices.style.display = (call.state === "incoming" || call.state === "idle") ? "none" : "flex";
  // A voice call has no camera to pick, so do not offer one.
  const camRow = document.getElementById("camSelect");
  if (camRow && camRow.parentElement) camRow.parentElement.style.display = call.video ? "" : "none";
  const wire = (id, fn) => { const el = document.getElementById(id); if (el) el.onclick = fn; };
  wire("acceptCall", () => answerCall());
  wire("declineCall", () => refuseCall());
  wire("endCall", () => hangUp());
  wire("closeCall", () => callVisible(false));
  wire("muteCall", () => toggleMute());
  wire("camCall", () => toggleCamera());
}
function callVisibleNow() { return document.getElementById("callOverlay").classList.contains("show"); }
function setCallState(next, message) {
  call.state = next;
  if (message !== undefined) call.error = message;
  renderCall();
}

async function grabMedia(video) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("المتصفح مش بيدعم المايك والكاميرا");
  }
  try {
    return await openMedia(video);
  } catch (e) {
    // A camera that is busy, unplugged or refused used to end the whole call, so a
    // video call with a broken camera had no sound either. The microphone is what
    // makes a call a call: open it alone and say plainly that the picture is off.
    if (!video) throw e;
    logCall("الكاميرا مش بتفتح (" + (e && e.message) + ") - بحاول صوت بس");
    const stream = await openMedia(false);
    stream.qareebNoCamera = (e && e.message) || "الكاميرا مش بتفتح";
    return stream;
  }
}

async function openMedia(video) {
  const audio = {echoCancellation: true, noiseSuppression: true, autoGainControl: true};
  if (micId) audio.deviceId = {exact: micId};
  const constraints = {audio};
  if (video) {
    // Ask for 720p30 and keep the camera from settling for 20 fps on its own.
    constraints.video = {width: {ideal: 1280, min: 640}, height: {ideal: 720, min: 360},
                         frameRate: {ideal: 30, max: 30}};
    if (camId) constraints.video.deviceId = {exact: camId};
  } else {
    constraints.video = false;
  }
  return navigator.mediaDevices.getUserMedia(constraints);
}

function buildPeer() {
  const conn = new RTCPeerConnection({iceServers: []});
  conn.onicecandidate = e => {
    if (!e.candidate) { logCall("خلصت جمع المرشحات: " + diag.candOut + " مرشح من عندي"); return; }
    const kind = (e.candidate.candidate.split(" typ ")[1] || "?").split(" ")[0];
    diag.candOut += 1; diag.candKinds[kind] = (diag.candKinds[kind] || 0) + 1;
    if (diag.candOut <= 6) logCall("مرشح للطرف التاني: " + kind + " · " + e.candidate.candidate);
    api("/api/call/ice", {mid: e.candidate.sdpMid || "", index: e.candidate.sdpMLineIndex || 0,
                          candidate: e.candidate.candidate})
      .catch(e2 => logCall("المرشح ما اتبعتش: " + (e2 && e2.message)));
  };
  conn.onicecandidateerror = e => {
    if (e && e.errorCode === 701) return;      // no hostname to resolve: not a fault
    logCall("مرشح فشل: " + (e && e.errorText) + " " + (e && e.address) + ":" + (e && e.port));
  };
  conn.ontrack = e => attachRemoteTrack(e);
  conn.oniceconnectionstatechange = () => {
    const st = conn.iceConnectionState;
    if (st === "failed") maybeRestartIce("failed");
    else if (st === "disconnected" && call.state === "active") maybeRestartIce("quiet");
  };
  conn.onconnectionstatechange = () => {
    const now = conn.connectionState;
    logCall("حالة الوسائط بقت " + now + " · ICE " + conn.iceConnectionState);
    if (now === "connected") {
      connectedAt = Date.now();
      // the encoding is live now, which is when Chrome keeps a bitrate cap
      tuneSenders();
      api("/api/call/state", {state: "active"}).catch(() => {});
      setCallState("active", "");
      startTicker();
    } else if (now === "failed") {
      api("/api/call/state", {state: "failed", error: "الوسائط مش قادرة تعدي"}).catch(() => {});
      toast(t("call.media.failed"));
      teardown(false);
    } else if (now === "disconnected" && call.state === "active") {
      document.getElementById("callMsg").textContent = "الإشارة بتقطع...";
      logCall("الرابط اتقطع");
    }
  };
  return conn;
}

/* What the phone's WebRtcCall asks for, mirrored here: 2 Mbit/s of video, 48 kbit/s of
   Opus, full resolution first, and the encoder told what the tracks are for. */
const VIDEO_MAX_BITRATE = 2_000_000;
const AUDIO_MAX_BITRATE = 48_000;

async function tuneSenders() {
  if (!pc) return;
  for (const sender of pc.getSenders()) {
    const kind = sender.track && sender.track.kind;
    if (!kind) continue;
    const params = sender.getParameters();
    if (!params.encodings || !params.encodings.length) params.encodings = [{}];
    if (kind === "video") {
      params.degradationPreference = "maintain-resolution";
      params.encodings[0].maxBitrateBps = VIDEO_MAX_BITRATE;
      params.encodings[0].maxBitrate = VIDEO_MAX_BITRATE;
      params.encodings[0].maxFramerate = 30;
      params.encodings[0].scaleResolutionDownBy = 1;
    } else {
      params.encodings[0].maxBitrateBps = AUDIO_MAX_BITRATE;
      params.encodings[0].maxBitrate = AUDIO_MAX_BITRATE;
    }
    try {
      await sender.setParameters(params);
      const applied = sender.getParameters().encodings[0] || {};
      logCall("ظبطت " + kind + ": " + JSON.stringify({
        max: applied.maxBitrateBps || applied.maxBitrate || 0,
        fps: applied.maxFramerate || 0,
        scale: applied.scaleResolutionDownBy || 1,
        deg: params.degradationPreference || "-"}));
    } catch (e) { logCall("مش قادر أظبط " + kind + ": " + (e && e.message)); }
  }
}

/**
 * The phone's media arriving. A video track switches the overlay to video the moment
 * it lands, even if the call started as voice and the phone only now turned its
 * camera on, and even if it arrives after the call is already connected.
 */
function attachRemoteTrack(e) {
  const track = e && e.track;
  const remote = document.getElementById("remoteVideo");
  if (!remote || !track) return;
  if (track.kind === "video") {
    call.video = true;
    const box = document.getElementById("callVideos");
    if (box) box.classList.remove("voice");
    remote.style.display = "block";
    diag.remoteVideo = true;
    logCall("وصل فيديو من الطرف التاني");
  } else {
    diag.remoteAudio = true;
    logCall("وصل صوت من الطرف التاني");
  }
  remote.srcObject = e.streams && e.streams[0] ? e.streams[0] : new MediaStream([track]);
  // A refused play() is silence with no explanation, which is the worst thing a
  // call can be: say it, and say it again in the state line.
  remote.play().then(() => { diag.playing = true; })
        .catch(err => { diag.playing = false; logCall("الصوت ما اشتغلش: " + (err && err.message)); });
  remote.onloadedmetadata = () => { if (remote.videoWidth) renderCall(); };
  renderCall();
}

function attachLocalMedia() {
  localStream.getTracks().forEach(track => {
    if (track.kind === "video") track.contentHint = "motion";
    if (track.kind === "audio") track.contentHint = "speech";
    pc.addTrack(track, localStream);
  });
  tuneSenders();
  const local = document.getElementById("localVideo");
  local.srcObject = localStream;
  local.muted = true;
  local.play().catch(() => {});
}

async function refreshDevices() {
  let devices = [];
  try { devices = await navigator.mediaDevices.enumerateDevices(); } catch (e) { return; }
  const cams = devices.filter(d => d.kind === "videoinput");
  const mics = devices.filter(d => d.kind === "audioinput");
  const camSel = document.getElementById("camSelect"), micSel = document.getElementById("micSelect");
  camSel.innerHTML = cams.map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || ("كاميرا " + (i + 1)))}</option>`).join("");
  micSel.innerHTML = mics.map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || ("مايك " + (i + 1)))}</option>`).join("");
  const liveCam = localStream && localStream.getVideoTracks()[0];
  const liveMic = localStream && localStream.getAudioTracks()[0];
  if (liveCam) { const id = liveCam.getSettings().deviceId; if (id) { camId = id; camSel.value = id; } }
  if (liveMic) { const id = liveMic.getSettings().deviceId; if (id) { micId = id; micSel.value = id; } }
  camSel.disabled = !call.video || cams.length < 2;
  micSel.disabled = mics.length < 2;
}

async function switchDevice(kind, id) {
  if (!id || !pc || !localStream) return;
  const constraints = kind === "video"
    ? {video: {deviceId: {exact: id}, width: {ideal: 1280}, height: {ideal: 720}}}
    : {audio: {deviceId: {exact: id}, echoCancellation: true, noiseSuppression: true}};
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia(constraints); }
  catch (e) { toast(t("toast.open.device.failed", {error: e.message})); return; }
  const track = kind === "video" ? stream.getVideoTracks()[0] : stream.getAudioTracks()[0];
  if (!track) return;
  const sender = pc.getSenders().find(s => s.track && s.track.kind === track.kind);
  if (sender) await sender.replaceTrack(track);
  const old = kind === "video" ? localStream.getVideoTracks()[0] : localStream.getAudioTracks()[0];
  if (old) { localStream.removeTrack(old); old.stop(); }
  localStream.addTrack(track);
  track.enabled = kind === "video" ? call.camera : !call.muted;
  if (kind === "video") { camId = id; document.getElementById("localVideo").srcObject = localStream; }
  else { micId = id; }
  toast(kind === "video" ? t("call.cam.changed") : t("call.mic.changed"));
}

function startTicker() {
  stopTicker();
  const tick = () => {
    const el = document.getElementById("callTimer");
    if (!el) return;
    const seconds = connectedAt ? Math.floor((Date.now() - connectedAt) / 1000) : 0;
    el.textContent = String(Math.floor(seconds / 60)).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0");
  };
  tick();
  callTicker = setInterval(tick, 1000);
}
function stopTicker() {
  if (callTicker) { clearInterval(callTicker); callTicker = null; }
  const el = document.getElementById("callTimer");
  if (el) el.textContent = "";
}
function startRing() {
  stopRing();
  const beep = () => {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
      osc.type = "sine"; osc.frequency.value = 660; gain.gain.value = 0.06;
      osc.connect(gain); gain.connect(audioCtx.destination);
      osc.start();
      setTimeout(() => { try { osc.stop(); } catch (e) {} }, 320);
    } catch (e) {}
  };
  beep();
  ringTimer = setInterval(beep, 1800);
}
function stopRing() { if (ringTimer) { clearInterval(ringTimer); ringTimer = null; } }

function teardown(tellServer) {
  stopRing(); stopTicker(); stopDiag(); resetDiag();
  if (pc) { try { pc.close(); } catch (e) {} pc = null; }
  if (localStream) { localStream.getTracks().forEach(t => t.stop()); localStream = null; }
  const remote = document.getElementById("remoteVideo");
  const local = document.getElementById("localVideo");
  if (remote) remote.srcObject = null;
  if (local) local.srcObject = null;
  pendingIce = []; pendingSdp = null; connectedAt = 0;
  iceRestarts = 0; lastIceRestartAt = 0; remoteUfrag = "";
  call = {state: "idle", peer: "", name: "", video: false, muted: false, camera: false, error: ""};
  callVisible(false);
  if (tellServer) api("/api/call/end", {}).catch(() => {});
}
function hangUp() { api("/api/call/end", {}).catch(() => {}); teardown(false); }
function refuseCall() { api("/api/call/decline", {}).catch(() => {}); teardown(false); }

async function startCall(video) {
  if (call.state !== "idle") return toast(t("call.busy"));
  if (!selected) return toast(t("pick.first"));
  logCall(video ? "بدأت مكالمة فيديو" : "بدأت مكالمة صوت (من غير كاميرا)");
  call = {state: "outgoing", peer: selected, name: peerName(selected), video: !!video,
          muted: false, camera: !!video, error: ""};
  callVisible(true); renderCall();
  // The media first: the phone answers an invite it can see media for, and an
  // offer built before the tracks exist would be an audio call by accident.
  try { localStream = await grabMedia(!!video); }
  catch (e) {
    teardown(false);
    return toast(t("toast.media.failed", {error: e.message}));
  }
  if (localStream.qareebNoCamera) {
    // A video call whose camera will not open is still a call: audio only, said out loud.
    call.video = false; call.camera = false;
    logCall("المكالمة صوت بس: " + localStream.qareebNoCamera);
    toast(t("toast.media.no.camera", {error: localStream.qareebNoCamera}));
  }
  pc = buildPeer(); attachLocalMedia(); await refreshDevices();
  logDevices();
  try { await api("/api/call/start", {peer: selected, video: !!video}); }
  catch (e) { teardown(false); return toast(t("toast.call.start.failed", {error: e.message})); }
  startPolling();
}

async function answerCall() {
  if (call.state !== "incoming") return;
  stopRing();
  setCallState("connecting", "");
  try { localStream = await grabMedia(call.video); }
  catch (e) {
    api("/api/call/decline", {}).catch(() => {});
    teardown(false);
    return toast(t("toast.media.failed", {error: e.message}));
  }
  pc = buildPeer(); attachLocalMedia(); await refreshDevices();
  try { await api("/api/call/accept", {}); }
  catch (e) { teardown(false); return toast(t("toast.call.accept.failed", {error: e.message})); }
  if (pendingSdp) { const held = pendingSdp; pendingSdp = null; await applyRemote(held); }
  logDevices();
  startDiag();
  startPolling();
}

function toggleMute() {
  call.muted = !call.muted;
  if (localStream) localStream.getAudioTracks().forEach(t => t.enabled = !call.muted);
  api("/api/call/flags", {muted: call.muted}).catch(() => {});
  renderCall();
}
function toggleCamera() {
  call.camera = !call.camera;
  if (localStream) localStream.getVideoTracks().forEach(t => t.enabled = call.camera);
  api("/api/call/flags", {camera: call.camera}).catch(() => {});
  renderCall();
}

function ufragOf(sdp) {
  const match = /a=ice-ufrag:(\S+)/.exec(sdp || "");
  return match ? match[1] : "";
}

/**
 * ICE restart, from this side.
 *
 * A laptop that changes network (Wi-Fi to cable, a new address) has the same
 * problem the phone has, so it follows the same rules: at most one restart
 * every four seconds, at most four in a call, and a link that merely went
 * quiet is only restarted by whoever made the offer, so both sides never
 * restart at once and talk past each other.
 */
async function maybeRestartIce(why) {
  if (!pc || call.state === "idle") return false;
  const reason = why === "network" ? t("call.why.network")
    : why === "quiet" ? t("call.why.quiet") : t("call.why.failed");
  const now = Date.now();
  if (now - lastIceRestartAt < ICE_RESTART_GAP_MS) {
    logCall(t("call.ice.skip.gap", {ms: now - lastIceRestartAt}));
    return false;
  }
  if (iceRestarts >= ICE_RESTART_MAX) {
    logCall(t("call.ice.skip.max"));
    return false;
  }
  const local = pc.localDescription;
  const offerer = !!(local && local.type === "offer");
  if (why !== "failed" && !offerer) {
    logCall(t("call.ice.skip.answerer"));
    return false;
  }
  iceRestarts += 1;
  lastIceRestartAt = now;
  try {
    const offer = await pc.createOffer({iceRestart: true});
    await pc.setLocalDescription(offer);
    await api("/api/call/sdp", {type: "offer", sdp: pc.localDescription.sdp});
    logCall(t("call.ice.restart", {n: iceRestarts, max: ICE_RESTART_MAX, why: reason}));
    return true;
  } catch (e) {
    logCall(t("call.ice.failed", {error: (e && e.message) || ""}));
    return false;
  }
}

// A laptop that moves networks tells us through the browser, not through ICE.
// The ICE state change is the backstop for the times it says nothing.
window.addEventListener("online", () => maybeRestartIce("network"));
if (navigator.connection && navigator.connection.addEventListener) {
  navigator.connection.addEventListener("change", () => maybeRestartIce("network"));
}

async function applyRemote(sig) {
  if (!pc) { pendingSdp = sig; return; }
  const description = {type: sig.kind === "answer" ? "answer" : "offer", sdp: sig.sdp};
  const wasActive = call.state === "active";
  // A new offer in the middle of a call is an ICE restart from the phone: a
  // fresh ufrag and a fresh generation of candidates. It is answered like any
  // other offer, and the call is not dropped over it.
  if (description.type === "offer") {
    const ufrag = ufragOf(sig.sdp);
    if (ufrag && remoteUfrag && ufrag !== remoteUfrag) {
      pendingIce.splice(0);
      logCall(t("call.ice.newgen", {ufrag: ufrag}));
    }
    if (ufrag) remoteUfrag = ufrag;
  }
  try { await pc.setRemoteDescription(description); }
  catch (e) { toast(t("toast.sdp.failed", {error: e.message})); return; }
  for (const candidate of pendingIce.splice(0)) {
    try { await pc.addIceCandidate(candidate); } catch (e) {}
  }
  if (description.type === "answer") {
    logCall("رد الموبايل فيه " + describeSdp(sig.sdp) +
            (call.video && !/^m=video/m.test(sig.sdp) ? " - من غير فيديو" : ""));
  }
  if (description.type === "offer") {
    const answer = await pc.createAnswer();
    await pc.setLocalDescription(answer);
    await api("/api/call/sdp", {type: "answer", sdp: pc.localDescription.sdp});
    logCall(wasActive ? t("call.ice.answer", {ufrag: remoteUfrag || "-"}) : t("call.answer.sent"));
  }
  await tuneSenders();
  // Answering a restart does not turn a working call back into "connecting", and
  // neither does an answer that lands after the media already connected: the state
  // only moves forward from "outgoing", never back from "active".
  if (!wasActive && call.state === "outgoing") setCallState("connecting", "");
}

/** Our side of the call: build the offer, send it, and say what it contains. */
async function sendOffer() {
  if (!pc) return;
  try {
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await api("/api/call/sdp", {type: "offer", sdp: pc.localDescription.sdp});
    logCall("بعت العرض (offer) · " + describeSdp(pc.localDescription.sdp));
    await tuneSenders();
    setCallState("connecting", "");
    startDiag();
  } catch (e) { toast(t("toast.offer.failed", {error: e.message})); logCall("فشل العرض: " + e.message); }
}

async function handleSignal(sig) {
  if (sig.type === "invite") {
    if (call.state !== "idle") return;
    call = {state: "incoming", peer: sig.peer, name: sig.name || peerName(sig.peer), video: !!sig.video,
            muted: false, camera: !!sig.video, error: ""};
    callVisible(true); renderCall(); startRing();
    notify(t(sig.video ? "notify.call.in.video" : "notify.call.in.voice", {name: call.name || t("notify.device")}));
    return;
  }
  if (sig.type === "accepted") {
    if (call.state !== "outgoing") return;
    if (!pc) {
      // The phone answered while the camera was still opening. Its accept is not
      // lost: the offer goes out as soon as there is something to send.
      acceptedEarly = true;
      logCall("الموبايل رد قبل ما الوسائط تجهز - هستنى لحد ما تجهز وأبعت العرض");
      return;
    }
    await sendOffer();
    return;
  }
  if (sig.type === "sdp") { pendingSdp = sig; if (pc) { const held = pendingSdp; pendingSdp = null; await applyRemote(held); } return; }
  if (sig.type === "ice") {
    diag.candIn += 1;
    if (diag.candIn <= 6) logCall("مرشح من الموبايل: " + (sig.candidate || ""));
    const candidate = {candidate: sig.candidate, sdpMid: sig.mid || null, sdpMLineIndex: sig.index || 0};
    if (!pc || !pc.remoteDescription) { pendingIce.push(candidate); return; }
    try { await pc.addIceCandidate(candidate); } catch (e) {}
    return;
  }
  if (sig.type === "declined") { teardown(false); toast(t("call.peer.declined")); return; }
  if (sig.type === "ended") { teardown(false); toast(sig.reason ? serverText(sig.reason) : t("call.finished")); return; }
  if (sig.type === "retry-offer") {
    if (!pc || call.state !== "connecting") return;
    const local = pc.localDescription;
    if (local && local.type === "offer") {
      try {
        await api("/api/call/sdp", {type: "offer", sdp: local.sdp});
        logCall("عدت إرسال العرض (offer) تاني");
      } catch (e) {}
    }
    return;
  }
  if (sig.type === "failed") {
    const who = call.name || peerName(call.peer);
    const wasVideo = !!call.video;
    teardown(false);
    call = {state: "idle", peer: "", name: who, video: wasVideo, muted: false,
            camera: false, error: sig.reason || "المكالمة وقفت"};
    callVisible(true); renderCall();
    logCall("المكالمة وقفت: " + (sig.reason || ""));
    return;
  }
}

async function pollSignals() {
  while (pollerOn) {
    let data;
    try { data = await api("/api/call/signals?since=" + signalSeq + "&timeout=12"); }
    catch (e) { await sleep(1500); continue; }
    signalSeq = data.seq || signalSeq;
    for (const sig of (data.signals || [])) {
      try { await handleSignal(sig); } catch (e) {}
    }
  }
}
function startPolling() { if (pollerOn) return; pollerOn = true; pollSignals(); }

/* ------------------------------------------------------------------- theme */
const ACCENTS = [["teal", "#0B6B5B", "#6FD3BC", "أخضر مزرق"], ["blue", "#1B5E9E", "#8FC2FF", "أزرق"],
                 ["purple", "#6236A8", "#CDB6FF", "بنفسجي"], ["amber", "#8A5A00", "#F2C069", "عنبري"],
                 ["rose", "#8C2F49", "#FFB1C4", "وردي"]];

function settingsOf() { return (state && state.settings) || {}; }
function resolveMode() {
  const mode = settingsOf().mode || "dark";
  if (mode !== "system") return mode;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
let lastSky = "";
function applyTheme() {
  const mode = resolveMode();
  document.documentElement.dataset.mode = mode;
  document.documentElement.dataset.accent = settingsOf().accent || "teal";
  const key = mode + ":" + window.innerWidth + "x" + window.innerHeight;
  if (key !== lastSky) { lastSky = key; paintSky(mode); }
  document.querySelectorAll("#modeRow button").forEach(b =>
    b.classList.toggle("primary", b.dataset.mode === (settingsOf().mode || "dark")));
  const row = document.getElementById("accentRow");
  if (row) {
    row.innerHTML = ACCENTS.map(([key, light, dark, label]) =>
      '<button class="swatch" data-accent="' + key + '" title="' + label + '" style="width:34px;height:34px;' +
      'border-radius:50%;padding:0;background:' + (mode === "light" ? light : dark) + ';' +
      (key === (settingsOf().accent || "teal") ? "outline:2px solid var(--text);outline-offset:2px;" : "") +
      '"></button>').join("");
    row.querySelectorAll("[data-accent]").forEach(b => b.onclick = () => saveTheme({accent: b.dataset.accent}));
  }
}

/** The app's still night sky: one scatter, painted once, never animated. */
function paintSky(mode) {
  const canvas = document.getElementById("sky");
  if (!canvas) return;
  if (mode !== "space") { canvas.style.display = "none"; return; }
  canvas.style.display = "block";
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.floor(window.innerWidth * dpr), h = Math.floor(window.innerHeight * dpr);
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "#03050A"); grad.addColorStop(.55, "#060A12"); grad.addColorStop(1, "#020306");
  ctx.fillStyle = grad; ctx.fillRect(0, 0, w, h);
  let seed = 7;
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const count = Math.round(Math.min(260, Math.max(60, (w * h / 5200) * 0.55)));
  for (let i = 0; i < count; i++) {
    const x = rnd() * w, y = rnd() * h, r = (0.6 + rnd() * 1.5) * dpr;
    ctx.beginPath(); ctx.arc(x, y, r, 0, 7);
    ctx.fillStyle = "rgba(235,242,255," + (0.35 + rnd() * 0.65).toFixed(2) + ")"; ctx.fill();
  }
  for (let i = 0; i < Math.max(3, Math.round(count / 12)); i++) {
    const x = rnd() * w, y = rnd() * h;
    ctx.beginPath(); ctx.arc(x, y, 2.1 * dpr, 0, 7); ctx.fillStyle = "rgba(255,255,255,.92)"; ctx.fill();
    ctx.beginPath(); ctx.arc(x, y, 4.5 * dpr, 0, 7); ctx.fillStyle = "rgba(200,230,255,.22)"; ctx.fill();
  }
}

async function saveTheme(patch) {
  try {
    await api("/api/settings", patch);
    refresh();
  } catch (e) { toast(t("toast.theme.failed", {error: e.message})); }
}

/* ------------------------------------------------------- files off the phone */
let filesPath = "", filesEntries = [], filesSel = new Set(), filesLoadedFor = null;
// The destination he picked or typed. Every render used to write the saved folder
// back into the box, so a folder chosen from the picker silently reverted before he
// could press pull - and the files landed in the old folder instead.
let filesDestTouched = false;
let dirPath = "", dirDirs = [];

function humanSize(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i ? v.toFixed(1) : v) + " " + u[i];
}
function filesJoin(base, name) { return (base ? base.replace(/\/+$/, "") + "/" : "") + name; }

function renderFiles() {
  const f = (state && state.files) || {};
  const trust = f.trust || {};
  const badge = document.getElementById("trustBadge");
  const hint = document.getElementById("trustHint");
  const btn = document.getElementById("trustBtn");
  btn.disabled = false;
  const phoneName = trust.name || t("trust.laptop");
  if (!f.wired) {
    badge.textContent = t("trust.newphone");
    badge.className = "badge";
    hint.textContent = t("trust.nowire");
    btn.textContent = t("trust.button");
    btn.disabled = true;
  } else if (trust.trusted) {
    badge.textContent = t("trust.trusted");
    badge.className = "badge on";
    hint.textContent = (trust.name ? trust.name + " · " : "") + (trust.fingerprint || "") + (f.demo ? " · " + t("trust.demo") : "");
    btn.textContent = t("trust.revoke");
  } else if (trust.pending) {
    badge.textContent = t("trust.waiting");
    badge.className = "badge";
    hint.textContent = t("trust.ask.phone", {name: phoneName, fingerprint: trust.fingerprint || ""});
    btn.textContent = t("trust.waiting.short");
    btn.disabled = true;
  } else {
    badge.textContent = t("trust.none");
    badge.className = "badge";
    hint.textContent = t("trust.ask.once", {name: phoneName});
    btn.textContent = t("trust.button");
  }

  const list = document.getElementById("phoneFiles");
  if (!f.wired) {
    list.innerHTML = '<div class="empty">' + esc(t("files.nolist")) + '</div>';
  } else if (!filesEntries.length) {
    list.innerHTML = '<div class="empty">' + esc(t("files.empty")) + '</div>';
  } else {
    list.innerHTML = filesEntries.map(e => {
      const full = filesJoin(filesPath, e.name);
      // Text markers, not emoji: an emoji font is not on every Linux install and a
      // missing one draws an empty box in front of every file.
      const icon = e.dir ? "▸" : "";
      const left = e.dir
        ? '<span class="badge">' + esc(t("files.folder")) + '</span>'
        : '<span class="hint mono" dir="ltr">' + humanSize(e.size) + '</span>';
      const box = e.dir ? "" : '<input type="checkbox" class="pick" data-path="' + esc(full) + '" data-size="' + (e.size || 0) + '"' +
        (filesSel.has(full) ? " checked" : "") + '>';
      return '<div class="fileitem" data-entry="' + esc(full) + '" data-dir="' + (e.dir ? "1" : "") + '">' +
        box + '<span>' + icon + '</span><span class="grow nm">' + nameHtml(e.name) + '</span>' + left + '</div>';
    }).join("");
    list.querySelectorAll("[data-entry]").forEach(row => {
      const full = row.dataset.entry;
      const isDir = row.dataset.dir === "1";
      row.onclick = ev => {
        if (ev.target.classList.contains("pick")) return;
        if (isDir) loadFiles(full);
        else {
          const box = row.querySelector(".pick");
          box.checked = !box.checked;
          if (box.checked) filesSel.add(full); else filesSel.delete(full);
          renderFiles();
        }
      };
    });
    list.querySelectorAll(".pick").forEach(box => box.onchange = () => {
      if (box.checked) filesSel.add(box.dataset.path); else filesSel.delete(box.dataset.path);
      renderFiles();
    });
  }
  document.getElementById("filesPath").textContent = "/" + (filesPath || "");
  document.getElementById("filesUp").disabled = !filesPath;
  const picked = filesEntries.filter(e => !e.dir && filesSel.has(filesJoin(filesPath, e.name)));
  const bytes = picked.reduce((sum, e) => sum + (e.size || 0), 0);
  // The count and the size are separate pieces: the size is one left-to-right
  // unit, so «14 B» never gets split around an Arabic word by the bidi ordering.
  document.getElementById("filesPickedText").textContent = picked.length
    ? t("files.picked", {n: picked.length}) : t("files.pick.hint");
  document.getElementById("filesPickedSize").textContent = picked.length ? "· " + humanSize(bytes) : "";
  document.getElementById("filesPull").disabled = !f.wired || !picked.length || !(trust.trusted);
  const all = filesEntries.filter(e => !e.dir);
  const allBox = document.getElementById("filesAll");
  allBox.checked = all.length > 0 && all.every(e => filesSel.has(filesJoin(filesPath, e.name)));
  allBox.disabled = !f.wired || !all.length;

  const dest = document.getElementById("filesDest");
  if (!filesDestTouched && f.dest) dest.value = f.dest;

  const transfers = f.transfers || [];
  const box = document.getElementById("transfers");
  box.innerHTML = transfers.length ? transfers.slice().reverse().map(tr => {
    const pct = tr.size ? Math.min(100, Math.round(tr.received * 100 / tr.size)) : (tr.state === "done" ? 100 : 0);
    const stateText = t.state === "done" ? t("files.state.done")
      : t.state === "failed" ? t("files.state.failed", {error: t.error || ""}) : (pct + "%");
    return '<div><span class="t">' + (tr.state === "done" ? "✓" : tr.state === "failed" ? "✕" : "↓") + '</span>' +
      '<span class="grow nm">' + nameHtml(tr.name) + '</span><span class="t">' + humanSize(tr.received) + ' / ' +
      humanSize(tr.size) + ' · ' + esc(stateText) + '</span></div>';
  }).join("") : '<div class="empty">لسه مفيش ملفات نزلت</div>';
}

async function loadFiles(path) {
  try {
    const res = await api("/api/files/list", {path: path || ""});
    filesPath = res.path || "";
    filesEntries = res.entries || [];
    filesSel = new Set();
    filesLoadedFor = selected;
    renderFiles();
  } catch (e) {
    filesEntries = [];
    filesPath = path || "";
    renderFiles();
    toast(t("toast.list.failed", {error: e.message}));
  }
}

async function pullFiles() {
  const paths = filesEntries.filter(e => !e.dir && filesSel.has(filesJoin(filesPath, e.name)))
    .map(e => filesJoin(filesPath, e.name));
  if (!paths.length) return toast(t("toast.pick.file"));
  const dest = document.getElementById("filesDest").value.trim();
  const btn = document.getElementById("filesPull");
  btn.disabled = true;
  try {
    const res = await api("/api/files/pull", {paths, dest});
    toast(t("toast.pulling", {count: res.count, dest: res.dest}));
    filesSel = new Set();
    // The server keeps the folder that was just used, so the box and the server
    // agree again and the next render may follow it.
    if (res.dest) document.getElementById("filesDest").value = res.dest;
    filesDestTouched = false;
    refresh();
  } catch (e) { toast(t("toast.pull.failed", {error: e.message})); }
  btn.disabled = false;
}

async function loadDirs(path) {
  try {
    const res = await api("/api/files/dirs", {path: path || ""});
    dirPath = res.path;
    dirDirs = res.dirs || [];
    document.getElementById("dirPath").textContent = dirPath;
    document.getElementById("dirList").innerHTML = dirDirs.length
      ? dirDirs.map(d => '<div class="fileitem" data-dir="' + esc(d.path) + '"><span>▸</span><span class="grow nm">' +
          nameHtml(d.name) + '</span></div>').join("")
      : '<div class="empty">' + esc(t("files.dirs.empty")) + '</div>';
    document.getElementById("dirList").querySelectorAll("[data-dir]").forEach(row =>
      row.onclick = () => loadDirs(row.dataset.dir));
    document.getElementById("dirUp").onclick = () => { if (res.parent) loadDirs(res.parent); };
    document.getElementById("dirUse").onclick = () => {
      document.getElementById("filesDest").value = dirPath;
      filesDestTouched = true;
      document.getElementById("dirPicker").style.display = "none";
      toast(t("toast.dest.set", {path: dirPath}));
    };
  } catch (e) { toast(t("toast.folder.failed", {error: e.message})); }
}

async function trustAction() {
  const f = (state && state.files) || {};
  const trust = f.trust || {};
  const action = trust.trusted ? "revoke" : "request";
  try {
    await api("/api/files/trust", {action});
    toast(action === "revoke" ? t("toast.trust.revoked") : t("toast.trust.ask"));
    refresh();
    // The approval happens on the phone a moment later. While the live stream is
    // up the whole state refreshes every 8 seconds, so without this the button
    // would keep saying "not trusted" long after it was - which reads as broken.
    if (action === "request") {
      for (let i = 0; i < 8; i++) {
        await new Promise(done => setTimeout(done, 900));
        await refresh();
        const trust = (state && state.files && state.files.trust) || {};
        if (trust.trusted) break;
      }
    }
  } catch (e) { toast(t("toast.failed", {error: e.message})); }
}

function render() {
  if (!state) return;
  // During a call the page keeps its hands off the DOM: rebuilding the lists and
  // repainting the sky every 1.2 s costs frames exactly when the encoder needs them.
  if (call.state === "idle") {
    renderPeers(); renderChat(); renderFtp(); renderAdmin(); renderFiles(); renderTransfers();
  }
  applyTheme();
  if (tab === "transfer" && !transferLoaded) {
    transferLoaded = true;
    loadLocalPane(localPath);
    if (selected) loadPhonePane(phonePath);
  }
  if (tab === "settings") pollSecure();
  if (tab === "topology" && !topoLoaded) { topoLoaded = true; loadTopology(); }
  if (tab === "transfer") pollTransfers();
  if (tab === "admin" && selected && ftpLoadedFor !== selected) {
    ftpLoadedFor = selected;
    loadFtpFiles();
  }
  if (tab === "files" && state.files && state.files.wired && filesLoadedFor !== "auto") {
    filesLoadedFor = "auto";
    loadFiles(filesPath);
  }
}
let langApplied = false;
async function refresh() {
  try {
    state = await api("/api/state");
    if (!langApplied) {
      langApplied = true;
      setLang((state.settings && state.settings.lang) || "ar", false);
    }
    render();
    onCallSnapshot(state.call);
  } catch (e) {}
}
// One place decides what a call snapshot means, whichever way it arrived: the
// slow poll or a live event. Two copies would drift, and the one that drifts is
// the one that forgets to ring.
function onCallSnapshot(server) {
  server = server || {};
  if (server.state === "incoming" && call.state === "idle") {
    call = {state: "incoming", peer: server.peer, name: server.name, video: !!server.video,
            muted: false, camera: !!server.video, error: ""};
    callVisible(true); renderCall(); startRing();
    notify(t(server.video ? "notify.call.in.video" : "notify.call.in.voice", {name: server.name || t("notify.device")}));
  } else if (server.state === "idle" && call.state !== "idle" && !pc) {
    teardown(false);
  }
}
async function sendText() {
  const input = document.getElementById("text");
  const text = input.value.trim();
  if (!selected) { toast(t("pick.first")); return; }
  if (!text) return;
  input.value = "";
  try { await api("/api/send", {peer: selected, text}); refresh(); }
  catch (e) { toast(t("toast.send.failed", {error: e.message})); }
}
async function uploadFiles(files, endpoint) {
  if (!selected) { toast(t("pick.first")); return; }
  for (const file of files) {
    const form = new FormData(); form.append("file", file);
    toast(t("toast.sending", {file: file.name}));
    try {
      const res = await api(endpoint + "?peer=" + encodeURIComponent(selected), form, true);
      toast(t("toast.sent", {file: file.name, route: res.route ? t("toast.sent.via", {route: res.route}) : ""}));
    } catch (e) { toast(t("toast.send.file.failed", {file: file.name, error: e.message})); }
  }
  refresh();
}
// The phone's FTP now serves the folders its owner shared, so the top level is
// folders. A list of names with a download button beside each one would offer to
// download a folder and leave everything inside it unreachable, so a folder is a
// way in and a file is a download, and ".." goes back up.
let ftpPath = "";
async function loadFtpFiles(path) {
  const box = document.getElementById("ftpFiles");
  if (!selected) { box.innerHTML = `<div class="empty">${esc(t("pick.first"))}</div>`; return; }
  ftpLoadedFor = selected;
  if (path !== undefined) ftpPath = path || "";
  box.innerHTML = `<div class="empty">${esc(t("admin.files.loading"))}</div>`;
  let res;
  try { res = await api("/api/ftp/list", {peer: selected, path: ftpPath}); }
  catch (e) {
    box.innerHTML = '<div class="empty">' + esc(e.message) + '<br>' + esc(t("admin.files.failed")) + '</div>';
    return;
  }
  const files = res.files || [];
  const rows = [];
  if (ftpPath) {
    const up = ftpPath.split("/").slice(0, -1).join("/");
    rows.push(`<div class="fileitem" data-up="${esc(up)}"><span class="grow">..</span>
      <button class="up">${esc(t("admin.files.up"))}</button></div>`);
  }
  files.forEach(f => {
    // A folder is marked with a triangle, not an emoji: the emoji font is not on
    // every Linux install and a missing one draws an empty box instead.
    const size = f.dir ? "" : `<span class="hint">${core_human(f.size || 0)}</span>`;
    const action = f.dir
      ? `<button class="open">${esc(t("admin.files.enter"))}</button>`
      : `<button class="dl">${esc(t("admin.files.download"))}</button>`;
    rows.push(`<div class="fileitem" data-path="${esc(f.path || f.name)}" data-dir="${f.dir ? "1" : ""}">
      <span class="grow"><span class="nm">${f.dir ? "▸ " : ""}${nameHtml(f.name)}</span> ${size}</span>${action}</div>`);
  });
  box.innerHTML = rows.length ? rows.join("")
    : `<div class="empty">${esc(t("admin.files.empty"))}</div>`;
  box.querySelectorAll(".fileitem").forEach(row => {
    if (row.dataset.up !== undefined) {
      const up = row.querySelector(".up");
      if (up) up.onclick = () => loadFtpFiles(row.dataset.up);
      return;
    }
    const open = row.querySelector(".open"), dl = row.querySelector(".dl");
    if (open) open.onclick = () => loadFtpFiles(row.dataset.path);
    if (dl) dl.onclick = async () => {
      dl.disabled = true;
      try {
        const r = await api("/api/ftp/get", {peer: selected, path: row.dataset.path});
        toast(t("toast.downloaded.one", {file: r.name}));
      } catch (e) { toast(t("toast.download.failed", {error: e.message})); }
      dl.disabled = false;
    };
  });
}
async function pullAll() {
  if (!selected) { toast(t("pick.first")); return; }
  const button = document.getElementById("pullAll");
  button.disabled = true;
  toast(t("toast.pulling.all"));
  try {
    const res = await api("/api/ftp/pullall", {peer: selected, path: ftpPath});
    toast(t("toast.pulled.count", {count: res.count}));
  } catch (e) { toast(t("toast.pull.failed", {error: e.message})); }
  button.disabled = false;
  refresh();
}
async function saveSettings() {
  const payload = {
    name: document.getElementById("setName").value,
    ftp_on: document.getElementById("setFtpOn").checked,
    notify: document.getElementById("setNotify").checked,
    require_sig: document.getElementById("setRequireSig").checked,
    ftp_port: parseInt(document.getElementById("setFtpPort").value || "2221", 10),
    ftp_user: document.getElementById("setFtpUser").value,
    ftp_pin: document.getElementById("setFtpPin").value,
    phone_user: document.getElementById("setPhoneUser").value,
    phone_pin: document.getElementById("setPhonePin").value,
    folder: document.getElementById("setFolder").value
  };
  try {
    await api("/api/settings", payload);
    document.getElementById("saveHint").textContent = "اتحفظ";
    refresh();
  } catch (e) { toast(t("toast.save.failed", {error: e.message})); }
}
document.querySelectorAll(".tab").forEach(el => el.onclick = () => {
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
  el.classList.add("active");
  tab = el.dataset.tab;
  document.getElementById("panel-" + tab).classList.add("active");
  if (tab === "admin") loadFtpFiles("");
  if (tab === "net") { loadNet(); loadWifi(); startWifiTicker(); }
  if (tab === "topology") loadTopology();
  if (tab === "files" && state && state.files && state.files.wired) { filesLoadedFor = "auto"; loadFiles(filesPath); }
});
/* --------------------------------------------------------------- topology */
/* The laptop in the middle, the router above it, the devices below on a grid,
   and one line each coloured by the state the server worked out. Nothing here
   decides a state: it draws `state` exactly as /api/topology reports it, so a
   device that was seen an hour ago is drawn grey, never green. */
let topoState = null, topoLoaded = false;
const TOPO_COLORS = {connected: "#35d6a4", online: "#f0b429", offline: "#6b7280"};
// The key for each state written out, so the translation check can see every
// one of them instead of meeting a string built at run time.
const TOPO_KEYS = {connected: "topo.connected", online: "topo.online", offline: "topo.offline"};

async function loadTopology() {
  try { topoState = await api("/api/topology"); } catch (e) { topoState = null; }
  renderTopology();
}
function topoShort(text, limit) {
  const value = String(text || "");
  return value.length > limit ? value.slice(0, limit - 1) + "…" : value;
}
function renderTopology() {
  const box = document.getElementById("topoBox");
  if (!box) return;
  if (!topoState) {
    box.innerHTML = `<div class="empty">${esc(t("topo.failed"))}</div>`;
    const summary = document.getElementById("topoSummary");
    if (summary) summary.textContent = "-";
    return;
  }
  const nodes = topoState.nodes || [];
  const me = topoState.self || {};
  const gw = topoState.gateway || {};
  const counts = topoState.counts || {};
  const cols = Math.min(4, Math.max(1, nodes.length));
  const cellW = 176, cellH = 96, boxW = 180, boxH = 58;
  const width = Math.max(560, cols * cellW + 40);
  const rows = Math.ceil(nodes.length / cols);
  const top = 24, routerY = top, laptopY = routerY + 120;
  const gridTop = laptopY + 110;
  const height = gridTop + rows * cellH + 30;
  const midX = width / 2;
  const parts = [];

  // the router: the default gateway, or a dashed box that says we do not know
  const routerLabel = gw.known ? (gw.ip || "") : t("topo.router.unknown");
  const routerNote = gw.known
    ? [gw.ssid, gw.interface].filter(Boolean).join(" · ")
    : (gw.error || "");
  parts.push(`<line x1="${midX}" y1="${routerY + 62}" x2="${midX}" y2="${laptopY - 4}"
      stroke="${gw.known ? "#4b5563" : "#374151"}" stroke-width="2"
      ${gw.known ? "" : 'stroke-dasharray="6 6"'} />`);
  parts.push(`<g>
    <rect x="${midX - 100}" y="${routerY}" width="200" height="62" rx="12"
      fill="rgba(255,255,255,.03)" stroke="${gw.known ? "#4b5563" : "#374151"}"
      ${gw.known ? "" : 'stroke-dasharray="6 6"'} />
    <text x="${midX}" y="${routerY + 26}" text-anchor="middle" fill="#e6edf3" font-size="13">${esc(t("topo.router"))}</text>
    <text x="${midX}" y="${routerY + 46}" text-anchor="middle" fill="#9aa4b2" font-size="11.5">${esc(topoShort(routerLabel, 30))}</text>
    ${routerNote ? `<text x="${midX}" y="${routerY + 58}" text-anchor="middle" fill="#6b7280" font-size="10.5">${esc(topoShort(routerNote, 34))}</text>` : ""}
  </g>`);

  // this laptop
  parts.push(`<g>
    <rect x="${midX - 110}" y="${laptopY - 4}" width="220" height="62" rx="12"
      fill="rgba(53,214,164,.10)" stroke="#35d6a4" stroke-width="1.5" />
    <text x="${midX}" y="${laptopY + 22}" text-anchor="middle" fill="#e6edf3" font-size="13.5">${esc(topoShort(me.name || t("topo.this"), 24))}</text>
    <text x="${midX}" y="${laptopY + 42}" text-anchor="middle" fill="#9aa4b2" font-size="11.5">${esc(t("topo.this"))}${me.ip ? " · " + esc(me.ip) : ""}</text>
  </g>`);

  // the devices
  nodes.forEach((node, index) => {
    const col = index % cols, row = Math.floor(index / cols);
    const x = 20 + col * cellW + (cellW - boxW) / 2;
    const y = gridTop + row * cellH;
    const colour = TOPO_COLORS[node.state] || TOPO_COLORS.offline;
    const dash = node.state === "offline" ? 'stroke-dasharray="5 5"' : "";
    parts.push(`<line x1="${midX}" y1="${laptopY + 60}" x2="${x + boxW / 2}" y2="${y}"
      stroke="${colour}" stroke-width="${node.state === "connected" ? 2 : 1.4}"
      opacity="${node.state === "offline" ? 0.5 : 0.9}" ${dash} />`);
    parts.push(`<g>
      <rect x="${x}" y="${y}" width="${boxW}" height="${boxH}" rx="10"
        fill="rgba(255,255,255,.03)" stroke="${colour}" stroke-width="1.2"
        opacity="${node.state === "offline" ? 0.7 : 1}" />
      <circle cx="${x + 13}" cy="${y + 18}" r="4.5" fill="${colour}" />
      <text x="${x + 24}" y="${y + 22}" fill="#e6edf3" font-size="12">${esc(topoShort(node.name, 16))}</text>
      <text x="${x + 12}" y="${y + 40}" fill="#9aa4b2" font-size="10.5">${esc(node.ip || "-")}</text>
      <text x="${x + 12}" y="${y + 53}" fill="${colour}" font-size="10.5">${esc(t(TOPO_KEYS[node.state] || TOPO_KEYS.offline))}</text>
      ${node.state === "connected" && node.rtt_ms ? `<text x="${x + boxW - 12}" y="${y + 53}" fill="${colour}" font-size="10.5" text-anchor="end" direction="ltr">${node.rtt_ms} ms</text>` : ""}
    </g>`);
  });

  box.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMin meet"
      xmlns="http://www.w3.org/2000/svg">${parts.join("")}</svg>`;
  const summary = document.getElementById("topoSummary");
  if (summary) {
    summary.textContent = t("topo.summary", {connected: counts.connected || 0,
                                             online: counts.online || 0,
                                             offline: counts.offline || 0});
  }
}

/* ---------------------------------------------------------------- network */
let netData = null;
const NET_ROWS = [
  ["interface", "الواجهة", "Interface"], ["interface_status", "حالة الواجهة", "Interface state"],
  ["network_type", "نوع الشبكة", "Network type"], ["ipv4", "IPv4", "IPv4"],
  ["subnet", "الشبكة الفرعية", "Subnet"], ["ipv6", "IPv6", "IPv6"], ["mac", "MAC", "MAC"],
  ["gateway", "البوابة", "Gateway"], ["default_route", "المسار الافتراضي", "Default route"],
  ["dns", "سيرفرات DNS", "DNS servers"], ["ssid", "اسم الشبكة SSID", "SSID"],
  ["bssid", "BSSID", "BSSID"], ["rssi_dbm", "الإشارة dBm", "Signal dBm"],
  ["frequency_mhz", "التردد MHz", "Frequency MHz"], ["channel", "القناة", "Channel"],
  ["width_mhz", "عرض القناة MHz", "Channel width MHz"],
  ["link_speed_mbps", "سرعة الرابط Mbit/s", "Link speed Mbit/s"],
  ["noise_dbm", "الضجيج dBm", "Noise dBm"]];
const REASONS = {
  "no-wifi": ["مفيش اتصال واي فاي", "No Wi-Fi connection"],
  "no-signal": ["مفيش قراءة إشارة، وiw محتاج صلاحية على أغلب التعريفات", "No signal reading; iw needs a privilege on most drivers"],
  "needs-privilege": ["محتاج صلاحية", "Needs a privilege"],
  "noise-needs-privilege": ["الضجيج مش متاح من غير صلاحية", "Noise needs a privilege"],
  "no-ipv6": ["مفيش عنوان IPv6 عام على الواجهة", "No global IPv6 address on this interface"],
  "no-route": ["مفيش مسار افتراضي", "No default route"],
  "unknown": ["مش متاح", "Unavailable"]};
function netCell(field, data) {
  const value = data ? data[field] : null;
  if (value === null || value === undefined || value === "") {
    const code = ((data && data.unavailable_codes) || {})[field];
    const why = code && REASONS[code] ? REASONS[code][lang === "ar" ? 0 : 1]
      : (((data && data.unavailable) || {})[field] || "unavailable");
    return `<span class="badge">${esc(why)}</span>`;
  }
  const shown = Array.isArray(value) ? value.join(" · ") : String(value);
  const source = ((data && data.sources) || {})[field];
  return esc(shown) + (source ? ` <span class="badge">${esc(source)}</span>` : "");
}
function renderNet() {
  const table = document.getElementById("netTable");
  if (!netData) { table.innerHTML = "<tr><td>لسه</td><td></td></tr>"; return; }
  if (netData.error) { table.innerHTML = `<tr><td>خطأ</td><td>${esc(netData.error)}</td></tr>`; return; }
  table.innerHTML = NET_ROWS.map(([field, ar, en]) =>
    `<tr><td>${esc(lang === "ar" ? ar : en)}</td><td>${netCell(field, netData)}</td></tr>`).join("");
  const probe = netData.probe || {};
  const tools = probe.tools || {};
  document.getElementById("netTools").innerHTML = Object.keys(tools).map(name => {
    const tool = tools[name] || {};
    const state = tool.path ? (tool.works ? "متاح" : "موجود بس مش شغال") : "مش مثبت";
    return `<tr><td>${esc(name)}</td><td>${esc(state)} ${tool.version ? "· " + esc(tool.version) : ""}</td></tr>`;
  }).join("") + `<tr><td>root</td><td>${probe.root ? "شغال كـroot" : "بدون root"}</td></tr>`;
  const ifaces = (netData.interfaces || []).map(item => {
    const v4 = (item.ipv4 || []).map(a => `${a.address}/${a.prefix}`).join(" · ") || "—";
    const v6 = (item.ipv6 || []).map(a => a.address).join(" · ") || "—";
    return `<div class="filerow"><b>${esc(item.name)}</b>
      <span class="badge">${esc(item.kind)}</span>
      <span class="badge ${item.up ? "on" : ""}">${item.up ? "شغالة" : "مقفولة"}</span>
      <div class="hint">${esc(item.mac || "بدون MAC")} · ${esc(v4)} · ${esc(v6)}</div></div>`;
  }).join("");
  document.getElementById("netIfaces").innerHTML = ifaces || `<div class="empty">مفيش واجهات</div>`;
  document.getElementById("netHint").textContent = netData.generated
    ? t("wifi.lastread", {time: timeText(netData.generated * 1000)}) : "";
}
async function loadNet() {
  try { netData = await api("/api/net"); }
  catch (e) { netData = {error: "مش قادر أقرا الشبكة: " + e.message}; }
  renderNet();
}
/* Wi-Fi over time: the readings as they arrive, drawn on a plain canvas. */
let wifiData = null, wifiTimer = null;
function drawWifiChart(samples) {
  const canvas = document.getElementById("wifiChart");
  if (!canvas) return;
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 600, height = 180;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const style = getComputedStyle(document.documentElement);
  const grid = style.getPropertyValue("--outline") || "#ddd";
  const accent = style.getPropertyValue("--primary") || "#0B6B5B";
  const top = -30, bottom = -95;
  const y = value => (value - top) / (bottom - top) * height;
  ctx.strokeStyle = grid; ctx.fillStyle = grid; ctx.font = "11px system-ui"; ctx.lineWidth = 1;
  [-40, -60, -80].forEach(level => {
    ctx.beginPath(); ctx.moveTo(0, y(level)); ctx.lineTo(width, y(level)); ctx.stroke();
    ctx.fillText(level + " dBm", 6, y(level) - 4);
  });
  const points = (samples || []).filter(s => typeof s.rssi_dbm === "number");
  if (points.length < 2) {
    ctx.fillText("مفيش قراءات كفاية لسه", width / 2 - 60, height / 2);
    return;
  }
  const step = width / Math.max(1, points.length - 1);
  ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.beginPath();
  points.forEach((point, index) => {
    const x = index * step, yy = Math.max(2, Math.min(height - 2, y(point.rssi_dbm)));
    if (index === 0) ctx.moveTo(x, yy); else ctx.lineTo(x, yy);
  });
  ctx.stroke();
  const last = points[points.length - 1];
  ctx.fillStyle = accent;
  ctx.beginPath();
  ctx.arc((points.length - 1) * step, Math.max(2, Math.min(height - 2, y(last.rssi_dbm))), 3.5, 0, 6.3);
  ctx.fill();
}
function renderWifi() {
  const data = wifiData || {};
  const now = data.now || {};
  const stats = data.stats || {};
  const distance = data.distance;
  const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  set("wifiNow", now.rssi_dbm === null || now.rssi_dbm === undefined
      ? t("wifi.unavailable") : t("wifi.signal", {value: now.rssi_dbm}) +
        (now.channel ? " · " + t("wifi.channel", {n: now.channel}) : "") +
        (now.width_mhz ? " · " + t("wifi.width", {n: now.width_mhz}) : "") +
        (now.link_speed_mbps ? " · " + t("wifi.speed", {n: now.link_speed_mbps}) : ""));
  set("wifiStats", stats.count
      ? t("wifi.stats", {avg: stats.average, best: stats.best, worst: stats.worst, n: stats.count})
      : t("wifi.nostats"));
  set("wifiDistance", distance
      ? t("wifi.distance", {m: distance.meters, low: distance.range_m[0], high: distance.range_m[1]})
      : t("wifi.nodistance"));
  const ftm = data.ftm || {};
  set("wifiFtm", ftm.ftm ? t("wifi.ftm.yes", {role: ftm.role || "FTM"})
      : t("wifi.ftm.no", {why: ftm.error || "-"}));
  set("wifiNote", data.note || "");
  drawWifiChart(data.samples);
  const changes = (data.changes || []).slice(-6).map(change =>
    `<div><span class="t">${esc(timeText(change.t * 1000))}</span>
      <span>${esc(change.what)}: ${esc(change.from || "")} ← ${esc(change.to || "")}</span></div>`).join("");
  document.getElementById("wifiChanges").innerHTML = changes
    || `<div class="empty">مفيش تغييرات مسجلة</div>`;
}
async function loadWifi() {
  try { wifiData = await api("/api/wifi"); }
  catch (e) { wifiData = {available: false, error: e.message}; }
  renderWifi();
}
function startWifiTicker() {
  if (wifiTimer) return;
  wifiTimer = setInterval(() => { if (tab === "net") loadWifi(); else stopWifiTicker(); }, 3000);
}
function stopWifiTicker() { if (wifiTimer) { clearInterval(wifiTimer); wifiTimer = null; } }
document.getElementById("netRefresh").onclick = () => { netData = null; loadNet(); };
document.getElementById("langBtn").onclick = () => setLang(lang === "ar" ? "en" : "ar", true);
document.querySelectorAll("#langRow button").forEach(button => {
  button.onclick = () => setLang(button.dataset.lang, true);
});
document.getElementById("refresh").onclick = async () => { await api("/api/refresh", {}); refresh(); toast(t("devices.searching")); };
document.getElementById("send").onclick = sendText;
document.getElementById("text").addEventListener("keydown", e => { if (e.key === "Enter") sendText(); });
document.getElementById("attach").onclick = () => document.getElementById("fileInput").click();
document.getElementById("fileInput").onchange = () => uploadFiles(document.getElementById("fileInput").files, "/api/file");
document.getElementById("ftpPut").onclick = () => document.getElementById("ftpInput").click();
document.getElementById("ftpInput").onchange = () => uploadFiles(document.getElementById("ftpInput").files, "/api/ftp/put");
document.getElementById("ftpRefresh").onclick = () => loadFtpFiles(ftpPath);
document.getElementById("pullAll").onclick = pullAll;
document.getElementById("disconnect").onclick = async () => {
  try { await api("/api/disconnect", {peer: selected}); toast(t("toast.disconnected")); refresh(); }
  catch (e) { toast(t("toast.disconnect.failed", {error: e.message})); }
};
document.querySelectorAll("#modeRow button").forEach(b =>
  b.onclick = () => saveTheme({mode: b.dataset.mode}));
window.addEventListener("resize", () => paintSky(resolveMode()));
try {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if ((settingsOf().mode || "dark") === "system") applyTheme();
  });
} catch (e) {}
document.getElementById("filesRefresh").onclick = () => loadFiles(filesPath);
document.getElementById("filesUp").onclick = () => {
  const parts = (filesPath || "").split("/").filter(Boolean);
  parts.pop();
  loadFiles(parts.join("/"));
};
document.getElementById("filesAll").onchange = e => {
  filesEntries.filter(x => !x.dir).forEach(x => {
    const full = filesJoin(filesPath, x.name);
    if (e.target.checked) filesSel.add(full); else filesSel.delete(full);
  });
  renderFiles();
};
document.getElementById("filesPull").onclick = pullFiles;
document.getElementById("filesDest").oninput = () => { filesDestTouched = true; };
document.getElementById("filesPick").onclick = () => {
  const picker = document.getElementById("dirPicker");
  picker.style.display = picker.style.display === "none" ? "block" : "none";
  if (picker.style.display === "block") loadDirs(document.getElementById("filesDest").value.trim());
};
document.getElementById("filesOpenFolder").onclick = async () => {
  try { await api("/api/files/open", {path: document.getElementById("filesDest").value.trim()}); toast(t("toast.opened")); }
  catch (e) { toast(t("toast.open.failed", {error: e.message})); }
};
document.getElementById("trustBtn").onclick = trustAction;
document.getElementById("callVoice").onclick = () => startCall(false);
document.getElementById("callVideo").onclick = () => startCall(true);
document.getElementById("reconnect").onclick = async () => {
  if (!selected) { toast(t("pick.first")); return; }
  const button = document.getElementById("reconnect");
  button.disabled = true;
  try { const res = await api("/api/reconnect", {peer: selected}); toast(t("toast.reconnected", {name: res.name, rtt: res.rtt_ms})); }
  catch (e) { toast(t("toast.reconnect.failed", {error: e.message})); }
  button.disabled = false;
  refresh();
};
document.getElementById("deviceSave").onclick = async () => {
  if (!selected) { toast(t("pick.first")); return; }
  const name = document.getElementById("deviceName").value.trim();
  try { await api("/api/device", {action: "rename", id: selected, name: name}); toast(t("toast.renamed")); }
  catch (e) { toast(t("toast.rename.failed", {error: e.message})); }
  refresh();
};
document.getElementById("deviceForget").onclick = async () => {
  if (!selected) { toast(t("pick.first")); return; }
  try { await api("/api/device", {action: "remove", id: selected}); toast(t("toast.forgot")); }
  catch (e) { toast(t("toast.forget.failed", {error: e.message})); }
  selected = null;
  refresh();
};
document.getElementById("filesQueue").onclick = queueSelectedFiles;
document.getElementById("toLaptop").onclick = () => queueFromPane("phone");
document.getElementById("toPhone").onclick = () => queueFromPane("local");
document.getElementById("phoneRefresh").onclick = () => loadPhonePane(phonePath);
document.getElementById("localRefresh").onclick = () => loadLocalPane(localPath);
document.getElementById("phoneUp").onclick = () => {
  const parent = (phonePath || "/").replace(/\/?[^/]+\/?$/, "") || "/";
  loadPhonePane(parent);
};
document.getElementById("localUp").onclick = () => {
  const parent = (localPath || "").replace(/\/?[^/]+\/?$/, "") || "";
  loadLocalPane(parent);
};
document.getElementById("transferClear").onclick = async () => {
  try { await api("/api/transfers", {action: "clear"}); } catch (e) {}
  pollTransfers();
};
document.getElementById("micSelect").onchange = e => switchDevice("audio", e.target.value);
document.getElementById("camSelect").onchange = e => switchDevice("video", e.target.value);
document.getElementById("saveSettings").onclick = saveSettings;
document.getElementById("copyFtp").onclick = () => {
  const text = document.getElementById("myFtp").textContent;
  navigator.clipboard.writeText(text).then(() => toast(t("toast.copied", {text: text})), () => toast(text));
};
const dropZone = document.getElementById("panel-chat");
["dragenter", "dragover"].forEach(name => dropZone.addEventListener(name, e => {
  e.preventDefault(); document.getElementById("messages").classList.add("drag");
}));
["dragleave", "drop"].forEach(name => dropZone.addEventListener(name, e => {
  e.preventDefault(); document.getElementById("messages").classList.remove("drag");
}));
dropZone.addEventListener("drop", e => {
  const files = Array.from(e.dataTransfer.files || []);
  if (files.length) uploadFiles(files, "/api/file");
});
try { if (window.Notification && Notification.permission === "default") Notification.requestPermission(); } catch (e) {}
refresh();
/* The window tells the server whether it is the thing he is looking at, so a
   desktop notification only fires when it is not. */
async function reportFocus() {
  try { await api("/api/focus", {focused: document.hasFocus() && !document.hidden}); }
  catch (e) {}
}
window.addEventListener("focus", reportFocus);
window.addEventListener("blur", reportFocus);
document.addEventListener("visibilitychange", reportFocus);
setInterval(reportFocus, 15000);
reportFocus();
// Live monitoring: the window keeps one stream open and the server says what
// changed. The timer is the fallback for when that stream is not there, plus a
// slow refresh so the "3 s ago" text still moves on its own.
let liveStream = null, liveUp = false;
function liveBadge() {
  const el = document.getElementById("livePill");
  if (!el) return;
  el.textContent = liveUp ? t("live.on") : t("live.off");
  el.classList.toggle("on", liveUp);
}
function applyLive(payload) {
  if (!payload) return;
  if (!state) { refresh(); return; }
  if (payload.devices) state.devices = payload.devices;
  if (payload.peers) state.peers = payload.peers;
  if (payload.log && payload.log.length) state.log = payload.log;
  if (payload.transfers) transferState = payload.transfers;
  if (payload.call) { state.call = payload.call; onCallSnapshot(payload.call); }
  if (call.state === "idle") { renderPeers(); renderAdmin(); renderTransfers(); }
  if (payload.devices && tab === "topology" && call.state === "idle") loadTopology();
}
function startLive() {
  if (typeof EventSource === "undefined") return;
  try { liveStream = new EventSource("/api/events"); } catch (e) { return; }
  liveStream.addEventListener("open", () => { liveUp = true; liveBadge(); });
  liveStream.addEventListener("error", () => { liveUp = false; liveBadge(); });
  liveStream.addEventListener("snapshot", e => { try { applyLive(JSON.parse(e.data)); } catch (err) {} });
  liveStream.addEventListener("device", e => { try { applyLive(JSON.parse(e.data)); } catch (err) {} });
  liveStream.addEventListener("call", e => { try { applyLive(JSON.parse(e.data)); } catch (err) {} });
  liveStream.addEventListener("transfer", e => {
    let next = null;
    try { next = JSON.parse(e.data); } catch (err) { return; }
    if (!next) return;
    transferState = next;
    if (call.state === "idle") renderTransfers();
  });
  liveStream.addEventListener("log", e => {
    let entry = null;
    try { entry = JSON.parse(e.data); } catch (err) { return; }
    if (!state || !entry) return;
    state.log = (state.log || []).concat([entry]).slice(-120);
    if (tab === "admin" && call.state === "idle") renderAdmin();
  });
}
setInterval(() => { if (!liveUp) refresh(); }, 1200);
setInterval(() => { if (liveUp) refresh(); }, 8000);
startLive();
startPolling();
const startTab = (location.hash || "").replace("#", "");
if (["files", "admin", "settings"].includes(startTab)) {
  const el = document.querySelector('.tab[data-tab="' + startTab + '"]');
  if (el) el.click();
}
</script>
</body>
</html>
"""

def parse_multipart(body, content_type):
    """One file field out of a multipart/form-data body, without extra libraries."""
    import re
    match = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not match:
        raise ValueError("no multipart boundary")
    boundary = ("--" + match.group(1)).encode()
    for part in body.split(boundary):
        if b"\r\n\r\n" not in part:
            continue
        head, _, data = part.partition(b"\r\n\r\n")
        if b"filename=" not in head:
            continue
        name_match = re.search(rb'filename="([^"]*)"', head)
        filename = name_match.group(1).decode("utf-8", "replace") if name_match else "file"
        if data.endswith(b"\r\n"):
            data = data[:-2]
        return filename, data
    raise ValueError("no file in the request")


class Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False))

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _payload(self):
        raw = self._body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}

    def _stream(self, parsed):
        """text/event-stream: what changed, as it changes.

        The page used to ask for the whole state every 1.2 s. This holds the
        connection open instead, sends the current picture once, then one event
        per change. ``?since=`` (or the ``Last-Event-ID`` header the browser
        sends by itself after a reconnect) fills in what was missed, so a dropped
        connection costs nothing but the time it was down.
        """
        app = self.app
        if app is None or app.bus is None:
            self._json({"error": "no event bus"}, 503)
            return
        query = urllib.parse.parse_qs(parsed.query)
        kinds = [kind.strip() for kind in (query.get("kinds") or [""])[0].split(",") if kind.strip()]
        since = (query.get("since") or [""])[0] or self.headers.get("Last-Event-ID") or ""
        try:
            since = int(since)
        except (TypeError, ValueError):
            since = 0
        sub = app.bus.subscribe(kinds or None)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            missed, gap = app.bus.replay(since, kinds or None)
            snapshot = app.live_snapshot()
            snapshot["gap"] = gap
            self.wfile.write(eventinfo.sse({"kind": "snapshot", "data": snapshot}).encode("utf-8"))
            for event in missed:
                self.wfile.write(eventinfo.sse(event).encode("utf-8"))
            self.wfile.flush()
            while not app.events_stop.is_set():
                batch, alive = sub.wait(app.stream_ping)
                if not alive:
                    break
                if not batch:
                    # A quiet quarter of an hour: one comment keeps the socket
                    # and anything in between from deciding it is dead.
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                for event in batch:
                    self.wfile.write(eventinfo.sse(event).encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The window closed. That is not an error, it is the end of a reader.
            pass
        finally:
            app.bus.unsubscribe(sub)
            self.close_connection = True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
            return
        if path == "/api/net":
            self._json(self.app.net_state())
            return
        if path == "/api/wifi":
            if self.app.wifi is None:
                self._json({"available": False, "error": "وحدة الواي فاي مش مثبتة"})
            else:
                self._json(self.app.wifi.status())
            return
        if path == "/api/devices":
            self._json(self.app.devices_snapshot())
            return
        if path == "/api/transfers":
            self._json(self.app.transfer_state())
            return
        if path == "/api/secure":
            self._json(self.app.secure_state())
            return
        if path == "/api/topology":
            self._json(self.app.topology_state())
            return
        if path == "/api/events":
            self._stream(parsed)
            return
        if path == "/api/state":
            self._json(self.app.state())
            return
        if path == "/api/call/signals":
            query = urllib.parse.parse_qs(parsed.query)
            since = int((query.get("since") or ["0"])[0] or 0)
            timeout = float((query.get("timeout") or ["12"])[0] or 12)
            self._json(self.app.wait_signals(since, timeout))
            return
        if path == "/api/download":
            target = urllib.parse.parse_qs(parsed.query).get("path", [""])[0]
            root = os.path.realpath(self.app.recv) + os.sep
            real = os.path.realpath(target)
            if not real.startswith(root) or not os.path.isfile(real):
                self._json({"error": "not found"}, 404)
                return
            with open(real, "rb") as handle:
                data = handle.read()
            self._send(200, data, "application/octet-stream")
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/send":
                payload = self._payload()
                self._json(self.app.send_text(payload.get("peer"), payload.get("text") or ""))
            elif path == "/api/refresh":
                for peer in core.browse_mdns(1.5):
                    self.app.discovery.seen(peer["id"], peer["name"], peer["host"], peer["port"],
                                            peer["source"])
                self._json({"ok": True})
            elif path == "/api/settings":
                self._json(self.app.apply_settings(self._payload()))
            elif path == "/api/focus":
                self._json(self.app.set_focus(self._payload().get("focused")))
            elif path in ("/api/file", "/api/ftp/put"):
                peer = query.get("peer", [""])[0]
                filename, data = parse_multipart(self._body(), self.headers.get("Content-Type"))
                temp = os.path.join(self.app.recv, ".upload-%s-%s" % (int(time.time() * 1000),
                                                                     core.safe_name(filename)))
                with open(temp, "wb") as handle:
                    handle.write(data)
                try:
                    if path == "/api/file":
                        result = self.app.send_file(peer, temp, filename)
                    else:
                        self.app.ftp_put(peer, temp, filename)
                        result = {"ok": True}
                finally:
                    try:
                        os.remove(temp)
                    except OSError:
                        pass
                self._json(result)
            elif path == "/api/ftp/list":
                payload = self._payload()
                self._json({"files": self.app.ftp_list(payload.get("peer"),
                                                       payload.get("path") or "")})
            elif path == "/api/disconnect":
                payload = self._payload()
                self._json(self.app.disconnect(payload.get("peer")))
            elif path == "/api/transfers":
                payload = self._payload()
                action = str(payload.pop("action", "") or "")
                self._json(self.app.transfer_action(action, payload))
            elif path == "/api/device":
                payload = self._payload()
                action = str(payload.get("action") or "")
                if action == "rename":
                    self._json(self.app.rename_device(payload.get("id"), payload.get("name")))
                elif action == "remove":
                    self._json(self.app.forget_device(payload.get("id")))
                else:
                    self._json({"error": "unknown action"}, 400)
            elif path == "/api/reconnect":
                payload = self._payload()
                self._json(self.app.reconnect(payload.get("peer")))
            elif path == "/api/log":
                payload = self._payload()
                text = str(payload.get("text") or "").strip()
                if text:
                    self.app.log_event(text[:300])
                self._json({"ok": True})
            elif path == "/api/files/list":
                payload = self._payload()
                self._json(self.app.files_list(payload.get("path") or ""))
            elif path == "/api/files/trust":
                payload = self._payload()
                self._json(self.app.files_trust(payload.get("action")))
            elif path == "/api/files/pull":
                payload = self._payload()
                self._json(self.app.files_pull(payload.get("paths") or [], payload.get("dest") or ""))
            elif path == "/api/files/open":
                payload = self._payload()
                self._json(self.app.files_open(payload.get("path") or ""))
            elif path == "/api/local/list":
                payload = self._payload()
                self._json(self.app.local_list(payload.get("path") or ""))
            elif path == "/api/files/dirs":
                payload = self._payload()
                self._json(self.app.local_dirs(payload.get("path") or ""))
            elif path == "/api/call/start":
                payload = self._payload()
                self._json(self.app.start_call(payload.get("peer"), bool(payload.get("video"))))
            elif path == "/api/call/accept":
                self._json(self.app.accept_call())
            elif path == "/api/call/decline":
                self._json(self.app.decline_call())
            elif path == "/api/call/end":
                self._json(self.app.end_call())
            elif path == "/api/call/sdp":
                payload = self._payload()
                self._json(self.app.send_sdp(payload.get("type"), payload.get("sdp")))
            elif path == "/api/call/ice":
                payload = self._payload()
                self._json(self.app.send_ice(payload.get("mid"), payload.get("index"),
                                             payload.get("candidate")))
            elif path == "/api/call/state":
                payload = self._payload()
                self._json(self.app.call_media_state(str(payload.get("state") or ""),
                                                     str(payload.get("error") or "")))
            elif path == "/api/call/flags":
                payload = self._payload()
                muted = payload.get("muted")
                camera = payload.get("camera")
                self._json(self.app.call_flags(muted, camera))
            elif path == "/api/open":
                payload = self._payload()
                self._json(self.app.open_file(payload.get("path")))
            elif path == "/api/ftp/pullall":
                payload = self._payload()
                self._json(self.app.ftp_pullall(payload.get("peer"),
                                                payload.get("path") or ""))
            elif path == "/api/ftp/get":
                payload = self._payload()
                local = self.app.ftp_get(payload.get("peer"), payload.get("path") or "")
                self._json({"ok": True, "name": os.path.basename(local), "path": local})
            else:
                self._json({"error": "not found"}, 404)
        except LookupError as exc:
            self._json({"error": str(exc)}, 400)
        except core.ftplib.all_errors as exc:
            self._json({"error": core.ftp_hint(exc, window=True)}, 400)
        except (ValueError, OSError, core.ProtocolError) as exc:
            self._json({"error": str(exc)}, 400)


def open_window(url):
    """Open the page in its own window, app mode when a Chromium browser is there."""
    import shutil
    for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        exe = shutil.which(name)
        if exe:
            try:
                subprocess.Popen([exe, "--app=%s" % url, "--window-size=1180,800"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except OSError:
                continue
    exe = shutil.which("firefox") or shutil.which("firefox-esr")
    if exe:
        try:
            subprocess.Popen([exe, "--new-window", url], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    try:
        return webbrowser.open(url)
    except Exception:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(prog="qareeb-gui",
                                     description="The Qareeb desktop window for Linux.")
    parser.add_argument("--port", type=int, default=0, help="local port for the window (default: any)")
    parser.add_argument("--name", help="the name the phone shows for this laptop")
    parser.add_argument("--dir", help="folder for received files")
    parser.add_argument("--max-file-mb", type=int, default=2048)
    parser.add_argument("--ftp-port", type=int, default=0,
                        help="port for this laptop's FTP server (default: 2221)")
    parser.add_argument("--no-browser", action="store_true", help="serve only, do not open a window")
    parser.add_argument("--files-demo", default="",
                        help="browse a local folder as if it were the phone (testing the files panel)")
    parser.add_argument("--files-dest", default="", help="where pulled files land")
    parser.add_argument("--call-ring-seconds", type=float, default=0,
                        help="how long an outgoing call rings before giving up")
    parser.add_argument("--call-answer-seconds", type=float, default=0,
                        help="how long to wait for the phone's media answer")
    parser.add_argument("--call-retry-seconds", type=float, default=0,
                        help="when to send the offer a second time")
    parser.add_argument("--call-incoming-seconds", type=float, default=0,
                        help="how long the window rings before it gives up")
    parser.add_argument("--call-connect-seconds", type=float, default=0,
                        help="how long media may take to connect before giving up")
    parser.add_argument("--stream-ping", type=float, default=15.0,
                        help="seconds of quiet before the live stream sends a keep-alive")
    parser.add_argument("--keepalive-tick", type=float, default=0,
                        help="how often to look for a paired phone with no session")
    parser.add_argument("--keepalive-gap", type=float, default=0,
                        help="seconds to wait after a dropped session before dialling again")
    parser.add_argument("--require-signature", action="store_true",
                        help="refuse an administrative command that is not signed")
    parser.add_argument("--no-notifications", action="store_true",
                        help="never show a desktop notification")
    parser.add_argument("--version", action="version", version="qareeb-gui " + core.VERSION)
    args = parser.parse_args(argv)

    app = App(args)
    Handler.app = app
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("Qareeb window: %s" % url, flush=True)
    print("this device: %s (id %s), files in %s" % (app.name, app.id[:8], app.recv), flush=True)
    if app.ftp_port:
        print("FTP: ftp://%s:%d/" % (core.local_ip(), app.ftp_port), flush=True)
    else:
        print("FTP: off", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: open_window(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop_events()
        server.server_close()
        app.stop_ftp()
        app.discovery.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
