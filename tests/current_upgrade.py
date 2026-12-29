"""Upgrade a previous desktop and open documents through its original shortcut."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
ROOT = Path(os.environ["WINHARBOR_TEST_ROOT"])
assert os.getuid() and ROOT in HOME.parents and str(ROOT).startswith("/tmp/winharbor-qa.")
PREVIOUS = {
    "3.5.1": "9ccf22fc5b5fd0f87b65a45790dfd3dd29aa3f5a97e38dea588e850ea7f82900",
    "3.6.0": "dd316d72ff6ea1ac6f473b06bd8ce633d6b65eb3b961f0b653b48fd8db614f99",
    "3.6.1": "c21a0432d16bd87764587ae742f5211af4c5864f1a2d077c8216cfc99d525e9a",
    "3.6.4": "8c2b3f04128140d698668a25c169080057143002dad4845e3fe04535553e0533",
    "3.6.5": "12e3ccce5f5dfd06d41167fc30dc1f1a6d140cb301918ef0f601d3b2474b44a4",
}
PROGRAM = HOME / ".local/bin/winharbor"


def command(*args, program=PROGRAM):
    return json.loads(subprocess.check_output([program, "--json", *args], timeout=150))


def launch(shortcut, file, drive):
    marker = drive / "arguments.bin"
    marker.unlink(missing_ok=True)
    subprocess.run(["gio", "launch", shortcut, file], timeout=10, check=True)
    deadline = time.monotonic() + 100
    while not marker.is_file() or command("status"):
        if time.monotonic() > deadline:
            raise AssertionError("The registered Windows editor did not finish")
        time.sleep(0.25)
    args = marker.read_bytes().decode("utf-16le").split("\0")
    assert args == ["", command("folders", "path", file), ""], args
    assert command("status", "--all")[0]["phase"] == "done"


def main():
    old = Path(sys.argv[1]).resolve(strict=True)
    version = old.name.removeprefix("WinHarbor-").removesuffix("-linux-x86_64")
    assert hashlib.sha256(old.read_bytes()).hexdigest() == PREVIOUS[version]
    default = HOME / ".config/mimeapps.list"
    original = b"[Default Applications]\ntext/plain=original.desktop;\ntext/x-log=log-reader.desktop;\n"
    default.write_bytes(original)
    assert not command("install", "--open-with", "--choose-files", program=old)["error"]
    exe = HOME / "Windows editor.exe"
    shutil.copyfile("build/fixtures/arguments.exe", exe)
    doc = HOME / "更新前の原稿 & 記録.txt"
    doc.write_text("edition 1")
    record = command("app", "add", exe)
    key = record["id"]
    command("app", "edit", key, "--trust")
    command("app", "shortcut", key, "--documents", "text")
    shortcut, = (HOME / ".local/share/applications").glob("*.App*.desktop")
    drive = Path(command("env", "path", record["environment"])) / "drive_c"
    launch(shortcut, doc, drive)
    # Since 3.6.5, text shortcuts already include logs and should be byte-for-byte identical.
    previous = shortcut.read_bytes()
    types = b"\nMimeType=text/plain;text/markdown;"
    if version == "3.6.5":
        assert previous.count(types + b"text/x-log;") == 1 and previous.count(b"text/x-log;") == 1
        expected = previous
    else:
        assert previous.count(types) == 1 and b"text/x-log;" not in previous
        expected = previous.replace(types, types + b"text/x-log;")
    before = (command("app", "list"), drive.stat().st_ino, command("env", "default"))
    new = Path("dist/winharbor").resolve()
    assert not command("install", program=new)["error"]
    assert PROGRAM.read_bytes() == new.read_bytes() and PROGRAM.read_bytes() != old.read_bytes()
    assert shortcut.read_bytes() == expected
    assert (command("app", "list"), drive.stat().st_ino, command("env", "default")) == before
    doc.write_text("edition 2")
    launch(shortcut, doc, drive)
    log = HOME / "更新後の記録.log"
    log.write_text("log entry")
    launch(shortcut, log, drive)
    assert log.read_text() == "log entry"
    assert doc.read_text() == "edition 2" and default.read_bytes() == original
    print(f"PASS {version} upgrade retained the Windows editor, live document path, prefix, shortcut and default")


if __name__ == "__main__":
    main()
