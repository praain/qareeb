#!/usr/bin/env python3
"""Pairing key test: a signed command is genuine, fresh and used once.

The key is made at pairing and shared. Every administrative command is signed
over its own content, its time and a one-time number, so a captured command
cannot be edited or sent again.

Run:  python3 linux/tests/pairing_key_test.py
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


def load_module(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(LINUX, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


secure = load_module("qareeb_secure", "qareeb_secure.py")

key = secure.new_pair_key()
other_key = secure.new_pair_key()
check("a pairing key is 32 random bytes, hex", len(key) == 64 and key != other_key, len(key))

command = {"action": "rename", "id": "dev-phone", "name": "Ibrahim phone"}
signed = secure.sign(key, "device", command)
ok, reason = secure.verify(key, "device", command, signed["sig"], signed["ts"], signed["nonce"])
check("a command signed with the pairing key verifies", ok is True, reason)

ok, reason = secure.verify(other_key, "device", command, signed["sig"], signed["ts"],
                           signed["nonce"])
check("a command signed with another key does not", ok is False and reason == "signature", reason)

tampered = dict(command, name="Something else")
ok, reason = secure.verify(key, "device", tampered, signed["sig"], signed["ts"], signed["nonce"])
check("editing the command breaks the signature", ok is False and reason == "signature", reason)

ok, reason = secure.verify(key, "call", command, signed["sig"], signed["ts"], signed["nonce"])
check("using the signature for a different action breaks it",
      ok is False and reason == "signature", reason)

seen = set()
first_ok, _ = secure.verify(key, "device", command, signed["sig"], signed["ts"],
                            signed["nonce"], seen=seen)
second_ok, second_reason = secure.verify(key, "device", command, signed["sig"], signed["ts"],
                                         signed["nonce"], seen=seen)
check("the first use is accepted", first_ok is True)
check("the same signed command cannot be used twice",
      second_ok is False and second_reason == "replay", second_reason)

old = secure.sign(key, "device", command, ts=int(time.time()) - 3600)
ok, reason = secure.verify(key, "device", command, old["sig"], old["ts"], old["nonce"])
check("an old command is refused", ok is False and reason == "stale", reason)

future = secure.sign(key, "device", command, ts=int(time.time()) + 3600)
ok, reason = secure.verify(key, "device", command, future["sig"], future["ts"], future["nonce"])
check("a command from the future is refused too", ok is False and reason == "stale", reason)

ok, reason = secure.verify("", "device", command, signed["sig"], signed["ts"], signed["nonce"])
check("with no pairing key nothing verifies", ok is False and reason == "no pairing key", reason)

ok, reason = secure.verify(key, "device", command, "", signed["ts"], signed["nonce"])
check("an unsigned command is refused", ok is False and reason == "unsigned", reason)

empty_payload = {}
signed_empty = secure.sign(key, "ping", empty_payload)
ok, reason = secure.verify(key, "ping", empty_payload, signed_empty["sig"], signed_empty["ts"],
                           signed_empty["nonce"])
check("a command with no fields still signs and verifies", ok is True, reason)

unicode_payload = {"name": "موبايل إبراهيم"}
signed_unicode = secure.sign(key, "device", unicode_payload)
ok, reason = secure.verify(key, "device", unicode_payload, signed_unicode["sig"],
                           signed_unicode["ts"], signed_unicode["nonce"])
check("an Arabic name signs and verifies the same way", ok is True, reason)

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
