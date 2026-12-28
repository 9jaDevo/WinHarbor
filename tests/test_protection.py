"""File and process safety under the same worker and temporary homes as other launch tests."""

import json
import subprocess
import time
from pathlib import Path
from unittest.mock import patch

from support import Case, pe

from winharbor import access, protection
from winharbor.common import Problem, inspect_file
from winharbor.locations import document
from winharbor.store import Store


class DocumentProtection(Case):
    def setUp(self):
        super().setUp()
        self.app = self.apps.add(self.info)
        self.source = self.home / "元の資料.txt"
        self.source.write_text("before")

    def test_upgrade_stays_opt_in_and_adds_no_paths_to_the_catalog_by_default(self):
        self.store.execute("DROP TABLE document_backups")
        store = Store()
        self.assertEqual(self.app, store.get("apps", self.app["id"]))
        self.assertEqual((False, False), protection.options(store))
        result = self.wait(self.jobs.run(self.app, files=[self.source]))
        self.assertEqual("done", result["phase"])
        self.assertNotIn(self.source.name.encode(), store.filename.read_bytes())
        self.assertFalse(protection.backups(store))
        self.assertFalse((store.paths.data / "document-backups").exists())
        self.assertFalse(protection.history(store))

    def test_real_worker_backs_up_before_edit_and_restore_never_overwrites(self):
        protection.configure(self.store, backup=True, history=True)
        loader = self.tools / "wine"
        loader.write_text(loader.read_text().replace(
            'print("test application exited")',
            f'print("test application exited")\n    if args[0] == {str(self.exe)!r}:\n'
            f'        Path({str(self.source)!r}).write_text("after")'))
        result = self.wait(self.jobs.run(self.app, files=[self.source]))
        self.assertEqual("done", result["phase"])
        self.assertEqual(self.source.read_text(), "after")
        entry, = protection.history(self.store)
        self.assertEqual(protection.state(entry), "changed")
        self.assertTrue(entry["windows"].endswith("\\" + self.source.name))
        self.assertEqual(entry["title"], self.app["name"])
        protection.clear_history(self.store)
        self.assertFalse(protection.history(self.store))
        saved, = protection.backups(self.store)
        self.apps.remove(self.app["id"])
        restored = protection.restore(self.store, saved, self.home)
        self.assertEqual(restored.read_text(), "before")
        self.assertEqual(restored.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.source.read_text(), "after")
        restored.write_text("keep")
        with self.assertRaises(Problem):
            protection.restore(self.store, saved, self.home)
        self.assertEqual(restored.read_text(), "keep")
        restored.unlink()
        restored.symlink_to(self.source)
        with self.assertRaises(Problem):
            protection.restore(self.store, saved, self.home)
        self.assertEqual(self.source.read_text(), "after")

    def test_restore_retains_the_complete_recognized_extension(self):
        protection.configure(self.store, backup=True, history=False)
        cases = (
            ("Notes.tar.gz", "Notes", ".tar.gz"),
            ("Notes.tar.xz", "Notes", ".tar.xz"),
            ("Notes.tar.bz2", "Notes", ".tar.bz2"),
            ("Notes.TAR.GZ", "Notes", ".TAR.GZ"),
            ("Notes.final.txt", "Notes.final", ".txt"),
            ("README", "README", ""),
            ("x" * 245 + ".tar.gz", None, ".tar.gz"),
        )
        for name, stem, suffix in cases:
            with self.subTest(name=name):
                source = self.home / name
                source.write_bytes(b"test content")
                protection.backup(self.store, [document(source)])
                entry = next(row for row in protection.backups(self.store) if row["path"] == str(source))
                restored = protection.restore(self.store, entry, self.folder)
                expected = ("restored-" + entry["id"] if stem is None else
                            stem + ".restored-" + entry["id"][:8]) + suffix
                self.assertEqual(expected, restored.name)
                self.assertEqual(b"test content", restored.read_bytes())
                restored.write_bytes(b"keep")
                with self.assertRaises(Problem):
                    protection.restore(self.store, entry, self.folder)
                self.assertEqual(b"keep", restored.read_bytes())

    def test_backup_without_history_never_copies_a_directory_or_reinterprets_changed_paths(self):
        protection.configure(self.store, backup=True, history=False)
        protection.backup(self.store, [document(self.folder)])
        self.assertEqual(protection.backups(self.store), [])
        expected = document(self.source)
        self.source.write_text("different")
        with self.assertRaises(Problem):
            protection.backup(self.store, [expected])
        self.assertEqual(protection.backups(self.store), [])
        self.assertEqual("done", self.wait(self.jobs.run(self.app, files=[self.source]))["phase"])
        self.assertFalse(protection.history(self.store))
        self.assertEqual(1, len(protection.backups(self.store)))

    def test_pending_job_aborts_if_document_preferences_change(self):
        protection.configure(self.store, backup=True, history=False)
        with self.envs.gate(self.app["environment"]):
            key = self.jobs.run(self.app, files=[self.source])
            protection.configure(self.store, backup=False, history=True)
        result = self.wait(key)
        self.assertEqual("failed", result["phase"])
        self.assertIn("ファイルの保護と履歴の設定が変わりました", result["error"])
        self.assertIsNone(result["pid"])
        self.assertFalse(protection.history(self.store))
        self.assertFalse(protection.backups(self.store))
        self.assertEqual(self.source.read_text(), "before")

    def test_inaccessible_backup_folder_aborts_start_and_does_not_touch_redirected_files(self):
        protection.configure(self.store, backup=True, history=True)
        redirect = self.home / "outside"
        redirect.mkdir(mode=0o700)
        (self.store.paths.data / "document-backups").symlink_to(redirect)
        result = self.wait(self.jobs.run(self.app, files=[self.source]))
        self.assertEqual("failed", result["phase"])
        self.assertIsNone(result["pid"])
        self.assertEqual(list(redirect.iterdir()), [])
        self.assertFalse(protection.history(self.store))
        self.assertEqual(self.source.read_text(), "before")

    def test_corrupted_or_linked_copies_are_not_restored(self):
        protection.configure(self.store, backup=True, history=False)
        protection.backup(self.store, [document(self.source)])
        entry, = protection.backups(self.store)
        backup = self.store.paths.data / "document-backups" / entry["id"]
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        backup.write_bytes(b"broken")
        with self.assertRaises(Problem):
            protection.restore(self.store, entry, self.folder)
        backup.unlink()
        backup.symlink_to(self.source)
        with self.assertRaises((Problem, OSError)):
            protection.restore(self.store, entry, self.folder)
        self.assertEqual(list(self.folder.iterdir()), [self.exe])
        self.assertEqual(self.source.read_text(), "before")

    def test_history_is_bounded_deduplicated_and_rejects_changed_targets(self):
        protection.configure(self.store, history=True, backup=False)
        row = {"title": "Viewer", "started": time.time()}
        files = []
        for i in range(protection.LIMIT + 3):
            path = self.home / f"資料 {i}.txt"
            path.touch()
            files.append(document(path))
        protection.remember(self.store, row, files, [f"Z:\\{i}" for i in range(len(files))])
        protection.remember(self.store, row, files[4:5], ["P:\\memo.txt"])
        entries = protection.history(self.store)
        self.assertEqual(len(entries), protection.LIMIT)
        self.assertEqual(entries[0]["path"], files[4]["path"])
        self.assertEqual(entries[0]["windows"], "P:\\memo.txt")
        self.assertEqual(len({item["path"] for item in entries}), protection.LIMIT)
        self.assertEqual(protection.state(entries[0]), "unchanged")
        source = Path(entries[0]["path"])
        source.unlink()
        source.symlink_to(self.source)
        self.assertEqual(protection.state(entries[0]), "missing")
        self.assertFalse(protection.backups(self.store))

    def test_backups_pagination_skips_duplicates_when_new_backup_arrives_between_pages(self):
        stamp = 1700000000.0
        repeated_path = str(self.home / "repeated.txt")
        original_ids = []
        with self.store.transaction(write=True) as db:
            for i in range(protection.LIMIT + 1):
                key = f"{i:032x}"
                path = repeated_path if i in (0, 1, protection.LIMIT - 1, protection.LIMIT) else str(self.home / f"doc-{i}.txt")
                created = stamp if i in (0, 1, 2, protection.LIMIT - 1, protection.LIMIT) else stamp - i
                db.execute("INSERT INTO document_backups VALUES (?,?,?,?,?)",
                           (key, path, created, i, f"{i:064x}"))
                original_ids.append(key)

        expected = [row["id"] for row in self.store.query(
            "SELECT id FROM document_backups ORDER BY created DESC, rowid DESC")]
        page1, cursor = protection.backup_page(self.store)
        self.assertEqual(len(page1), protection.LIMIT)

        # Insert a newer backup (including a tied timestamp) between page reads.
        with self.store.transaction(write=True) as db:
            db.execute("INSERT INTO document_backups VALUES (?,?,?,?,?)",
                       (f"{protection.LIMIT + 1:032x}", repeated_path, stamp, 99, f"{99:064x}"))

        page2, end = protection.backup_page(self.store, before=cursor)
        self.assertIsNone(end)
        self.assertEqual(len(page2), 1)
        combined = [row["id"] for row in page1 + page2]
        self.assertEqual(combined, expected)
        self.assertEqual(len(set(combined)), len(original_ids))
        self.assertEqual(len([row for row in page1 + page2 if row["path"] == repeated_path]), 4)

        # The cursor entry matches the database row verbatim so restore() stays intact.
        self.assertEqual(self.store.query("SELECT * FROM document_backups WHERE id=?", page2[0]["id"]), [page2[0]])

        # Deleting the cursor row between pages still advances past strictly older rows.
        self.store.execute("DELETE FROM document_backups WHERE id=?", page1[-1]["id"])
        page2_after_delete, end = protection.backup_page(self.store, before=cursor)
        self.assertIsNone(end)
        self.assertEqual([row["id"] for row in page2_after_delete], [
            row["id"] for row in self.store.query(
                "SELECT id FROM document_backups WHERE created < ? ORDER BY created DESC, rowid DESC LIMIT ?",
                page1[-1]["created"], protection.LIMIT)
        ])

    def test_tied_backup_dates_span_a_removed_page_boundary(self):
        def insert(i):
            self.store.execute("INSERT INTO document_backups VALUES (?,?,?,?,?)",
                               f"{i:032x}", str(self.source), 1700000000.0, i, f"{i:064x}")

        with patch.object(protection, "LIMIT", 3):
            for i in range(3):
                insert(i)
            rows, cursor = protection.backup_page(self.store)
            self.assertEqual([row["size"] for row in rows], [2, 1, 0])
            self.assertIsNone(cursor)
            insert(3)
            first, cursor = protection.backup_page(self.store)
            self.assertEqual([row["size"] for row in first], [3, 2, 1])
            insert(4)
            self.store.execute("DELETE FROM document_backups WHERE id=?", first[-1]["id"])
            remaining, end = protection.backup_page(self.store, before=cursor)
            self.assertEqual(remaining, [rows[-1]])
            self.assertIsNone(end)


class RestrictedLaunch(Case):
    def setUp(self):
        super().setUp()
        self.app = self.apps.add(self.info)
        self.shared = self.home / "資料"
        self.shared.mkdir()

    def save(self, *, files=True, offline=True):
        with patch.object(access, "probe"):
            access.save(self.store, self.app, files=files, offline=offline,
                        folder=str(self.shared), previous=access.rule(self.store, self.info.path))

    def test_access_probe_never_retries_unrestricted(self):
        with patch.object(subprocess, "run", side_effect=FileNotFoundError) as start:
            with self.assertRaisesRegex(Problem, "bubblewrap"):
                access.save(self.store, self.app, files=False, offline=True)
            start.assert_called_once()
        self.assertFalse(access.rule(self.store, self.info.path))

    def test_protection_refuses_changed_folder_and_outside_documents_before_wine(self):
        self.save()
        other = self.home / "private.txt"
        other.touch()
        rejected = self.wait(self.jobs.run(self.app, files=[other]))
        self.assertEqual("failed", rejected["phase"])
        self.assertIn("共有範囲外", rejected["error"])
        self.assertFalse(self.store.paths.prefix(self.app["environment"]).exists())
        self.shared.rename(self.shared.with_name("original"))
        self.shared.mkdir()
        replaced = self.wait(self.jobs.run(self.app))
        self.assertEqual("failed", replaced["phase"])
        self.assertIn("フォルダー", replaced["error"])
        self.assertIsNone(replaced["pid"])

    def test_rule_cannot_be_bypassed_by_a_different_environment_or_stale_request(self):
        self.save()
        other = self.envs.create("別の環境")
        result = self.wait(self.jobs.open(self.info, environment=other["id"]))
        self.assertEqual("failed", result["phase"])
        self.assertIsNone(result["pid"])
        row = {"path": self.info.path, "environment": self.app["environment"]}
        with self.assertRaisesRegex(Problem, "アクセス制限"):
            access.check(self.store, row, {"access": None}, other)
        self.store.execute("UPDATE app_access SET rule='{}' WHERE app=?", self.app["id"])
        with self.assertRaisesRegex(Problem, "アクセス制限"):
            self.jobs.run(self.app)

    def test_app_settings_are_independent_and_not_editable_during_a_running_session(self):
        self.save()
        other = self.apps.add(inspect_file(pe(self.home / "Other.exe")), self.app["environment"])
        self.assertIsNone(access.rule(self.store, other["path"]))
        with self.envs.lease(self.app["environment"], shared=True), self.assertRaisesRegex(Problem, "すべて閉じて"):
            self.save(files=False, offline=False)
        self.assertTrue(access.rule(self.store, self.app["path"])["files"])
        self.save(files=False, offline=False)
        self.assertIsNone(access.rule(self.store, self.app["path"]))
        self.save()
        self.apps.remove(self.app["id"])
        self.assertEqual([], self.store.query("SELECT * FROM app_access"))

    def test_live_bubblewrap_enforces_file_and_network_choices_independently(self):
        try:
            access.probe(True)
        except Problem as exc:
            self.skipTest(str(exc))
        loader = self.tools / "wine"
        loader.write_text(loader.read_text() + '''
if args[0].endswith(".EXE"):
    (prefix / "observed").write_text(json.dumps([(home / "private.txt").is_file(),
                                                Path("/proc/self/ns/net").stat().st_ino]))
''')
        prefix = self.store.paths.prefix(self.app["environment"])
        (self.home / "private.txt").write_text("private")
        network = Path("/proc/self/ns/net").stat().st_ino
        for files, offline in ((False, True), (True, False)):
            with self.subTest(files=files, offline=offline):
                self.save(files=files, offline=offline)
                result = self.wait(self.jobs.run(self.app))
                self.assertEqual("done", result["phase"], self.jobs.log(result["id"]))
                visible, namespace = json.loads((prefix / "observed").read_text())
                self.assertEqual(visible, not files)
                self.assertEqual(namespace != network, offline)

    def test_live_bubblewrap_restricts_files_network_and_concurrent_wine_sessions(self):
        try:
            access.probe(True)
        except Problem as exc:
            self.skipTest(str(exc))
        # The fake loader performs these checks only inside the Wine application process.
        loader = self.tools / "wine"
        loader.write_text(loader.read_text() + '''
if args[0].endswith(".EXE"):
    import socket
    visible = home / "資料"
    marker = prefix / "pending"
    (visible / "can-save.txt").write_text("ok")
    marker.write_text(json.dumps([sorted(name for _, name in socket.if_nameindex()),
                                  (home / "private.txt").exists(),
                                  (visible / "hidden-link").exists(),
                                  (prefix.parent.parent / "catalog.sqlite3").exists()]))
    marker.rename(prefix / "observed")
    for _ in range(250):
        if (prefix / "finish").exists():
            break
        time.sleep(0.04)
    else:
        sys.exit(3)
''')
        private = self.home / "private.txt"
        private.write_text("private")
        (self.shared / "hidden-link").symlink_to(private)
        self.save()
        prefix = self.store.paths.prefix(self.app["environment"])
        key = self.jobs.run(self.app)
        try:
            deadline = time.monotonic() + 10
            marker = prefix / "observed"
            while time.monotonic() < deadline and not marker.exists() and self.jobs.get(key)["ended"] is None:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), self.jobs.log(key))
            self.assertEqual(json.loads(marker.read_text()), [["lo"], False, False, False])
            self.assertEqual((self.shared / "can-save.txt").read_text(), "ok")
            self.assertTrue(self.jobs.exclusive(self.app["environment"]))
            other = self.apps.add(inspect_file(pe(self.home / "Other.exe")), self.app["environment"])
            blocked = self.wait(self.jobs.run(other))
            self.assertEqual("failed", blocked["phase"])
            self.assertIn(self.app["name"], blocked["error"])
            with self.assertRaisesRegex(Problem, "アプリの画面"):
                self.envs.stop(self.app["environment"])
        finally:
            if prefix.is_dir():
                (prefix / "finish").touch()
            self.wait(key)
        self.assertEqual("done", self.jobs.get(key)["phase"])
        self.assertEqual(private.read_text(), "private")
        self.assertFalse(self.jobs.exclusive(self.app["environment"]))
