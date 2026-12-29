"""Use the packaged GTK application directly, without a desktop installation."""

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

home = Path.home()
root = Path(os.environ["WINHARBOR_TEST_ROOT"])
assert root in home.parents and str(root).startswith("/tmp/winharbor-qa.")
sys.path[:0] = [str(Path("dist/winharbor").resolve()), str(Path("tests").resolve())]

from support import fake_runtime, pe

from winharbor import access, protection
from winharbor.common import inspect_file
from winharbor.locations import document
from winharbor.ui import Harbor, Page
from winharbor.widgets import Adw, Form, GLib, Gtk


def children(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from children(child)
        child = child.get_next_sibling()


def click(parent, title):
    for item in children(parent):
        if (isinstance(item, Gtk.Button) and item.get_sensitive()
                and (title in (item.get_label(), item.get_tooltip_text()) or any(
                    isinstance(w, Gtk.Label) and w.get_text() == title for w in children(item)))):
            item.emit("clicked")
            return
    raise AssertionError(title)


def wait(test):
    limit = time.monotonic() + 12
    while time.monotonic() < limit:
        context = GLib.MainContext.default()
        if value := test():
            return value
        if not context.iteration(False):
            time.sleep(0.005)
    raise AssertionError([(win.get_title(), win.message.get_label()) for win in app.get_windows()
                          if isinstance(win, Form) and win.get_visible()])


def form(title):
    return wait(lambda: next((win for win in app.get_windows() if isinstance(win, Form)
                              and win.get_visible() and win.get_title() == title), None))


def named(parent, kind, title):
    return next(w for w in children(parent) if isinstance(w, kind) and w.get_title() == title)


def exercise():
    shared = home / "試験用"
    shared.mkdir()
    doc = shared / "資料と写真.txt"
    doc.write_text("original")
    app.show_page(Page.SETTINGS)
    click(app.body, "ファイルの保護と履歴")
    preference = form("ファイルの保護と履歴")
    assert not any(protection.options(app.store))
    for title in ("最近開いたファイルを記録", "文書を開く前にバックアップ"):
        named(preference, Adw.SwitchRow, title).set_active(True)
    assert all(protection.options(app.store))
    print("PASS Separate history and backup switches are initially off and can be enabled.")
    click(preference, "設定")
    limits = form("アプリのアクセス制限")
    named(limits, Adw.SwitchRow, "Linux のファイルを制限").set_active(True)
    named(limits, Adw.EntryRow, "共有するフォルダー（任意）").set_text(str(shared))
    named(limits, Adw.SwitchRow, "外部との直接通信を制限").set_active(True)
    click(limits, "保存")
    wait(lambda: not limits.get_visible())
    assert access.rule(app.store, record["path"])["folder"]["path"] == str(shared)
    print("PASS The app-specific dialog saves the verified folder and network settings.")
    preference = form("ファイルの保護と履歴")
    key = app.jobs.run(record, files=[doc])
    result = wait(lambda: (job if (job := app.jobs.get(key))["ended"] else None))
    assert result["phase"] == "done", app.jobs.log(key)
    doc.write_text("modified")
    preference.close()
    app.show_page(Page.APPS)
    click(app.body, "最近開いたファイル")
    home_recent = form("最近開いたファイル")
    wait(lambda: not home_recent.spinner.get_spinning())
    with patch.object(app.folders, "choose_app") as choose:
        click(named(home_recent, Adw.ActionRow, doc.name), "開く")
        choose.assert_called_once_with([str(doc)], precise=True)
    print("PASS The apps page reopens the original file through the app chooser.")
    app.show_page(Page.SETTINGS)
    click(app.body, "ファイルの保護と履歴")
    preference = form("ファイルの保護と履歴")
    click(preference, "最近開いたファイル")
    recent = form("最近開いたファイル")
    wait(lambda: not recent.spinner.get_spinning())
    line = named(recent, Adw.ActionRow, doc.name)
    assert "変更あり" in line.get_subtitle() and str(doc) in line.get_subtitle() and "Z:\\" in line.get_subtitle()
    with patch.object(app.folders, "reveal_folder") as show:
        click(line, "保存先を開く")
        show.assert_called_once_with(shared)
    print("PASS Recent files show a changed document and the two paths, and route its folder to Linux.")
    click(recent, "履歴を消去")
    confirm = wait(lambda: next((w for w in app.get_windows() if isinstance(w, Adw.MessageDialog)), None))
    confirm.response("accept")
    assert not protection.history(app.store)
    sizes = {0: "0 B", 1023: "1023 B", 1024: "1.00 KiB", 1536: "1.50 KiB", 1024**2: "1.00 MiB"}
    for size in sizes:
        path = shared / f"{size}.txt"
        path.write_bytes(bytes(size))
        protection.backup(app.store, [document(path)])
    notes = shared / "notes.txt"
    for stamp, value in ((1700000000, "blue"), (1700000010, "cyan"), (1700000010, "pink")):
        notes.write_text(value)
        with patch.object(protection.time, "time", return_value=stamp):
            protection.backup(app.store, [document(notes)])
    click(preference, "文書のバックアップを開く")
    backups = form("文書のバックアップ")
    rows = [w for w in children(backups) if isinstance(w, Adw.ActionRow) and w.get_title() == notes.name]
    entries = [item for item in protection.backups(app.store) if item["path"] == str(notes)]
    assert len(rows) == len(entries) == 3
    for line, entry in zip(rows, entries):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry["created"]))
        summary = f'{stamp}  ·  {entry["id"][:8]}  ·  4 B\n{notes}'
        assert line.get_subtitle() == summary and summary in line.get_tooltip_text()
    with patch("winharbor.protection_view.choose_file", lambda _, callback, **kw: callback(str(home))):
        click(rows[1], "復元")
    restored = home / f'notes.restored-{entries[1]["id"][:8]}.txt'
    saved = wait(lambda: next((w for w in app.get_windows() if isinstance(w, Adw.MessageDialog)
                               and w.get_visible() and w.get_body() == str(restored)), None))
    saved.response("close")
    assert restored.read_text() == "cyan" and notes.read_text() == "pink"
    original = named(backups, Adw.ActionRow, doc.name)
    assert f"8 B\n{doc}" in original.get_subtitle()
    for size, label in sizes.items():
        path = shared / f"{size}.txt"
        assert f"  ·  {label}\n{path}" in named(backups, Adw.ActionRow, path.name).get_subtitle()
    print("PASS The backup list distinguishes empty files, bytes, KiB and MiB.")
    with patch("winharbor.protection_view.choose_file", lambda _, callback, **kw: callback(str(home))):
        click(original, "復元")
    wait(lambda: not backups.spinner.get_spinning())
    copy, = home.glob("資料と写真.restored-*.txt")
    assert doc.read_text() == "modified" and copy.read_text() == "original"
    print("PASS Clearing the history preserves the backup. Restoring it keeps both versions.")


os.environ["PATH"] = str(fake_runtime(home)) + os.pathsep + os.environ["PATH"]
app = Harbor()
app.register(None)
app.activate()
record = app.apps.add(inspect_file(pe(home / "Test.exe")))
try:
    exercise()
finally:
    app.quit()
