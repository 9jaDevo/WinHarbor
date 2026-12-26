"""Exercise real Wine and bubblewrap only in a disposable tools/isolated.sh home."""

import os
import shutil
import sys
from pathlib import Path

root = Path(os.environ["WINHARBOR_TEST_ROOT"])
home = Path.home()
assert root in home.parents and str(root).startswith("/tmp/winharbor-qa.")
sys.path.insert(0, str(Path("." if "--source" in sys.argv else "dist/winharbor").resolve()))

from winharbor import access, protection
from winharbor.common import inspect_file
from winharbor.jobs import Jobs
from winharbor.store import Store

store = Store()
jobs = Jobs(store)
exe = home / "Probe.exe"
shutil.copyfile("build/fixtures/probe.exe", exe)
app = jobs.apps.add(inspect_file(exe))
prefix = store.paths.prefix(app["environment"])
folder = home / "Shared"
folder.mkdir()
shared = folder / "Sample.txt"
outside = home / "Private.txt"
shared.write_text("A")
outside.write_text("B")
access.save(store, app, files=True, offline=True, folder=str(folder))
protection.configure(store, history=True, backup=True)
windows = "Z:" + str(outside).replace("/", "\\")
job = jobs.wait(jobs.run(app, ["open-names", windows], files=[shared]), mode="session", timeout=180)
print(jobs.log(job["id"]), flush=True)
assert job["phase"] == "done"
assert (prefix / "drive_c/lookup.txt").read_text(encoding="utf-16le") == "-A"
assert outside.read_text() == "B"
entry, = protection.history(store)
assert entry["path"] == str(shared) and protection.state(entry) == "unchanged"
shared.write_text("Edited")
assert protection.state(entry) == "changed"
saved, = protection.backups(store)
assert protection.restore(store, saved, home).read_text() == "A" and shared.read_text() == "Edited"
print("PASS Wine reads the shared document, cannot read the private one, and restores an independent copy.")
