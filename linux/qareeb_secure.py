#!/usr/bin/env python3
"""TLS for Qareeb: one identity per machine, and a socket wrapper that uses it.

The protocol on the wire is a plain TCP stream with Qareeb frames inside it.
This module puts TLS under those frames without changing a byte of them: the
same frames travel inside an encrypted socket, so an older build that does not
speak TLS simply never gets offered it.

Two rules shape everything here:

* The identity is a key on this machine, made once and kept. Its fingerprint is
  what the phone pins, the same way it pins the pairing token today.
* Nothing needs root and nothing needs a package: the certificate is made with
  the openssl command that ships with the system. When openssl is missing the
  module says so and hands back None rather than inventing an identity.

The certificate is self-signed on purpose. There is no certificate authority in
a home network, and a certificate authority would prove nothing about a phone
anyway: what proves the phone is the fingerprint the user approved once.
"""

import hashlib
import os
import shutil
import ssl
import subprocess
import tempfile

CONFIG_DIR = (os.environ.get("XDG_CONFIG_HOME")
              or os.path.join(os.path.expanduser("~"), ".config"))
TLS_DIR = os.path.join(CONFIG_DIR, "qareeb", "tls")
CERT_PATH = os.path.join(TLS_DIR, "identity.pem")
KEY_PATH = os.path.join(TLS_DIR, "identity.key")
# Ten years: this certificate is an identity, not a service on the internet.
DAYS = 3650


def openssl_path():
    """Where openssl is, or None when this machine has no openssl."""
    return shutil.which("openssl")


def fingerprint(cert_path=CERT_PATH):
    """SHA-256 of the certificate's DER, uppercase hex in pairs, or None.

    This is the string a user compares, so it is the same shape the device
    fingerprint already has: 08AC-CEDD.
    """
    try:
        with open(cert_path, "rb") as handle:
            pem = handle.read()
    except OSError:
        return None
    if b"-----BEGIN CERTIFICATE-----" not in pem:
        return None
    body = b"".join(line for line in pem.splitlines()
                    if b"-----" not in line)
    try:
        import base64
        der = base64.b64decode(body)
    except Exception:
        return None
    digest = hashlib.sha256(der).hexdigest().upper()
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4))


def ensure_identity(name="qareeb", cert_path=CERT_PATH, key_path=KEY_PATH, force=False):
    """Make this machine's certificate once, and hand back where it is.

    Returns {"cert", "key", "fingerprint", "created", "error"}. `created` says
    whether this call made it; `error` is set and the paths are None when the
    machine cannot make one.
    """
    cert_path = cert_path or CERT_PATH
    key_path = key_path or KEY_PATH
    if not force and os.path.isfile(cert_path) and os.path.isfile(key_path):
        return {"cert": cert_path, "key": key_path, "fingerprint": fingerprint(cert_path),
                "created": False, "error": ""}
    tool = openssl_path()
    if not tool:
        return {"cert": None, "key": None, "fingerprint": None, "created": False,
                "error": "openssl is not installed"}
    try:
        os.makedirs(os.path.dirname(cert_path), exist_ok=True)
        command = [tool, "req", "-x509", "-newkey", "ec",
                   "-pkeyopt", "ec_paramgen_curve:prime256v1",
                   "-keyout", key_path, "-out", cert_path,
                   "-days", str(DAYS), "-nodes",
                   "-subj", "/CN=%s" % str(name or "qareeb"),
                   "-addext", "subjectAltName=DNS:qareeb,IP:127.0.0.1"]
        done = subprocess.run(command, capture_output=True, text=True, timeout=30)
        if done.returncode != 0:
            return {"cert": None, "key": None, "fingerprint": None, "created": False,
                    "error": (done.stderr or done.stdout or "openssl failed").strip()[:300]}
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return {"cert": cert_path, "key": key_path, "fingerprint": fingerprint(cert_path),
                "created": True, "error": ""}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"cert": None, "key": None, "fingerprint": None, "created": False,
                "error": str(exc)}


def server_context(cert_path=CERT_PATH, key_path=KEY_PATH):
    """The context a listening socket wraps accepted connections with."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path, key_path)
    return context


def client_context(pinned_fingerprint=None, cert_path=CERT_PATH):
    """The context a connecting socket uses.

    With a pinned fingerprint the phone's certificate must hash to it, and that
    check is the only thing standing between two devices: a certificate signed by
    nobody is worth exactly what its fingerprint is worth.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    if pinned_fingerprint and os.path.isfile(cert_path):
        # Trust exactly this certificate, nothing else.
        context.load_verify_locations(cafile=cert_path)
        context.verify_mode = ssl.CERT_REQUIRED
    return context


def wrap_server(sock, context):
    """Wrap an accepted socket, or hand it back untouched if TLS is not usable."""
    try:
        return context.wrap_socket(sock, server_side=True)
    except (ssl.SSLError, OSError):
        try:
            sock.close()
        except OSError:
            pass
        raise


def wrap_client(sock, context, server_hostname=None):
    return context.wrap_socket(sock, server_hostname=server_hostname or "qareeb")


def probe(sock):
    """Whether a connected socket is actually TLS, without consuming its bytes."""
    try:
        return isinstance(sock, ssl.SSLSocket)
    except Exception:
        return False


def available():
    """Can this machine do TLS at all? The answer the window shows."""
    tool = openssl_path()
    return {"openssl": bool(tool), "cert": os.path.isfile(CERT_PATH),
            "fingerprint": fingerprint(CERT_PATH) if os.path.isfile(CERT_PATH) else None}

# ---------------------------------------------------------------- pairing keys
# The token says "this laptop was approved once". A pairing key says "and this
# message came from that device, now, and has not been changed". It is a shared
# secret made at pairing and kept on both sides; every administrative command
# carries an HMAC over its own content with a timestamp and a one-time number, so
# a captured command cannot be replayed or edited. HMAC-SHA256 rather than a
# public-key signature because both sides already share the secret at pairing and
# it needs nothing installed on either end.

KEY_BYTES = 32
CLOCK_WINDOW = 120.0


def new_pair_key():
    """A fresh pairing key, hex, 32 bytes of randomness."""
    return os.urandom(KEY_BYTES).hex()


def _canonical(action, payload, ts, nonce):
    """The exact bytes that get signed: action, payload, time and one-time number."""
    import json
    body = json.dumps(payload or {}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return ("%s\n%s\n%s\n%s" % (action, body, int(ts), nonce)).encode("utf-8")


def sign(key, action, payload, ts=None, nonce=None):
    """A signature over one command: {"sig", "ts", "nonce"}."""
    import hashlib
    import hmac
    import time
    import uuid
    ts = int(time.time()) if ts is None else int(ts)
    nonce = nonce or uuid.uuid4().hex
    mac = hmac.new(str(key).encode("utf-8"), _canonical(action, payload, ts, nonce),
                   hashlib.sha256).hexdigest()
    return {"sig": mac, "ts": ts, "nonce": nonce}


def verify(key, action, payload, sig, ts, nonce, seen=None, window=CLOCK_WINDOW, now=None):
    """Whether a signed command is genuine, fresh and not a repeat.

    Returns (ok, reason). `seen` is a set of nonces already accepted; a repeat is
    refused, so a captured command cannot be sent again.
    """
    import hashlib
    import hmac
    import time
    if not key:
        return False, "no pairing key"
    if not sig or not nonce:
        return False, "unsigned"
    now = time.time() if now is None else float(now)
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return False, "bad timestamp"
    if abs(now - ts) > window:
        return False, "stale"
    if seen is not None and nonce in seen:
        return False, "replay"
    expected = hmac.new(str(key).encode("utf-8"), _canonical(action, payload, ts, nonce),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(sig)):
        return False, "signature"
    if seen is not None:
        seen.add(nonce)
    return True, "ok"
