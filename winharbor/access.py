"""Optional per-registration mount and network restrictions for supervised Wine jobs."""

import json
import os
import re
import stat
import subprocess
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from . import drives, game_files, processes
from .common import Problem, checked_id, file_identity, inspect_file, working_directory
from .environments import Environments
from .i18n import tr

BWRAP = "/usr/bin/bwrap"
_UNAVAILABLE = tr("アクセス制限を適用できないため、起動を中止しました。bubblewrap とユーザー名前空間の設定を確認してください。")
_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/var/cache/fontconfig")


def rule(store, path):
    """Even a one-off launch without an app id must respect the registered executable."""
    if not path:
        return None
    rows = store.query("SELECT p.rule FROM apps a JOIN app_access p ON p.app=a.id WHERE a.path=?", path)
    return _read(rows[0]["rule"]) if rows else None


def _read(value):
    try:
        item = json.loads(value)
        if (not isinstance(item, dict) or set(item) != {"path", "environment", "files", "offline", "folder"}
                or not isinstance(item["files"], bool) or not isinstance(item["offline"], bool)
                or not (item["files"] or item["offline"])
                or item["folder"] is not None and (not item["files"] or not isinstance(item["folder"], dict)
                                                   or not isinstance(item["folder"].get("path"), str))):
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise Problem(tr("アクセス制限の設定を読み取れません。")) from exc
    return item


def shared(store, path):
    selected = drives.selection(store, path)
    folder = Path(selected["path"])
    if (folder != Path(path) or folder in (Path("/tmp"), Path("/home"), Path("/run"), Path("/var"))
            or any(folder.is_relative_to(base) for base in (*_SYSTEM, "/run/user", "/tmp/.X11-unix"))
            or Path.home().resolve().is_relative_to(folder)
            or store.paths.logs.is_relative_to(folder) or folder.is_relative_to(store.paths.logs)):
        raise Problem(tr("共有する作業用フォルダーを選んでください。"))
    return selected


def save(store, app, *, files, offline, folder="", previous=None):
    key = checked_id(app["id"])
    setting = None
    if files or offline:
        if app["game"]:
            raise Problem(tr("アクセス制限を使うには、先にこのアプリの「ゲーム用 DirectX」をオフにしてください。"))
        selection = shared(store, folder) if files and folder else None
        setting = {"path": app["path"], "environment": app["environment"], "files": files,
                   "offline": offline, "folder": selection}
        probe(offline)
    envs = Environments(store)
    try:
        with envs.gate(app["environment"]), envs.lease(app["environment"]), store.transaction(write=True) as db:
            current = store.get("apps", key, db=db)
            existing = db.execute("SELECT rule FROM app_access WHERE app=?", (key,)).fetchone()
            if (any(app.get(k) != v for k, v in current.items())
                    or (_read(existing[0]) if existing else None) != previous):
                raise Problem(tr("アプリの設定が変わりました。もう一度選んでください。"))
            if setting:
                db.execute("INSERT INTO app_access VALUES (?,?) ON CONFLICT(app) DO UPDATE SET rule=excluded.rule",
                           (key, json.dumps(setting)))
            else:
                db.execute("DELETE FROM app_access WHERE app=?", (key,))
    except BlockingIOError as exc:
        raise Problem(tr("同じ環境のアプリをすべて閉じてから、アクセス制限を変更してください。")) from exc


def _base(offline):
    return [BWRAP, "--new-session", "--unshare-pid", *(["--unshare-net"] if offline else [])]


def probe(offline):
    try:
        subprocess.run([*_base(offline), "--ro-bind", "/", "/", "--proc", "/proc", "--", "/usr/bin/true"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       check=True, timeout=8, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(_UNAVAILABLE) from exc


def check(store, row, request, env):
    item = rule(store, row["path"])
    if item != request.get("access"):
        raise Problem(tr("アクセス制限の設定が変わりました。もう一度開いてください。"))
    if not item:
        return
    if item["environment"] != row["environment"] or item["path"] != row["path"]:
        raise Problem(tr("アプリの場所または環境が変わりました。アクセス制限を確認して保存し直してください。"))
    if request["game"] or request["mono"] or request["discord_setup"] or row["kind"] == "dependency":
        raise Problem(tr("ゲーム用 DirectX や追加機能のセットアップとアクセス制限は併用できません。"))
    if env["phase"] != "ready" and env["inode"] is not None:
        raise Problem(tr("設定を変更した環境は、先に初期化を完了してください。"))
    if item["files"]:
        folder = item["folder"]
        allowed = [store.paths.prefix(row["environment"])]
        if folder:
            if shared(store, folder["path"]) != folder:
                raise Problem(tr("共有するフォルダーの場所が変わりました。選び直してください。"))
            allowed.append(Path(folder["path"]))
        if any(not any(Path(f["path"]).is_relative_to(root) for root in allowed) for f in request["files"]):
            raise Problem(tr("共有範囲外のファイルがあります。アプリのアクセス制限で共有フォルダーを確認してください。"))
    probe(item["offline"])


def _filesystem(store, session, info, env, rule, stack, fds):
    mounts = ["--dev", "/dev", "--dir", "/tmp", "--perms", "0700", "--tmpfs", f"/tmp/.wine-{os.getuid()}",
              "--perms", "0700", "--tmpfs", f"/run/user/{os.getuid()}",
              "--perms", "0700", "--tmpfs", "/tmp/winharbor-tmp"]
    for path in _SYSTEM:
        if Path(path).is_dir():
            mounts.extend(("--ro-bind", path, path))

    def bind(path, *, identity=None, writable=False):
        # The selected directory may be renamed before bwrap processes its argv.
        # Pass the verified inode instead of resolving the source pathname again.
        fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        st = os.fstat(fd)
        if (stat.S_ISLNK(st.st_mode) or path.resolve(strict=True) != path
                or identity and list(file_identity(st))[:len(identity)] != list(identity)):
            raise Problem(tr("共有するファイルかフォルダーが変わりました。もう一度確認してください。"))
        fds.append(fd)
        mounts.extend(("--bind-fd" if writable else "--ro-bind-fd", str(fd), str(path)))

    prefix = session.prefix
    current = store.get("environments", prefix.name)
    bind(prefix, identity=(current["device"], current["inode"]), writable=True)
    allowed = [prefix]
    if folder := rule["folder"]:
        allowed.append(Path(folder["path"]))
        bind(allowed[-1], identity=folder["target"], writable=True)

    def covered(path):
        return any(path.is_relative_to(root) for root in (*allowed, *_SYSTEM))

    if not covered(Path(info.path)):
        bind(Path(info.path), identity=info.identity)
    # WinHarbor's Wine packages include private PE modules alongside their loader.
    packages = store.paths.data / "components"
    for binary in (session.wine.loader, session.wine.server):
        path = Path(binary)
        if covered(path):
            continue
        if path.is_relative_to(packages):
            package = packages / path.relative_to(packages).parts[0]
            bind(package)
            allowed.append(package)
        else:
            bind(path)
    display = re.fullmatch(r":(\d+)(?:\.\d+)?", env.get("DISPLAY", ""))
    if display:
        socket = Path("/tmp/.X11-unix") / ("X" + display[1])
        if socket.is_socket():
            bind(socket)
        auth = Path(env.get("XAUTHORITY", str(Path.home() / ".Xauthority")))
        if auth.is_absolute() and auth.is_file() and not covered(auth):
            bind(auth)
    for name in list(env):
        if name.startswith("XDG_") or name in ("DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "FONTCONFIG_FILE"):
            env.pop(name)
    env["TMPDIR"] = "/tmp/winharbor-tmp"
    env["XDG_CACHE_HOME"] = "/tmp/winharbor-tmp/cache"
    env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    # Missing home and drive directories must not silently accept temporary saves.
    mounts.extend(("--proc", "/proc", "--remount-ro", "/"))
    return mounts


# The Wine server in the private /tmp cannot be drained by the host. Preserve the
# launcher's status and wait inside the same namespaces, without parsing argv.
_WAIT = """
import os, subprocess, sys
code = subprocess.run(sys.argv[1:]).returncode
server = subprocess.run([os.environ['WINESERVER'], '-w']).returncode
sys.exit(code or server)
"""


def start(store, session, info, row, request, args, output, *, lease):
    item = request["access"]
    session.wait_server(timeout=1)
    if info.kind == "exe":
        session = game_files.keep_save_view(store, session, info, game=False)
    env = session.env.copy()
    env["WINHARBOR_JOB"] = processes.launch_tag(row["id"], info)
    cwd = working_directory(request["cwd"]) or str(Path(info.path).parent)
    pins = drives.routes(store, session.prefix) if info.kind == "msi" else ()
    launch = replace(session, env=env, gui_handles=info.gui and not (info.wine_builtin or session.local_dlls))
    with ExitStack() as stack:
        # The PID namespace reaper retains the exclusive flock even if a worker
        # is lost while an installer or a background child still has files open.
        fds = [lease]
        mounts = [*_base(item["offline"]), "--sync-fd", str(lease)]
        mounts.extend(_filesystem(store, session, info, env, item, stack, fds)
                      if item["files"] else ["--dev-bind", "/", "/", "--proc", "/proc"])
        mounts.extend(("--chdir", cwd, "--"))
        if inspect_file(info.path) != info:
            raise Problem(tr("起動前にファイルが変更されました。もう一度選択してください。"))
        command = launch.command(info, args, pins=pins)
        try:
            return subprocess.Popen([*mounts, "/usr/bin/python3", "-I", "-S", "-c", _WAIT, *command],
                                    env=env, pass_fds=tuple(fds), cwd="/", stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise Problem(_UNAVAILABLE) from exc
