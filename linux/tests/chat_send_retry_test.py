#!/usr/bin/env python3
"""A message to a phone whose link went quiet is sent, not handed back as a failure.

A phone that sleeps or moves to another Wi-Fi leaves a socket the laptop still
believes in: nothing is wrong until something is written to it. The send then failed
and the window showed an error, and the message he typed was gone - the classic
"sometimes it does not send".

The fix is one fresh link and one retry. This drives the send path directly with a
link that dies on the first write, so the retry is exercised every run instead of
depending on catching a real phone asleep.

Run:  python3 linux/tests/chat_send_retry_test.py
"""

import importlib.machinery
import importlib.util
import os
import sys
import threading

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


core = load("qareeb", os.path.join(LINUX, "qareeb.py"))
gui = load("qareeb_gui", os.path.join(LINUX, "qareeb_gui.py"))

source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
check("a failed write renews the link and tries once more",
      "def _renew_link" in source and "except (OSError, core.ProtocolError):" in source)


class DeadConn:
    def __init__(self, name="Pixel 8"):
        self.peer_name = name
        self.closed = False
        self.port = 1000
        self.host = "127.0.0.1"

    def close(self):
        self.closed = True


class GoodConn(DeadConn):
    pass


class FakeClient:
    """A client whose first link dies on the first write, like a phone asleep."""

    def __init__(self, fail_times=1, fail_always=False):
        self.conns = {}
        self.lock = threading.Lock()
        self.fail_times = fail_times
        self.fail_always = fail_always
        self.writes = []
        self.dials = 0

    def connect(self, peer):
        self.dials += 1
        conn = GoodConn()
        self.conns[peer["id"]] = conn
        return conn

    def send_text(self, conn, text):
        if self.fail_always or self.fail_times > 0:
            if not self.fail_always:
                self.fail_times -= 1
            raise OSError("the link went quiet")
        self.writes.append((id(conn), text))


def build(fake):
    app = gui.App.__new__(gui.App)
    app.client = fake
    app.lock = threading.RLock()
    app.log = []
    app.chats = {}
    app.peer_names = {"dev-phone": "Pixel 8"}
    app.text_log = []
    app.seen_texts = set()
    app.registry = None
    app.find_peer = lambda peer_id: {"id": peer_id, "name": "Pixel 8",
                                     "host": "127.0.0.1", "port": 2222}
    return app


# 1. the link is dead when the message is written: one retry, and it goes.
fake = FakeClient()
fake.conns["dev-phone"] = DeadConn()
app = build(fake)
dead = fake.conns["dev-phone"]
result = app.send_text("dev-phone", "السلام عليكم")
check("the message is sent on the second link", len(fake.writes) == 1, fake.writes)
check("and the dead link was closed and dropped", dead.closed and dead not in fake.conns.values(),
      {"closed": dead.closed, "conns": list(fake.conns)})
check("the window says it renewed the link",
      any("رابط" in (entry.get("text") or "") for entry in app.log),
      [entry.get("text") for entry in app.log])
check("and the chat gets exactly one copy of it",
      len([m for m in app.chats.get("dev-phone", []) if m.get("kind") == "text"]) == 1,
      app.chats.get("dev-phone"))
check("the caller is told it went", (result or {}).get("ok") is True, result)

# 2. a healthy link is not touched: no extra dial, no extra copy.
fake = FakeClient(fail_times=0)
fake.conns["dev-phone"] = GoodConn()
app = build(fake)
app.send_text("dev-phone", "تمام")
check("a healthy link sends once and dials nothing", len(fake.writes) == 1 and fake.dials == 0,
      {"writes": fake.writes, "dials": fake.dials})

# 3. when even the new link fails, he hears about it and no message is invented.
fake = FakeClient(fail_always=True)
fake.conns["dev-phone"] = DeadConn()
app = build(fake)
raised = None
try:
    app.send_text("dev-phone", "مش هتوصل")
except OSError as exc:
    raised = str(exc)
check("a message that really cannot go raises instead of pretending", raised is not None, raised)
check("and nothing is put in the chat", not app.chats.get("dev-phone"), app.chats.get("dev-phone"))

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
