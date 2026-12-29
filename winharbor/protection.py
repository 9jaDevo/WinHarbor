"""Opt-in document history and independent copies of explicitly selected files."""

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import time
from pathlib import Path

from .common import Problem, checked_id, file_identity, identifier, private_dir
from .documents import extension
from .i18n import tr

_RECENT = "recent-documents"
_HISTORY = "document-history"
_BACKUP = "backup-documents"
LIMIT = 50


def options(store):
    with store.transaction() as db:
        history = store.preference(db, _HISTORY, "0")
        backup = store.preference(db, _BACKUP, "0")
    if history not in ("0", "1") or backup not in ("0", "1"):
        raise Problem(tr("ファイルの保護と履歴の設定を確認してください。"))
    return history == "1", backup == "1"


def configure(store, *, history, backup):
    with store.transaction(write=True) as db:
        store.set_preference(db, _HISTORY, "1" if history else "0")
        store.set_preference(db, _BACKUP, "1" if backup else "0")


def clear_history(store):
    store.execute("DELETE FROM preferences WHERE key=?", _RECENT)


def history(store):
    with store.transaction() as db:
        return json.loads(store.preference(db, _RECENT, "[]"))


def state(item):
    """A changed file does not identify which program changed it."""
    path = Path(item["path"])
    try:
        current = path.lstat()
        if not stat.S_ISREG(current.st_mode) or path.resolve(strict=True) != path:
            return "missing"
    except (OSError, RuntimeError):
        return "missing"
    if list(file_identity(current))[:4] != item["identity"][:4]:
        return "changed"
    return "unchanged"


def remember(store, row, files, windows):
    """Record only submitted documents. A history error must never orphan a running child."""
    if not files:
        return
    try:
        entries = {item["path"]: dict(item, windows=address, title=row["title"], started=row["started"])
                   for item, address in zip(files, windows) if Path(item["path"]).is_file()}
        if not entries:
            return
        with store.transaction(write=True) as db:
            if store.preference(db, _HISTORY) != "1":
                return
            for previous in json.loads(store.preference(db, _RECENT, "[]")):
                entries.setdefault(previous["path"], previous)
            store.set_preference(db, _RECENT, json.dumps(list(entries.values())[:LIMIT]))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, Problem):
        logging.getLogger(__name__).exception(tr("ファイルの履歴を記録できませんでした。"))


def _directory(store):
    folder = store.paths.data / "document-backups"
    if private_dir(folder) != folder:
        raise Problem(tr("バックアップの保存先を確認してください。"))
    return folder


def _copy(source, destination, *, expected=None):
    """Check the open file on both sides of a bounded-memory copy."""
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        initial = os.fstat(stream.fileno())
        if (not stat.S_ISREG(initial.st_mode) or source.resolve(strict=True) != source
                or expected is not None and list(file_identity(initial)) != expected):
            raise Problem(tr("選択したファイルが変わりました。もう一度選択してください。"))
        if expected is None and (initial.st_uid != os.getuid() or initial.st_nlink != 1):
            raise Problem(tr("バックアップのファイルを確認できません。"))
        checksum = hashlib.sha256()
        remaining = initial.st_size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise Problem(tr("コピー中に元のファイルが変更されました。"))
            destination.write(chunk)
            checksum.update(chunk)
            remaining -= len(chunk)
        destination.flush()
        os.fsync(destination.fileno())
        if file_identity(source.lstat()) != file_identity(initial):
            raise Problem(tr("コピー中に元のファイルが変更されました。"))
        return checksum.hexdigest()


def backup(store, files, *, expected=None):
    if not files:
        return
    policy = options(store)
    if expected is not None and tuple(expected) != policy:
        raise Problem(tr("ファイルの保護と履歴の設定が変わりました。もう一度開いてください。"))
    if not policy[1]:
        return
    sources = {}
    for item in files:
        path = Path(item["path"])
        initial = path.lstat()
        if list(file_identity(initial)) != item["identity"]:
            raise Problem(tr("選択したファイルが変わりました。もう一度選択してください。"))
        if not stat.S_ISDIR(initial.st_mode):
            sources[path] = item["identity"]
    if not sources:
        return
    folder = _directory(store)
    if sum(item[2] for item in sources.values()) > shutil.disk_usage(folder).free:
        raise Problem(tr("文書をバックアップする空き容量が足りないため、起動を中止しました。"))
    for path, identity in sources.items():
        key = identifier()
        with tempfile.NamedTemporaryFile(dir=folder) as temporary:
            checksum = _copy(path, temporary, expected=identity)
            with store.transaction(write=True) as db:
                db.execute("INSERT INTO document_backups VALUES (?,?,?,?,?)",
                           (key, str(path), time.time(), identity[2], checksum))
                os.link(temporary.name, folder / key)


def backup_page(store, *, before=None):
    """Keep both sort keys from the same read, even if the last row later disappears."""
    sql = "SELECT rowid AS position, * FROM document_backups "
    if before is not None:
        sql += "WHERE (created, rowid) < (?, ?) "
    rows = store.query(sql + "ORDER BY created DESC, rowid DESC LIMIT ?",
                       *(before or ()), LIMIT + 1)
    cursor = None
    if len(rows) > LIMIT:
        rows.pop()
        cursor = (rows[-1]["created"], rows[-1]["position"])
    # restore() compares the saved values against the unmodified database record.
    for row in rows:
        del row["position"]
    return rows, cursor


def backups(store):
    """Return the most recent document backups."""
    return backup_page(store)[0]


def restore(store, entry, directory):
    """Publish a new file atomically, never replacing a local file or following a link."""
    key = checked_id(entry["id"])
    if store.query("SELECT * FROM document_backups WHERE id=?", key) != [entry]:
        raise Problem(tr("バックアップの情報が変わりました。一覧を開き直してください。"))
    directory = Path(directory)
    if not directory.is_dir() or directory.resolve(strict=True) != directory:
        raise Problem(tr("復元するフォルダーの場所を確認してください。"))
    original = Path(entry["path"])
    recognized = extension(original)
    suffix = original.name[-len(recognized):] if recognized.count(".") > 1 else original.suffix
    stem = original.name.removesuffix(suffix)
    filename = stem + ".restored-" + key[:8] + suffix
    if len(os.fsencode(filename)) > 255:
        filename = "restored-" + key + (suffix if len(os.fsencode(suffix)) < 200 else "")
    target = directory / filename
    with tempfile.NamedTemporaryFile(dir=directory) as temporary:
        checksum = _copy(_directory(store) / key, temporary)
        if checksum != entry["sha256"] or temporary.tell() != entry["size"]:
            raise Problem(tr("バックアップの内容が一致しないため、復元を中止しました。"))
        try:
            os.link(temporary.name, target)
        except FileExistsError as exc:
            raise Problem(tr("同じ名前のファイルがあります。別のフォルダーを選んでください。")) from exc
    return target
