#!/usr/bin/env python3
"""End-to-end check: two Qareeb Linux clients on one machine.

Installs the client into a throwaway HOME with the shipped installer, then runs
two instances that must find each other over the UDP beacon, swap messages and
files both ways, and serve and consume FTP on 2221 (and a second port).

Run:  python3 linux/tests/two_instances.py
"""

import json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time

BASE = tempfile.mkdtemp(prefix="qareeb-e2e-")
CLIENT_SRC = os.path.dirname(os.path.abspath(__file__)) + "/.."
checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-1200:]))


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def start(cmd, env, cwd=None):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, env=env, cwd=cwd, stdin=subprocess.PIPE)
    lines = []
    threading.Thread(target=lambda: [lines.append(l) for l in proc.stdout], daemon=True).start()
    return proc, lines


def wait_for(lines, text, seconds=12):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(text in line for line in lines):
            return True
        time.sleep(0.05)
    return False


def say_to(proc, text):
    proc.stdin.write(text + "\n")
    proc.stdin.flush()


base = fresh(BASE)
clean_home = fresh(os.path.join(base, "clean-home"))

env_clean = dict(os.environ, HOME=clean_home)
inst = subprocess.run(["/bin/sh", os.path.join(CLIENT_SRC, "install.sh")], capture_output=True,
                      text=True, env=env_clean)
binary = os.path.join(clean_home, ".local", "bin", "qareeb")
check("install.sh installs to ~/.local/bin in a clean HOME",
      inst.returncode == 0 and os.path.isfile(binary) and os.access(binary, os.X_OK),
      inst.stdout + inst.stderr)
ver = subprocess.run([binary, "--version"], capture_output=True, text=True, env=env_clean)
# The version lives in the source, not in this test: read it, so a release bump
# never turns this into a false failure.
source = open(os.path.join(CLIENT_SRC, "qareeb.py"), encoding="utf-8").read()
wanted = re.search(r'^VERSION\s*=\s*"([^"]+)"', source, re.M)
wanted = "qareeb " + (wanted.group(1) if wanted else "?")
check("installed binary runs and reports its version", ver.stdout.strip() == wanted,
      (ver.stdout + ver.stderr, wanted))

home_a = fresh(os.path.join(base, "home-a"))
home_b = fresh(os.path.join(base, "home-b"))
home_c = fresh(os.path.join(base, "home-c"))
dir_a = fresh(os.path.join(base, "files-a"))
dir_b = fresh(os.path.join(base, "files-b"))
env_a = dict(os.environ, HOME=home_a)
env_b = dict(os.environ, HOME=home_b)
env_c = dict(os.environ, HOME=home_c)

a, a_lines = start([binary, "chat", "--name", "لابتوب أ", "--dir", dir_a], env_a)
b, b_lines = start([binary, "chat", "--name", "لابتوب ب", "--dir", dir_b, "--ftp-port", "2222"], env_b)
check("instance A starts", wait_for(a_lines, "waiting for the phone"))
check("instance B starts", wait_for(b_lines, "waiting for the phone"))

say_to(a, "/devices")
check("A discovers B over the UDP beacon", wait_for(a_lines, "لابتوب ب"))
say_to(b, "/devices")
check("B discovers A over the UDP beacon", wait_for(b_lines, "لابتوب أ"))

say_to(a, "/to لابتوب ب")
check("A connects to B by name", wait_for(a_lines, "now talking to لابتوب ب"))
say_to(a, "مرحبا من اللابتوب الأول")
check("B receives A's message", wait_for(b_lines, "[لابتوب أ] مرحبا من اللابتوب الأول"))
say_to(b, "/to لابتوب أ")
check("B connects back to A", wait_for(b_lines, "now talking to لابتوب أ"))
say_to(b, "رد من اللابتوب التاني")
check("A receives B's reply", wait_for(a_lines, "[لابتوب ب] رد من اللابتوب التاني"))

blob_a = os.urandom(120000)
path_a = os.path.join(base, "from-a.bin")
open(path_a, "wb").write(blob_a)
say_to(a, "/file " + path_a)
ok = wait_for(b_lines, "saved from-a.bin", 25)
saved = [os.path.join(dir_b, f) for f in os.listdir(dir_b)]
check("A sends a file and B saves it byte for byte",
      ok and saved and open(saved[0], "rb").read() == blob_a, "".join(b_lines[-12:]))

blob_b = os.urandom(90000)
path_b = os.path.join(base, "from-b.bin")
open(path_b, "wb").write(blob_b)
say_to(b, "/file " + path_b)
ok = wait_for(a_lines, "saved from-b.bin", 25)
saved = [os.path.join(dir_a, f) for f in os.listdir(dir_a)]
check("B sends a file and A saves it byte for byte",
      ok and saved and open(saved[0], "rb").read() == blob_b, "".join(a_lines[-12:]))

up = os.path.join(base, "curl-up.txt")
open(up, "wb").write(b"uploaded by curl\n")
subprocess.run(["curl", "-s", "--max-time", "15", "-T", up, "ftp://127.0.0.1:2221/curl-up.txt"],
               capture_output=True, text=True)
listing = subprocess.run(["curl", "-s", "--max-time", "15", "ftp://127.0.0.1:2221/"],
                         capture_output=True, text=True).stdout
out = os.path.join(base, "curl-down.txt")
subprocess.run(["curl", "-s", "--max-time", "15", "ftp://127.0.0.1:2221/curl-up.txt", "-o", out],
               capture_output=True)
check("A's FTP on 2221 takes an upload from curl and lists it",
      "curl-up.txt" in listing and os.path.isfile(os.path.join(dir_a, "curl-up.txt")), listing)
check("A's FTP serves the file back unchanged",
      os.path.isfile(out) and open(out, "rb").read() == b"uploaded by curl\n")

payload = os.path.join(base, "to-b.txt")
open(payload, "wb").write(b"put over ftp\n")
put = subprocess.run([binary, "put", payload, "--to", "127.0.0.1:1", "--ftp-port", "2222"],
                     capture_output=True, text=True, env=env_c)
ls = subprocess.run([binary, "ls", "--to", "127.0.0.1:1", "--ftp-port", "2222"],
                    capture_output=True, text=True, env=env_c)
getdir = fresh(os.path.join(base, "got"))
get = subprocess.run([binary, "get", "to-b.txt", "--to", "127.0.0.1:1", "--ftp-port", "2222",
                      "--out", getdir], capture_output=True, text=True, env=env_c)
check("qareeb put uploads to B's FTP", os.path.isfile(os.path.join(dir_b, "to-b.txt")),
      put.stdout + put.stderr)
check("qareeb ls lists B's FTP folder", "to-b.txt" in ls.stdout, ls.stdout + ls.stderr)
check("qareeb get downloads from B's FTP",
      os.path.isfile(os.path.join(getdir, "to-b.txt"))
      and open(os.path.join(getdir, "to-b.txt"), "rb").read() == b"put over ftp\n",
      get.stdout + get.stderr)

devices = subprocess.run([binary, "devices", "--timeout", "6"], capture_output=True, text=True, env=env_c)
check("qareeb devices lists both running instances",
      "لابتوب أ" in devices.stdout and "لابتوب ب" in devices.stdout, devices.stdout)
one = subprocess.run([binary, "send", "رسالة سريعة", "--to", "لابتوب ب", "--timeout", "8"],
                     capture_output=True, text=True, env=env_c)
check("qareeb send finds B by name and delivers", wait_for(b_lines, "رسالة سريعة", 10),
      one.stdout + one.stderr)
one_file = subprocess.run([binary, "file", path_b, "--to", "لابتوب ب", "--timeout", "8"],
                          capture_output=True, text=True, env=env_c)
check("qareeb file delivers a file one-shot", "sent" in one_file.stdout,
      one_file.stdout + one_file.stderr)

say_to(a, "/quit")
say_to(b, "/quit")
for proc in (a, b):
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

failed = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
