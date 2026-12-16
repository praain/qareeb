#!/usr/bin/env python3
"""Interop test for the Qareeb Linux client.

The "phone" side here is written independently of qareeb.py, straight from the
Kotlin in app/src/main/java/com/qareeb/app/core/{Wire,Discovery,Lan}.kt, so the
test checks the wire format rather than two copies of the same mistake.

Run:  python3 linux/tests/interop_test.py
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT = os.path.join(os.path.dirname(HERE), "qareeb.py")
MAGIC = b"QRB1"
HELLO, TEXT, FILE_START, FILE_CHUNK, FILE_END, FILE_REJECT = 1, 2, 3, 4, 5, 12
CALL_INVITE, CALL_DECLINE = 8, 10

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (("  -- " + detail) if detail and not ok else ""))


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_frame(sock, ftype, payload=b"", flags=0):
    sock.sendall(MAGIC + bytes((ftype, flags)) + len(payload).to_bytes(4, "big") + payload)


def send_json(sock, ftype, obj):
    send_frame(sock, ftype, json.dumps(obj, separators=(",", ":")).encode("utf-8"))


def read_frame(sock):
    header = recv_exact(sock, 10)
    if header is None:
        return None
    assert header[:4] == MAGIC, "bad magic %r" % header[:4]
    length = int.from_bytes(header[6:10], "big")
    payload = recv_exact(sock, length) if length else b""
    return header[4], payload, header


def start_client(args, wait_for=None, timeout=15):
    proc = subprocess.Popen([sys.executable, CLIENT] + args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines = []

    def pump():
        for line in proc.stdout:
            lines.append(line)
    threading.Thread(target=pump, daemon=True).start()
    if wait_for:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for line in lines:
                if wait_for in line:
                    return proc, lines
            time.sleep(0.05)
        raise RuntimeError("client never printed %r; output:\n%s" % (wait_for, "".join(lines)))
    return proc, lines


def phone_handshake(sock, my_id="phone0001", my_name="هاتف سارة", my_port=1234, expect_hello_first=True):
    if expect_hello_first:
        frame = read_frame(sock)
        assert frame and frame[0] == HELLO, "phone expected HELLO first, got %r" % (frame,)
        hello = json.loads(frame[1].decode())
    else:
        hello = {}
    send_json(sock, HELLO, {"id": my_id, "name": my_name, "port": my_port})
    return hello


def test_beacon_sent():
    """Our beacon must be the JSON the Android receiveLoop parses."""
    listen = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen.bind(("", 47822))
    listen.settimeout(6)
    proc, _ = start_client(["devices", "--beacon-port", "47822", "--beacon-bind", "0",
                            "--name", "لابتوب إبراهيم", "--timeout", "3"], wait_for=None)
    got = None
    try:
        data, addr = listen.recvfrom(4096)
        got = json.loads(data.decode())
    except socket.timeout:
        pass
    proc.wait(timeout=10)
    listen.close()
    ok = bool(got) and got.get("id") and got.get("name") == "لابتوب إبراهيم" and int(got.get("port", 0)) >= 0
    check("beacon is the app's JSON {id,name,port} and carries the device name", ok, repr(got))


def test_beacon_received():
    """A beacon from the phone must show up in `qareeb devices`."""
    proc, lines = start_client(["devices", "--timeout", "6"], wait_for="looking for")
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    payload = json.dumps({"id": "phone0001", "name": "هاتف سارة", "port": 45678}).encode()
    for _ in range(6):
        sender.sendto(payload, ("127.0.0.1", 47821))
        time.sleep(0.2)
    proc.wait(timeout=15)
    sender.close()
    out = "".join(lines)
    check("`devices` lists a phone that beacons", "هاتف سارة" in out and "45678" in out, out)


def test_receive_text_and_file():
    """Phone connects to our server, sends a message and a file."""
    workdir = tempfile.mkdtemp()
    proc, lines = start_client(["serve", "--timeout", "25", "--dir", workdir], wait_for="listening on TCP")
    port = int(re.search(r"listening on TCP (\d+)", "".join(lines)).group(1))
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    hello = phone_handshake(sock)
    check("our HELLO carries id, name and port",
          bool(hello.get("id")) and bool(hello.get("name")) and isinstance(hello.get("port"), int), repr(hello))

    send_json(sock, TEXT, {"id": "m1", "text": "أهلاً من الموبايل", "ts": int(time.time() * 1000)})
    blob = os.urandom(70000)
    send_json(sock, FILE_START, {"id": "t1", "name": "صورة تجربة.bin", "size": len(blob),
                                 "mime": "application/octet-stream"})
    for i in range(0, len(blob), 32768):
        send_frame(sock, FILE_CHUNK, blob[i:i + 32768])
    send_frame(sock, FILE_END, b"t1")
    time.sleep(1.0)

    out = "".join(lines)
    check("incoming text is printed with the phone's name", "أهلاً من الموبايل" in out and "هاتف سارة" in out, out)
    saved = [os.path.join(workdir, f) for f in os.listdir(workdir)] if os.path.isdir(workdir) else []
    same = bool(saved) and hashlib.sha256(open(saved[0], "rb").read()).hexdigest() == hashlib.sha256(blob).hexdigest()
    check("incoming file is saved byte for byte", same, str(saved))

    send_json(sock, CALL_INVITE, {"port": 5000})
    frame = read_frame(sock)
    check("a call invite is declined instead of left ringing", bool(frame) and frame[0] == CALL_DECLINE, repr(frame))
    sock.close()
    proc.wait(timeout=35)


def test_send_text_and_file():
    """Our client connects to the phone and sends a message and a file."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("", 0))
    server.listen(1)
    port = server.getsockname()[1]
    seen = {}

    def phone():
        sock, _ = server.accept()
        hello = phone_handshake(sock)
        seen["hello"] = hello
        frames = []
        payload = b""
        name = ""
        while True:
            frame = read_frame(sock)
            if frame is None:
                break
            ftype, body, header = frame
            if ftype == TEXT:
                seen["text"] = json.loads(body.decode())
                seen["text_raw"] = body
                seen["text_header"] = header
            elif ftype == FILE_START:
                seen["start"] = json.loads(body.decode())
                name = seen["start"]["name"]
            elif ftype == FILE_CHUNK:
                payload += body
            elif ftype == FILE_END:
                seen["end"] = body
                seen["payload"] = payload
                seen["name"] = name
                break
        sock.close()

    thread = threading.Thread(target=phone, daemon=True)
    thread.start()
    work = tempfile.mkdtemp()
    path = os.path.join(work, "تقرير.txt")
    blob = b"qareeb linux client test\n" * 3000
    open(path, "wb").write(blob)
    proc, lines = start_client(["send", "سلام من اللابتوب", "--to", "127.0.0.1:%d" % port,
                                "--file", path, "--beacon-bind", "0", "--timeout", "5"])
    proc.wait(timeout=25)
    thread.join(timeout=10)
    server.close()

    text = seen.get("text") or {}
    header = seen.get("text_header") or b""
    check("phone receives our TEXT frame with id, text and ts",
          text.get("text") == "سلام من اللابتوب" and text.get("id") and text.get("ts"), repr(text))
    check("frame header is QRB1 + type + flags 0 + big-endian length",
          header[:4] == b"QRB1" and header[4] == TEXT and header[5] == 0
          and int.from_bytes(header[6:10], "big") == len(seen.get("text_raw") or b""),
          repr(header))
    check("phone receives FILE_START with id/name/size/mime",
          (seen.get("start") or {}).get("size") == len(blob)
          and (seen.get("start") or {}).get("mime", "").startswith("text/plain"), repr(seen.get("start")))
    check("phone receives the file unchanged and FILE_END carries the transfer id",
          seen.get("payload") == blob and seen.get("end", b"").decode() == (seen.get("start") or {}).get("id"),
          "end=%r" % (seen.get("end"),))
    check("sent file keeps its name", seen.get("name") == "تقرير.txt", repr(seen.get("name")))


def test_file_reject_is_reported():
    """When the phone refuses a file, our client says so."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def phone():
        sock, _ = server.accept()
        phone_handshake(sock)
        while True:
            frame = read_frame(sock)
            if frame is None:
                return
            if frame[0] == FILE_START:
                transfer = json.loads(frame[1].decode())["id"]
                send_json(sock, FILE_REJECT, {"id": transfer})
            if frame[0] == FILE_END:
                time.sleep(0.5)
                sock.close()
                return

    threading.Thread(target=phone, daemon=True).start()
    work = tempfile.mkdtemp()
    path = os.path.join(work, "blocked.bin")
    open(path, "wb").write(b"x" * 5000)
    proc, lines = start_client(["file", path, "--to", "127.0.0.1:%d" % port,
                                "--beacon-bind", "0", "--timeout", "5"])
    proc.wait(timeout=20)
    server.close()
    out = "".join(lines)
    check("a refused file is reported, not silently dropped", "refused the file" in out, out)


def free_port():
    sock = socket.socket()
    sock.bind(("", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_line(lines, text, seconds=8):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(text in line for line in lines):
            return True
        time.sleep(0.05)
    return False


def test_ftp_server():
    """The FTP server on port 2221 must work with a real FTP client (curl)."""
    import shutil as _shutil
    root = tempfile.mkdtemp()
    open(os.path.join(root, "hello.txt"), "wb").write(b"hello from the laptop\n")
    blob = os.urandom(150000)
    open(os.path.join(root, "big.bin"), "wb").write(blob)
    os.makedirs(os.path.join(root, "sub"), exist_ok=True)
    port = free_port()
    proc, lines = start_client(["ftp", "--dir", root, "--ftp-port", str(port)], wait_for="Qareeb FTP serving")

    arabic = os.path.join(root, "تقرير نهائي.txt")
    open(arabic, "wb").write(b"arabic name\n")
    ftplib_ok = False
    try:
        import ftplib as _ftplib
        client = _ftplib.FTP(encoding="utf-8")
        client.connect("127.0.0.1", port, timeout=10)
        client.login()
        listed = []
        client.retrlines("LIST -a", listed.append)
        client.storbinary("STOR ملف مرفوع.txt", open(os.path.join(root, "hello.txt"), "rb"))
        names = sorted(client.nlst())
        ftplib_ok = (sorted(["big.bin", "hello.txt", "sub", "تقرير نهائي.txt", "ملف مرفوع.txt"]) == names
                     and client.size("big.bin") == len(blob)
                     and any("تقرير نهائي.txt" in line for line in listed)
                     and os.path.isfile(os.path.join(root, "ملف مرفوع.txt")))
        client.quit()
    except Exception as exc:
        ftplib_ok = False
        lines.append("ftplib: %r" % (exc,))

    curl = _shutil.which("curl")
    curl_ok = True
    if curl:
        listing = subprocess.run([curl, "-s", "--max-time", "15", "ftp://127.0.0.1:%d/" % port],
                                 capture_output=True, text=True).stdout
        up = tempfile.NamedTemporaryFile(delete=False)
        up.write(b"uploaded by curl\n")
        up.close()
        subprocess.run([curl, "-s", "--max-time", "15", "-T", up.name,
                        "ftp://127.0.0.1:%d/from_curl.txt" % port], capture_output=True)
        out = tempfile.NamedTemporaryFile(delete=False)
        out.close()
        subprocess.run([curl, "-s", "--max-time", "15", "ftp://127.0.0.1:%d/big.bin" % port,
                        "-o", out.name], capture_output=True)
        curl_ok = ("hello.txt" in listing and "big.bin" in listing
                   and open(os.path.join(root, "from_curl.txt"), "rb").read() == b"uploaded by curl\n"
                   and open(out.name, "rb").read() == blob)
    proc.kill()
    proc.wait(timeout=10)
    check("FTP server lists files (ftplib)", ftplib_ok, "".join(lines))
    check("FTP server uploads and downloads with curl", curl_ok, "".join(lines))


def test_ftp_commands():
    """qareeb put / get / ls talk to a phone's FTP server on 2221."""
    phone_dir = tempfile.mkdtemp()
    open(os.path.join(phone_dir, "onphone.txt"), "wb").write(b"from the phone\n")
    port = free_port()
    server, lines = start_client(["ftp", "--dir", phone_dir, "--ftp-port", str(port)],
                                 wait_for="Qareeb FTP serving")
    out_dir = tempfile.mkdtemp()
    local = os.path.join(tempfile.mkdtemp(), "report.txt")
    open(local, "wb").write(b"report body\n" * 100)

    target = "127.0.0.1:1"
    put = subprocess.run([sys.executable, CLIENT, "put", local, "--to", target,
                          "--ftp-port", str(port), "--beacon-bind", "0"],
                         capture_output=True, text=True, timeout=30)
    stored = os.path.join(phone_dir, "report.txt")
    ls = subprocess.run([sys.executable, CLIENT, "ls", "--to", target, "--ftp-port", str(port),
                         "--beacon-bind", "0"], capture_output=True, text=True, timeout=30)
    get = subprocess.run([sys.executable, CLIENT, "get", "onphone.txt", "--to", target,
                          "--ftp-port", str(port), "--out", out_dir, "--beacon-bind", "0"],
                         capture_output=True, text=True, timeout=30)
    fetched = os.path.join(out_dir, "onphone.txt")
    auto = subprocess.run([sys.executable, CLIENT, "file", local, "--to", target,
                           "--ftp-port", str(port), "--beacon-bind", "0"],
                          capture_output=True, text=True, timeout=30)
    server.kill()
    server.wait(timeout=10)
    check("`qareeb put` uploads to the phone's FTP",
          os.path.isfile(stored) and open(stored, "rb").read() == b"report body\n" * 100,
          put.stdout + put.stderr)
    check("`qareeb ls` lists the phone's FTP folder", "onphone.txt" in ls.stdout, ls.stdout + ls.stderr)
    check("`qareeb file` picks FTP when the phone offers it",
          "over FTP" in auto.stdout, auto.stdout + auto.stderr)
    check("`qareeb get` downloads from the phone's FTP",
          os.path.isfile(fetched) and open(fetched, "rb").read() == b"from the phone\n",
          get.stdout + get.stderr)


def test_ftp_login():
    """A PIN-protected FTP server refuses strangers and lets the right PIN in."""
    root = tempfile.mkdtemp()
    port = free_port()
    server, lines = start_client(["ftp", "--dir", root, "--ftp-port", str(port),
                                  "--ftp-user", "qareeb", "--ftp-password", "4321"],
                                 wait_for="Qareeb FTP serving")
    local = os.path.join(tempfile.mkdtemp(), "pinned.txt")
    open(local, "wb").write(b"with the pin\n")
    target = "127.0.0.1:1"
    without = subprocess.run([sys.executable, CLIENT, "put", local, "--to", target,
                              "--ftp-port", str(port), "--beacon-bind", "0"],
                             capture_output=True, text=True, timeout=30)
    with_pin = subprocess.run([sys.executable, CLIENT, "put", local, "--to", target,
                               "--ftp-port", str(port), "--login", "4321", "--beacon-bind", "0"],
                              capture_output=True, text=True, timeout=30)
    server.kill()
    server.wait(timeout=10)
    check("a PIN-protected FTP refuses a client without the PIN and says how to give it",
          "530" in without.stdout and "--login" in without.stdout, without.stdout + without.stderr)
    check("the right PIN uploads", os.path.isfile(os.path.join(root, "pinned.txt")),
          with_pin.stdout + with_pin.stderr)


def test_chat_console():
    """The interactive console: pick a device, type a message, get a reply."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("", 0))
    server.listen(1)
    port = server.getsockname()[1]
    seen = {}

    def phone():
        sock, _ = server.accept()
        phone_handshake(sock)
        while True:
            frame = read_frame(sock)
            if frame is None:
                return
            if frame[0] == TEXT:
                seen["text"] = json.loads(frame[1].decode()).get("text")
                send_json(sock, TEXT, {"id": "m2", "text": "رد من الموبايل", "ts": int(time.time() * 1000)})
                return

    threading.Thread(target=phone, daemon=True).start()
    proc = subprocess.Popen([sys.executable, CLIENT, "chat", "--beacon-bind", "0", "--timeout", "5"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    lines = []
    threading.Thread(target=lambda: [lines.append(line) for line in proc.stdout], daemon=True).start()

    def wait_for(text, seconds=8):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if any(text in line for line in lines):
                return True
            time.sleep(0.05)
        return False

    wait_for("waiting for the phone")
    proc.stdin.write("/to 127.0.0.1:%d\n" % port)
    proc.stdin.flush()
    ok_to = wait_for("now talking to")
    proc.stdin.write("سلام من اللابتوب\n")
    proc.stdin.flush()
    ok_reply = wait_for("رد من الموبايل")
    proc.stdin.write("/quit\n")
    proc.stdin.flush()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    server.close()
    out = "".join(lines)
    check("console connects to a chosen device and shows both sides",
          ok_to and ok_reply and "me: سلام من اللابتوب" in out and seen.get("text") == "سلام من اللابتوب", out)


def test_avahi_parser():
    sys.path.insert(0, os.path.dirname(HERE))
    import qareeb
    sample = ('=;eth0;IPv4;qareeb-3f9a1c;_qareeb._tcp;local;parrot.local;192.168.1.42;41234;'
              '"id"="3f9a1c77aa";"name"="هاتف سارة"\n'
              '+;eth0;IPv4;qareeb-3f9a1c;_qareeb._tcp;local\n')
    peers = qareeb.parse_avahi(sample)
    ok = len(peers) == 1 and peers[0]["id"] == "3f9a1c77aa" and peers[0]["port"] == 41234 \
        and peers[0]["host"] == "192.168.1.42" and peers[0]["name"] == "هاتف سارة"
    check("avahi-browse output parses into a peer", ok, repr(peers))


if __name__ == "__main__":
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    tests = [test_avahi_parser, test_beacon_sent, test_beacon_received,
             test_receive_text_and_file, test_send_text_and_file, test_file_reject_is_reported,
             test_chat_console, test_ftp_server, test_ftp_commands, test_ftp_login]
    for test in tests:
        if only and only not in test.__name__:
            continue
        try:
            test()
        except Exception as exc:
            check(test.__name__, False, "%s: %s" % (type(exc).__name__, exc))
    failed = [name for name, ok, _ in results if not ok]
    print("\n%d checks, %d failed" % (len(results), len(failed)))
    sys.exit(1 if failed else 0)
