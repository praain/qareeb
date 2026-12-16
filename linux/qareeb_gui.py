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
import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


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

SETTINGS_PATH = os.path.join(core.CONFIG_DIR, "qareeb", "desktop.json")


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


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
        self.ftp_server = None
        self.ftp_port = 0
        self.ftp_on = bool(settings.get("ftp_on", True))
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

    def log_event(self, text):
        with self.lock:
            self.log.append({"ts": int(time.time() * 1000), "text": text})
            if len(self.log) > 300:
                del self.log[:100]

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
        with self.lock:
            if event.get("name"):
                self.peer_names[peer] = event["name"]
            if kind == "text":
                self.add(peer, {"mine": False, "kind": "text", "text": event.get("text", ""),
                                "ts": event.get("ts") or int(time.time() * 1000)})
                self.log_event("رسالة من %s" % event.get("name", peer))
            elif kind == "file-start":
                self.add(peer, {"mine": False, "kind": "file", "pending": True,
                                "name": event.get("name", "file"), "size": event.get("size", 0),
                                "ts": int(time.time() * 1000)})
            elif kind == "file":
                self.log_event("وصل ملف: %s" % event.get("name", ""))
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
            elif kind == "connected":
                self.add(peer, {"mine": False, "kind": "system", "text": "اتصل",
                                "ts": int(time.time() * 1000)})
                self.log_event("اتصال بـ %s" % event.get("name", peer))
            elif kind == "disconnected":
                self.add(peer, {"mine": False, "kind": "system", "text": "انقطع الاتصال",
                                "ts": int(time.time() * 1000)})
                self.log_event("انقطع الاتصال بـ %s" % event.get("name", peer))

    def add(self, peer, item):
        self.chats.setdefault(peer, []).append(item)
        if len(self.chats[peer]) > 500:
            del self.chats[peer][:100]

    # -- peers -------------------------------------------------------------

    def peers(self):
        found = {}
        now = time.time()
        for peer in self.discovery.snapshot():
            found[peer["id"]] = {
                "id": peer["id"], "name": peer["name"], "host": peer["host"],
                "port": peer["port"], "ftp": peer.get("ftp", 0),
                "online": True, "connected": False,
                "seen": max(0, int(now - peer.get("last_seen", now))),
            }
        for peer_id, conn in list(self.client.conns.items()):
            if conn.closed:
                continue
            entry = found.setdefault(peer_id, {
                "id": peer_id, "name": conn.peer_name or self.peer_names.get(peer_id, peer_id),
                "host": conn.host, "port": conn.port, "ftp": 0, "online": True,
            })
            entry["connected"] = True
            entry["name"] = conn.peer_name or entry["name"]
        for peer_id, name in self.peer_names.items():
            found.setdefault(peer_id, {"id": peer_id, "name": name, "host": "", "port": 0,
                                       "ftp": 0, "online": False, "connected": False})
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

    def send_text(self, peer_id, text):
        conn = self.ensure_conn(peer_id)
        self.client.send_text(conn, text)
        self.log_event("رسالة لـ %s" % conn.peer_name)
        with self.lock:
            self.add(peer_id, {"mine": True, "kind": "text", "text": text,
                               "ts": int(time.time() * 1000)})
        return {"ok": True}

    def send_file(self, peer_id, path, name=None):
        peer = self.find_peer(peer_id)
        route = "الرابط"
        user, pin = self.settings_login()
        if peer.get("host") and core.ftp_open(peer["host"], core.FTP_PORT):
            try:
                core.ftp_upload(peer["host"], path, name, port=core.FTP_PORT,
                                user=user, password=pin)
                route = "FTP"
            except core.ftplib.all_errors:
                route = "الرابط"
        if route != "FTP":
            conn = self.ensure_conn(peer_id)
            self.client.send_file(conn, path, name)
        self.log_event("ملف لـ %s: %s (%s)" % (peer["name"], name or os.path.basename(path), route))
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

    def ftp_list(self, peer_id):
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        return core.ftp_list(peer["host"], port=core.FTP_PORT, user=user, password=pin)

    def ftp_get(self, peer_id, remote):
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        return core.ftp_download(peer["host"], remote, self.recv, port=core.FTP_PORT,
                                 user=user, password=pin)

    def ftp_put(self, peer_id, path, name=None):
        peer = self.find_peer(peer_id)
        user, pin = self.settings_login()
        return core.ftp_upload(peer["host"], path, name, port=core.FTP_PORT,
                               user=user, password=pin)

    def disconnect(self, peer_id):
        conn = self.client.conns.get(peer_id)
        if conn is None:
            raise LookupError("مفيش اتصال بالجهاز ده دلوقتي")
        conn.close()
        self.log_event("فصلت الاتصال بـ %s" % (conn.peer_name or peer_id))
        return {"ok": True}

    def ftp_pullall(self, peer_id):
        user, pin = self.settings_login()
        peer = self.find_peer(peer_id)
        names = core.ftp_list(peer["host"], port=core.FTP_PORT, user=user, password=pin)
        pulled = []
        for name in names:
            try:
                pulled.append(os.path.basename(core.ftp_download(
                    peer["host"], name, self.recv, port=core.FTP_PORT, user=user, password=pin)))
            except core.ftplib.all_errors:
                continue
        self.log_event("سحبت %d ملف من %s" % (len(pulled), peer["name"]))
        return {"ok": True, "count": len(pulled), "files": pulled}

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
        self.log_event("فتحت %s" % os.path.basename(real))
        return {"ok": True}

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
            "chats": chats,
            "protocol": "QRB1 v1",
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
                "ftp_on": self.ftp_on,
                "ftp_port": self.ftp_wanted_port,
                "ftp_user": self.ftp_user,
                "ftp_pin": self.ftp_pin,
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


# ------------------------------------------------------------------ web layer

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>قريب</title>
<style>
  :root {
    --primary: #0B6B5B; --on-primary: #FFFFFF; --primary-soft: #CDE8DF;
    --bg: #FAF9F6; --surface: #FFFFFF; --text: #1A1C1B; --muted: #4A4F4D;
    --variant: #EFEDE7; --outline: #C9C6BE; --error: #B3261E;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --primary: #6FD3BC; --on-primary: #00382F; --primary-soft: #324B45;
      --bg: #0F1513; --surface: #151C1A; --text: #E1E3E0; --muted: #BFC9C5;
      --variant: #1E2724; --outline: #3F4946; --error: #F2B8B5;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text); height: 100vh;
    font-family: "Noto Naskh Arabic", "Noto Sans Arabic", "Cantarell", "DejaVu Sans", system-ui, sans-serif;
    display: flex; flex-direction: column; font-size: 15px;
  }
  header { display: flex; align-items: center; gap: 12px; padding: 12px 18px;
    background: var(--primary); color: var(--on-primary); direction: rtl; }
  header .brand { font-size: 20px; font-weight: 700; letter-spacing: .5px; }
  header .me { opacity: .9; font-size: 13px; }
  header .spacer { flex: 1; }
  header .pill { background: rgba(255,255,255,.18); border-radius: 999px; padding: 4px 10px; font-size: 12px; }
  main { flex: 1; display: flex; min-height: 0; direction: ltr; }
  aside { width: 300px; background: var(--surface); border-right: 1px solid var(--outline);
    display: flex; flex-direction: column; min-height: 0; direction: rtl; }
  .aside-head { display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-bottom: 1px solid var(--outline); }
  .aside-head h2 { font-size: 15px; margin: 0; flex: 1; }
  .devices { overflow-y: auto; flex: 1; }
  .device { display: flex; align-items: center; gap: 10px; padding: 12px 14px; cursor: pointer; border-bottom: 1px solid var(--variant); }
  .device:hover { background: var(--variant); }
  .device.active { background: var(--primary-soft); }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--outline); flex: none; }
  .dot.on { background: #1FA971; box-shadow: 0 0 0 3px rgba(31,169,113,.18); }
  .device .meta { min-width: 0; flex: 1; }
  .device .n { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .device .a { font-size: 12px; color: var(--muted); }
  section { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; direction: rtl; }
  .tabs { display: flex; gap: 4px; padding: 10px 16px 0; background: var(--surface); border-bottom: 1px solid var(--outline); }
  .tab { padding: 8px 14px; border-radius: 10px 10px 0 0; cursor: pointer; color: var(--muted); font-size: 14px; }
  .tab.active { background: var(--bg); color: var(--primary); font-weight: 700; }
  .panel { flex: 1; min-height: 0; display: none; flex-direction: column; padding: 14px 16px; gap: 10px; overflow-y: auto; }
  .panel.active { display: flex; }
  .messages { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding: 4px; }
  .messages.drag { outline: 2px dashed var(--primary); outline-offset: -6px; border-radius: 14px; background: var(--primary-soft); }
  .bubble { max-width: 70%; padding: 9px 13px; border-radius: 14px; background: var(--surface); border: 1px solid var(--outline); line-height: 1.5; word-wrap: break-word; }
  .bubble.mine { align-self: flex-start; background: var(--primary-soft); border-color: transparent; }
  .bubble.system { align-self: center; background: transparent; border: none; color: var(--muted); font-size: 12px; }
  .bubble .time { display: block; font-size: 11px; color: var(--muted); margin-top: 4px; }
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
  .card { background: var(--surface); border: 1px solid var(--outline); border-radius: 14px; padding: 14px; display: flex; flex-direction: column; gap: 10px; }
  .card h3 { margin: 0; font-size: 14px; color: var(--primary); }
  .hint { font-size: 12px; color: var(--muted); line-height: 1.6; }
  .filelist { display: flex; flex-direction: column; gap: 6px; max-height: 34vh; overflow-y: auto; }
  .fileitem { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid var(--variant); border-radius: 10px; }
  .fileitem .grow { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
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
  .log .t { color: var(--muted); flex: none; direction: ltr; }
  .badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; background: var(--variant); color: var(--muted); }
  .badge.on { background: var(--primary-soft); color: var(--primary); }
</style>
</head>
<body>
<header>
  <div class="brand">قريب</div>
  <div class="me" id="me"></div>
  <div class="spacer"></div>
  <div class="pill" id="ftpPill"></div>
</header>
<main>
  <aside>
    <div class="aside-head">
      <h2>الأجهزة</h2>
      <button id="refresh" title="بحث من جديد">تحديث</button>
    </div>
    <div class="devices" id="devices"></div>
  </aside>
  <section>
    <div class="tabs">
      <div class="tab active" data-tab="chat">المحادثة</div>
      <div class="tab" data-tab="files">الملفات</div>
      <div class="tab" data-tab="admin">الإدارة</div>
      <div class="tab" data-tab="settings">الإعدادات</div>
    </div>
    <div class="panel active" id="panel-chat">
      <div class="messages" id="messages"><div class="empty">اختار جهاز من القائمة على الشمال</div></div>
      <div class="composer">
        <button id="attach" title="ابعت ملف">+ ملف</button>
        <input type="file" id="fileInput" style="display:none">
        <input type="text" id="text" placeholder="اكتب رسالة... أو اسحب ملف هنا" autocomplete="off">
        <button class="primary" id="send">إرسال</button>
      </div>
    </div>
    <div class="panel" id="panel-files">
      <div class="card">
        <h3>سيرفر الـFTP بتاعي</h3>
        <div class="row"><code id="myFtp">-</code><button id="copyFtp">نسخ</button></div>
        <div class="hint">افتح العنوان ده من مدير الملفات على الموبايل أو أي جهاز على نفس الشبكة. الملفات بتتحفظ في <span id="myFolder"></span>.</div>
      </div>
      <div class="card">
        <h3>ابعت ملف للموبايل</h3>
        <div class="row"><button id="ftpPut">اختار ملف وارفعه</button><input type="file" id="ftpInput" style="display:none">
          <span class="hint" id="ftpPeerHint">اختار جهاز الأول</span></div>
        <div class="hint">بيروح على مجلد الاستقبال في التطبيق عن طريق FTP على البورت 2221.</div>
      </div>
    </div>
    <div class="panel" id="panel-admin">
      <div class="card">
        <h3>تفاصيل الجهاز</h3>
        <table class="kv" id="deviceInfo"><tr><td>اختار جهاز</td><td></td></tr></table>
        <div class="row"><button class="danger" id="disconnect">افصل الاتصال</button>
          <span class="hint">الفصل بيقطع الرابط الحالي بس، الجهاز بيفضل ظاهر.</span></div>
      </div>
      <div class="card">
        <h3>ملفات الموبايل - سحب مباشر من غير سؤال على الموبايل</h3>
        <div class="row"><button id="ftpRefresh">تحديث القائمة</button><button id="pullAll">اسحب الكل</button>
          <span class="hint" id="pullHint"></span></div>
        <div class="filelist" id="ftpFiles"><div class="empty">اختار جهاز الأول</div></div>
        <div class="hint">بيمشي على FTP بالـPIN اللي في الإعدادات، فمفيش أي موافقة مطلوبة من ناحية الموبايل.</div>
      </div>
      <div class="card">
        <h3>سجل الاتصال والنقل</h3>
        <div class="log" id="log"></div>
      </div>
    </div>
    <div class="panel" id="panel-settings">
      <div class="card">
        <h3>اسمي على الشبكة</h3>
        <div class="row"><input type="text" id="setName"></div>
        <div class="hint">ده الاسم اللي بيظهر في تطبيق الموبايل.</div>
      </div>
      <div class="card">
        <h3>نقل الملفات (FTP)</h3>
        <label class="switch"><input type="checkbox" id="setFtpOn"> شغّل سيرفر FTP على اللاب</label>
        <div class="row"><span>المنفذ</span><input type="number" id="setFtpPort" style="max-width:110px"></div>
        <div class="row"><span>مستخدم</span><input type="text" id="setFtpUser" placeholder="اختياري"></div>
        <div class="row"><span>PIN</span><input type="password" id="setFtpPin" placeholder="اختياري"></div>
        <div class="hint">من غير مستخدم وPIN، السيرفر مفتوح لأي جهاز على نفس الشبكة. FTP مش مشفّر.</div>
      </div>
      <div class="card">
        <h3>FTP الموبايل</h3>
        <div class="row"><span>مستخدم</span><input type="text" id="setPhoneUser" placeholder="qareeb"></div>
        <div class="row"><span>PIN</span><input type="password" id="setPhonePin" placeholder="الرقم اللي في إعدادات التطبيق"></div>
        <div class="hint">بيهم تقدر تسحب ملفات من الموبايل من تبويب الإدارة.</div>
      </div>
      <div class="card">
        <h3>مجلد الملفات</h3>
        <div class="row"><input type="text" id="setFolder"></div>
      </div>
      <div class="row"><button class="primary" id="saveSettings">حفظ الإعدادات</button><span class="hint" id="saveHint"></span></div>
    </div>
  </section>
</main>
<div class="toast" id="toast"></div>
<script>
let state = null, selected = null, tab = "chat", ftpLoadedFor = null, knownOnline = {};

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
function size(n) {
  if (!n) return "0 B";
  const u = ["B","KB","MB","GB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i ? v.toFixed(1) : v) + " " + u[i];
}
function clock(ms) {
  return new Date(ms || Date.now()).toLocaleTimeString("ar-EG", {hour: "2-digit", minute: "2-digit"});
}
async function api(path, body, isForm) {
  const opts = {method: body ? "POST" : "GET"};
  if (body) opts.body = isForm ? body : JSON.stringify(body);
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}
function renderPeers() {
  const box = document.getElementById("devices");
  const peers = state.peers || [];
  document.getElementById("me").textContent = state.name + " · " + state.id.slice(0, 8);
  peers.forEach(p => {
    const was = knownOnline[p.id];
    if (p.online && was === false) notify(p.name + " بقى على الشبكة");
    knownOnline[p.id] = p.online;
  });
  if (!peers.length) {
    box.innerHTML = '<div class="empty">مفيش أجهزة ظاهرة.<br>افتح التطبيق على الموبايل واقعد على شاشة الأجهزة،<br>وبعدين اضغط تحديث.</div>';
    return;
  }
  if (!selected) selected = peers[0].id;
  box.innerHTML = peers.map(p => `
    <div class="device ${p.id === selected ? "active" : ""}" data-id="${p.id}">
      <span class="dot ${p.online ? "on" : ""}"></span>
      <div class="meta">
        <div class="n">${esc(p.name)}</div>
        <div class="a">${esc(p.host || "")}${p.connected ? " · متصل" : ""}</div>
      </div>
    </div>`).join("");
  box.querySelectorAll(".device").forEach(el => el.onclick = () => {
    selected = el.dataset.id; ftpLoadedFor = null; render();
  });
}
function renderChat() {
  const box = document.getElementById("messages");
  const peer = (state.peers || []).find(p => p.id === selected);
  if (!selected || !peer) { box.innerHTML = '<div class="empty">اختار جهاز من القائمة على الشمال</div>'; return; }
  const items = (state.chats || {})[selected] || [];
  if (!items.length) { box.innerHTML = '<div class="empty">مفيش رسايل لسه. اكتب تحت وابعت، أو اسحب ملف على الشات.</div>'; return; }
  box.innerHTML = items.map(m => {
    if (m.kind === "system") return `<div class="bubble system">${esc(m.text)} · ${clock(m.ts)}</div>`;
    if (m.kind === "file") {
      const extra = m.pending ? "بيوصل..." : (m.route ? "· " + esc(m.route) : "");
      const open = (!m.mine && m.path) ? ` <button class="open" data-path="${esc(m.path)}">افتح</button>` : "";
      return `<div class="bubble ${m.mine ? "mine" : ""}">
        <div class="fname">ملف: ${esc(m.name)}</div>
        <div class="hint">${size(m.size)} ${extra}</div>${open}<span class="time">${clock(m.ts)}</span></div>`;
    }
    return `<div class="bubble ${m.mine ? "mine" : ""}">${esc(m.text)}<span class="time">${clock(m.ts)}</span></div>`;
  }).join("");
  box.querySelectorAll(".open").forEach(b => b.onclick = async () => {
    try { await api("/api/open", {path: b.dataset.path}); toast("اتفتح"); }
    catch (e) { toast("مش قادر أفتحه: " + e.message); }
  });
  box.scrollTop = box.scrollHeight;
}
function renderAdmin() {
  const peer = (state.peers || []).find(p => p.id === selected);
  const info = document.getElementById("deviceInfo");
  if (!peer) { info.innerHTML = "<tr><td>اختار جهاز</td><td></td></tr>"; }
  else {
    info.innerHTML = `
      <tr><td>الاسم</td><td>${esc(peer.name)}</td></tr>
      <tr><td>المعرّف</td><td>${esc(peer.id.slice(0, 16))}</td></tr>
      <tr><td>العنوان</td><td>${esc(peer.host || "-")}</td></tr>
      <tr><td>بورت قريب</td><td>${peer.port || "-"}</td></tr>
      <tr><td>بورت FTP</td><td>${peer.ftp || 2221}</td></tr>
      <tr><td>البروتوكول</td><td>QRB1 v1</td></tr>
      <tr><td>الحالة</td><td><span class="badge ${peer.connected ? "on" : ""}">${peer.connected ? "متصل" : (peer.online ? "على الشبكة" : "غير متصل")}</span></td></tr>
      <tr><td>آخر ظهور</td><td>${peer.seen === 0 ? "الآن" : (peer.seen ? peer.seen + " ثانية" : "-")}</td></tr>`;
  }
  document.getElementById("disconnect").disabled = !(peer && peer.connected);
  const log = (state.log || []).slice().reverse();
  document.getElementById("log").innerHTML = log.length
    ? log.map(item => `<div><span class="t">${clock(item.ts)}</span><span>${esc(item.text)}</span></div>`).join("")
    : '<div class="empty">مفيش أحداث لسه</div>';
  document.getElementById("pullHint").textContent = peer ? peer.name : "";
}
function renderFtp() {
  const peer = (state.peers || []).find(p => p.id === selected);
  document.getElementById("ftpPeerHint").textContent = peer ? peer.name : "اختار جهاز الأول";
  document.getElementById("myFtp").textContent = state.ftp.url || "مقفول";
  document.getElementById("myFolder").textContent = state.folder;
  document.getElementById("ftpPill").textContent = state.ftp.on ? ("FTP " + state.ftp.port) : "FTP مقفول";
  const s = state.settings;
  document.getElementById("setName").value = s.name;
  document.getElementById("setFtpOn").checked = s.ftp_on;
  document.getElementById("setFtpPort").value = s.ftp_port;
  document.getElementById("setFtpUser").value = s.ftp_user || "";
  document.getElementById("setFtpPin").value = s.ftp_pin || "";
  document.getElementById("setPhoneUser").value = s.phone_user || "qareeb";
  document.getElementById("setPhonePin").value = s.phone_pin || "";
  document.getElementById("setFolder").value = s.folder;
}
function render() {
  if (!state) return;
  renderPeers(); renderChat(); renderFtp(); renderAdmin();
  if (tab === "admin" && selected && ftpLoadedFor !== selected) {
    ftpLoadedFor = selected;
    loadFtpFiles();
  }
}
async function refresh() {
  try { state = await api("/api/state"); render(); } catch (e) {}
}
async function sendText() {
  const input = document.getElementById("text");
  const text = input.value.trim();
  if (!selected) { toast("اختار جهاز الأول"); return; }
  if (!text) return;
  input.value = "";
  try { await api("/api/send", {peer: selected, text}); refresh(); }
  catch (e) { toast("مش قادر أبعت: " + e.message); }
}
async function uploadFiles(files, endpoint) {
  if (!selected) { toast("اختار جهاز الأول"); return; }
  for (const file of files) {
    const form = new FormData(); form.append("file", file);
    toast("ببعت " + file.name + "...");
    try {
      const res = await api(endpoint + "?peer=" + encodeURIComponent(selected), form, true);
      toast("اتبعت " + file.name + (res.route ? " عبر " + res.route : ""));
    } catch (e) { toast("فشل " + file.name + ": " + e.message); }
  }
  refresh();
}
async function loadFtpFiles() {
  const box = document.getElementById("ftpFiles");
  if (!selected) { box.innerHTML = '<div class="empty">اختار جهاز الأول</div>'; return; }
  ftpLoadedFor = selected;
  box.innerHTML = '<div class="empty">بجيب القائمة...</div>';
  try {
    const res = await api("/api/ftp/list", {peer: selected});
    if (!res.files.length) { box.innerHTML = '<div class="empty">مفيش ملفات في مجلد الموبايل</div>'; return; }
    box.innerHTML = res.files.map(f => `<div class="fileitem"><span class="grow">${esc(f)}</span>
      <button data-file="${esc(f)}" class="dl">نزّل</button></div>`).join("");
    box.querySelectorAll(".dl").forEach(b => b.onclick = async () => {
      b.disabled = true;
      try { const r = await api("/api/ftp/get", {peer: selected, path: b.dataset.file}); toast("نزل: " + r.name); }
      catch (e) { toast("فشل التنزيل: " + e.message); }
      b.disabled = false;
    });
  } catch (e) {
    box.innerHTML = '<div class="empty">' + esc(e.message) + '<br>اتأكد إن سيرفر الـFTP في التطبيق شغال، والـPIN مكتوب في الإعدادات.</div>';
  }
}
async function pullAll() {
  if (!selected) { toast("اختار جهاز الأول"); return; }
  const button = document.getElementById("pullAll");
  button.disabled = true;
  toast("بسحب كل الملفات...");
  try {
    const res = await api("/api/ftp/pullall", {peer: selected});
    toast("نزل " + res.count + " ملف");
  } catch (e) { toast("فشل السحب: " + e.message); }
  button.disabled = false;
  refresh();
}
async function saveSettings() {
  const payload = {
    name: document.getElementById("setName").value,
    ftp_on: document.getElementById("setFtpOn").checked,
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
  } catch (e) { toast("مش قادر أحفظ: " + e.message); }
}
document.querySelectorAll(".tab").forEach(el => el.onclick = () => {
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
  el.classList.add("active");
  tab = el.dataset.tab;
  document.getElementById("panel-" + tab).classList.add("active");
  if (tab === "admin") loadFtpFiles();
});
document.getElementById("refresh").onclick = async () => { await api("/api/refresh", {}); refresh(); toast("بدور على الأجهزة..."); };
document.getElementById("send").onclick = sendText;
document.getElementById("text").addEventListener("keydown", e => { if (e.key === "Enter") sendText(); });
document.getElementById("attach").onclick = () => document.getElementById("fileInput").click();
document.getElementById("fileInput").onchange = () => uploadFiles(document.getElementById("fileInput").files, "/api/file");
document.getElementById("ftpPut").onclick = () => document.getElementById("ftpInput").click();
document.getElementById("ftpInput").onchange = () => uploadFiles(document.getElementById("ftpInput").files, "/api/ftp/put");
document.getElementById("ftpRefresh").onclick = loadFtpFiles;
document.getElementById("pullAll").onclick = pullAll;
document.getElementById("disconnect").onclick = async () => {
  try { await api("/api/disconnect", {peer: selected}); toast("اتفصل"); refresh(); }
  catch (e) { toast("مش قادر أفصل: " + e.message); }
};
document.getElementById("saveSettings").onclick = saveSettings;
document.getElementById("copyFtp").onclick = () => {
  const text = document.getElementById("myFtp").textContent;
  navigator.clipboard.writeText(text).then(() => toast("اتنسخ: " + text), () => toast(text));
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
setInterval(refresh, 1200);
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

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
            return
        if path == "/api/state":
            self._json(self.app.state())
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
                self._json({"files": self.app.ftp_list(payload.get("peer"))})
            elif path == "/api/disconnect":
                payload = self._payload()
                self._json(self.app.disconnect(payload.get("peer")))
            elif path == "/api/open":
                payload = self._payload()
                self._json(self.app.open_file(payload.get("path")))
            elif path == "/api/ftp/pullall":
                payload = self._payload()
                self._json(self.app.ftp_pullall(payload.get("peer")))
            elif path == "/api/ftp/get":
                payload = self._payload()
                local = self.app.ftp_get(payload.get("peer"), payload.get("path") or "")
                self._json({"ok": True, "name": os.path.basename(local), "path": local})
            else:
                self._json({"error": "not found"}, 404)
        except LookupError as exc:
            self._json({"error": str(exc)}, 400)
        except core.ftplib.all_errors as exc:
            self._json({"error": core.ftp_hint(exc)}, 400)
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
        server.server_close()
        app.stop_ftp()
        app.discovery.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
