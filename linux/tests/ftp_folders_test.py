#!/usr/bin/env python3
"""Pulling from a phone whose FTP serves shared folders.

Android 0.2.14 stopped serving one flat folder: the top level is now the folders
its owner shared, and the files sit inside them. That breaks the old client in
two ways, and both are silent:

* a listing that returns bare names cannot say which entry is a folder, so the
  window offers to download a folder and never reaches a file inside it;
* "pull all" from the root finds no files at the top level and reports zero,
  which looks like a broken app rather than an empty folder.

This starts a real FTP server (the one in qareeb.py) over a tree shaped like the
phone's, then uses the same functions the window uses: list, list a folder,
download a file from inside it, pull everything, and refuse to climb out.

Run:  python3 linux/tests/ftp_folders_test.py
"""

import importlib.machinery
import importlib.util
import os
import sys
import tempfile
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


core = load_module("qareeb", "qareeb.py")

base = tempfile.mkdtemp(prefix="qareeb-ftp-")
root = os.path.join(base, "phone")
os.makedirs(os.path.join(root, "Camera"))
os.makedirs(os.path.join(root, "Downloads"))
os.makedirs(os.path.join(root, "Camera", "2026"))
for path, text in ((os.path.join(root, "Qareeb", "note.txt"), "from the app's own folder\n"),
                   (os.path.join(root, "صور العيد", "صورة 1.jpg"), "arabic with a space\n"),
                   (os.path.join(root, "Camera", "IMG 2.jpg"), "space in the name\n"),
                   (os.path.join(root, "Downloads", "IMG_1.jpg"), "the other IMG_1\n"),
                   (os.path.join(root, "Camera", "IMG_1.jpg"), "jpeg one\n"),
                   (os.path.join(root, "Camera", "IMG_2.jpg"), "jpeg two\n"),
                   (os.path.join(root, "Camera", "2026", "IMG_3.jpg"), "jpeg three\n"),
                   (os.path.join(root, "Downloads", "report.pdf"), "pdf\n")):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)

server = core.FtpServer(root, port=0, quiet=True)
port = server.start()
time.sleep(0.3)

# -- one line of LIST, read the way the window reads it -------------------
check("a folder line is read as a folder",
      core.parse_list_line("drwxr-xr-x    2 qareeb qareeb     4096 Dec 22 10:00 Camera")
      == {"name": "Camera", "dir": True, "size": 4096},
      core.parse_list_line("drwxr-xr-x    2 qareeb qareeb     4096 Dec 22 10:00 Camera"))
check("a file line is read as a file",
      core.parse_list_line("-rw-r--r--    1 qareeb qareeb       12 Dec 22 10:00 note.txt")
      == {"name": "note.txt", "dir": False, "size": 12})
check("a line that is not a listing is refused rather than guessed",
      core.parse_list_line("total 8") is None and core.parse_list_line("") is None)

# -- the root, as the phone serves it now ---------------------------------
root_entries = core.ftp_entries("127.0.0.1", "", port=port)
names = {entry["name"]: entry for entry in root_entries}
check("the root lists the shared folders", {"Camera", "Downloads", "Qareeb"} <= set(names), names)
check("and says they are folders", names.get("Camera", {}).get("dir") is True, names.get("Camera"))

camera = core.ftp_entries("127.0.0.1", "Camera", port=port)
camera_names = {entry["name"]: entry for entry in camera}
check("a folder lists what is inside it", {"IMG_1.jpg", "IMG_2.jpg", "2026"} <= set(camera_names),
      camera_names)
check("a file inside a folder is a file, not a folder",
      camera_names.get("IMG_1.jpg", {}).get("dir") is False, camera_names.get("IMG_1.jpg"))
check("a folder inside a folder is still a folder",
      camera_names.get("2026", {}).get("dir") is True, camera_names.get("2026"))

# -- names with spaces, Arabic ones included ------------------------------
# The phone's name is the phone's name: a client that tidies it up asks for a
# file that is not there and gets 550 for something sitting right in front of it.
check("a name with a space reaches the phone unchanged",
      core.ftp_join("صور العيد", "صورة 1.jpg") == "صور العيد/صورة 1.jpg",
      core.ftp_join("صور العيد", "صورة 1.jpg"))
space_root = {entry["name"]: entry for entry in core.ftp_entries("127.0.0.1", "", port=port)}
check("a shared folder with a space is listed by its real name", "صور العيد" in space_root,
      list(space_root))
arabic = {entry["name"]: entry for entry in core.ftp_entries("127.0.0.1", "صور العيد", port=port)}
check("and the file inside keeps its space", "صورة 1.jpg" in arabic, list(arabic))
space_file = core.ftp_download("127.0.0.1", "صور العيد/صورة 1.jpg", os.path.join(base, "space"),
                              port=port)
check("a file whose name has a space downloads",
      os.path.isfile(space_file) and open(space_file, encoding="utf-8").read().strip()
      == "arabic with a space", space_file)

# -- pulling one file from inside a shared folder -------------------------
target = os.path.join(base, "laptop")
os.makedirs(target)
local = core.ftp_download("127.0.0.1", core.ftp_join("Camera", "IMG_1.jpg"), target, port=port)
check("a file inside a shared folder downloads", os.path.isfile(local), local)
check("and its bytes are the phone's bytes",
      open(local, encoding="utf-8").read() == "jpeg one\n", open(local, encoding="utf-8").read())

# -- the old way, to prove what was broken -------------------------------
old_way = core.ftp_download("127.0.0.1", "Camera", os.path.join(base, "old"), port=port) \
    if False else None
try:
    core.ftp_download("127.0.0.1", "Camera", os.path.join(base, "old"), port=port)
    refused_folder = False
except Exception:
    refused_folder = True
check("downloading a folder is refused by the server, which is why it looked like nothing happened",
      refused_folder)

# -- paths cannot climb out ----------------------------------------------
check("a name of .. builds nothing at all",
      core.ftp_join("Camera", "..") == "" and core.ftp_join("", ".") == "",
      (core.ftp_join("Camera", ".."), core.ftp_join("", ".")))
check("a name carrying its own separator is refused outright",
      core.ftp_join("Camera", "../../etc/passwd") == ""
      and core.ftp_join("Camera", "sub/file.txt") == "",
      (core.ftp_join("Camera", "../../etc/passwd"), core.ftp_join("Camera", "sub/file.txt")))
# The server clamps instead of climbing: "../.." lands on its own root, so the
# answer is the root's listing and never the folder above it.
try:
    outside = {entry["name"] for entry in core.ftp_entries("127.0.0.1", "../..", port=port)}
    clamped = outside == set(names)
except Exception:
    clamped = True      # a server that refuses outright is just as safe
check("asking for a folder above the root never serves what is above it", clamped, outside)

# -- what the window does for "pull everything" --------------------------
pulled = []
failed = []


def walk(folder, left):
    entries = core.ftp_entries("127.0.0.1", folder, port=port)
    for entry in entries:
        remote = core.ftp_join(folder, entry["name"])
        if entry["dir"]:
            if left > 0:
                walk(remote, left - 1)
            continue
        parts = [core.safe_name(part) for part in remote.split("/")[:-1]]
        where = os.path.join(target, *parts) if parts else target
        os.makedirs(where, exist_ok=True)
        pulled.append(core.ftp_download("127.0.0.1", remote, where, port=port))


walk("", 3)
check("pull-everything from the root reaches the files inside the shared folders",
      len(pulled) == 8, pulled)
check("and keeps the folder names so two files with one name do not collide",
      all(os.path.isfile(path) for path in pulled)
      and any(os.sep + "Camera" + os.sep in path for path in pulled), pulled)
check("the nested folder came too", any(path.endswith("IMG_3.jpg") for path in pulled), pulled)

# -- two files with one name, and pulling the same one twice --------------
same = os.path.join(base, "same")
first = core.ftp_download("127.0.0.1", "Camera/IMG_1.jpg", same, port=port)
second = core.ftp_download("127.0.0.1", "Downloads/IMG_1.jpg", same, port=port)
check("two files with one name from two folders both survive",
      first != second and os.path.isfile(first) and os.path.isfile(second), (first, second))
check("the second one is kept beside the first, not over it",
      "(2)" in os.path.basename(second), os.path.basename(second))
check("and neither file lost its bytes",
      open(first, encoding="utf-8").read() == "jpeg one\n"
      and open(second, encoding="utf-8").read() == "the other IMG_1\n",
      (open(first, encoding="utf-8").read(), open(second, encoding="utf-8").read()))
again = core.ftp_download("127.0.0.1", "Camera/IMG_1.jpg", same, port=port)
check("pulling the same file again is a no-op, not a second copy",
      again == first and len(os.listdir(same)) == 2, os.listdir(same))

# -- the name a pulled file lands under ----------------------------------
check("a pulled name keeps its space", core.local_name("IMG 1.jpg") == "IMG 1.jpg",
      core.local_name("IMG 1.jpg"))
check("and its Arabic", core.local_name("صور العيد") == "صور العيد",
      core.local_name("صور العيد"))
check("only what would change the folder is replaced",
      core.local_name("a/b") == "a_b" and core.local_name("") == "file",
      (core.local_name("a/b"), core.local_name("")))
check("the old sanitizer still makes one safe name for a path",
      core.safe_name("IMG 1.jpg") == "IMG_1.jpg", core.safe_name("IMG 1.jpg"))

# -- the advice fits where it is read ------------------------------------
window_hint = core.ftp_hint(Exception("530 Login incorrect"), window=True)
cli_hint = core.ftp_hint(Exception("530 Login incorrect"))
check("a wrong PIN in the window is answered with the settings field, not a command-line flag",
      "الإعدادات" in window_hint and "--login" not in window_hint, window_hint)
check("the command line still gets the flag it actually has", "--login" in cli_hint, cli_hint)
check("any other FTP error is passed through unchanged",
      core.ftp_hint(Exception("421 too many connections"), window=True) == "421 too many connections")

# -- no FTP call goes to a fixed port ------------------------------------
gui_source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
# The fixed default is allowed where it is a default (the app's own server, and
# the fallback inside phone_ftp_port). What is not allowed is a call that dials it.
hard = [line.strip() for line in gui_source.splitlines() if "port=core.FTP_PORT" in line]
check("every FTP call uses the port the phone advertises, not a fixed one", not hard, hard)
check("sending a file to the phone uses the advertised port too",
      'core.ftp_open(peer["host"], ftp_port)' in gui_source
      and 'core.ftp_upload(peer["host"], path, name, port=ftp_port' in gui_source)

server.stop()
time.sleep(0.2)

failed_checks = [name for name, ok in checks if not ok]
print("\n%d checks, %d failed" % (len(checks), len(failed_checks)))
sys.exit(1 if failed_checks else 0)
