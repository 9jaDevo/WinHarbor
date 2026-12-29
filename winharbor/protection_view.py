"""Document history, recovery and per-app access settings."""

from datetime import datetime
from pathlib import Path

from . import access, protection
from .common import Problem
from .i18n import tr
from .widgets import (
    Form,
    alert,
    button,
    choose_file,
    file_entry,
    listing,
    row,
    text,
    toggle,
)
from .workspace import task


def _stamp(value, *, seconds=False):
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def _backup_size(size):
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size / 1024:.2f} KiB"
    return f"{size / 1024**2:.2f} MiB"


def settings(app):
    form = app.dialogs.form(tr("ファイルの保護と履歴"), width=565, height=605)
    history, backup = protection.options(app.store)
    keep = toggle(tr("最近開いたファイルを記録"), history,
                  tr("Windows アプリに渡した直近 50 件のファイル名と場所を、この PC に記録します。"))
    copy = toggle(tr("文書を開く前にバックアップ"), backup,
                  tr("渡すファイルごとに控えを作ります。フォルダーの中身はコピーしません。"))
    form.append(listing(keep, copy),
                text(tr("控えは自動で削除しません。空き容量が足りない場合など、コピーに失敗したときは起動を中止します。"),
                     "dim-label"),
                button(tr("最近開いたファイル"), lambda: form.invoke(lambda: recent(app, parent=form))),
                button(tr("文書のバックアップを開く"), lambda: form.invoke(lambda: _copies(app, form))),
                text(tr("アプリごとのアクセス制限"), "heading"),
                text(tr("通常の Windows アプリは Linux 側のファイルを読み書きし、外部と通信できます。"
                        "制限しても完全には隔離できません。信頼できるアプリだけを開いてください。"), "dim-label"))
    apps = app.apps.list()
    if apps:
        configured = {r["app"] for r in app.store.query("SELECT app FROM app_access")}
        choices = listing()
        for record in apps:
            active = record["id"] in configured
            status = tr("制限あり") if active else tr("制限なし")
            edit = button(tr("設定"), lambda item=record: form.invoke(lambda: _limits(app, form, item)))
            choices.append(row(record["name"], f'{status}  ·  {record["env_name"]}', controls=(edit,)))
        form.append(choices)
    else:
        form.append(text(tr("アプリを一覧に追加すると、ここでファイルや通信を制限できます。")))

    saved = (history, backup)

    def change(control, _):
        def apply():
            nonlocal saved
            selected = (keep.get_active(), copy.get_active())
            if selected == saved:
                return
            try:
                protection.configure(app.store, history=selected[0], backup=selected[1])
            except Exception:
                control.set_active(saved[0 if control is keep else 1])
                raise
            saved = selected
            app.refresh()

        form.invoke(apply)

    for control in (keep, copy):
        control.connect("notify::active", change)
    form.present()
    return form


def _limits(app, parent, record):
    form = Form(app, parent, tr("アプリのアクセス制限"), width=560, height=585)
    previous = access.rule(app.store, record["path"])
    values = previous or {}
    limit = toggle(tr("Linux のファイルを制限"), values.get("files", False),
                   tr("C ドライブと、下で指定した作業フォルダーに保存できます。"))
    location = (values.get("folder") or {}).get("path", "")
    folder = file_entry(form, tr("共有するフォルダー（任意）"), location, programs=False, folder=True)
    folder.set_visible(limit.get_active())
    limit.connect("notify::active", lambda *_: folder.set_visible(limit.get_active()))
    offline = toggle(tr("外部との直接通信を制限"), values.get("offline", False),
                     tr("インターネットや LAN への直接接続を止めます。ほかのアプリを介した通信は防げません。"))
    form.append(text(record["name"], "title-2"), text(record["path"], "caption", selectable=True),
                listing(limit, folder, offline),
                text(tr("共有フォルダー内の保存や削除は Linux 側にも反映されます。空欄にすると作業フォルダーを共有しません。"
                        "アプリ本体、Wine、システムファイル、画面の表示に必要な情報は読み取れます。")),
                text(tr("制限付きの起動には bubblewrap が必要です。同じ環境のアプリは同時に起動できません。"
                        "ゲーム用 DirectX やブラウザー連携などは利用できません。"), "dim-label"))

    def save():
        selected = {"files": limit.get_active(), "offline": offline.get_active(), "folder": folder.get_text()}

        def saved(_):
            form.close()
            parent.close()
            settings(app)

        task(app, form, tr("アクセス制限を確認中…"),
             lambda _: access.save(app.store, record, **selected, previous=previous), saved)

    form.submit(tr("保存"), save)
    form.present()


def recent(app, *, parent=None):
    form = Form(app, parent or app.window, tr("最近開いたファイル"), width=600, height=545)
    entries = protection.history(app.store)
    enabled, _ = protection.options(app.store)
    if not enabled:
        form.append(text(tr("履歴の記録はオフです。「設定」の「ファイルの保護と履歴」でオンにできます。")))
        if not parent:
            def configure():
                form.close()
                settings(app)

            form.append(button(tr("ファイルの保護と履歴"), app.guard(configure)))
    if not entries:
        form.append(text(tr("まだ履歴はありません。")))
        form.present()
        return form
    form.append(text(tr("アプリに渡したファイルと、そのときの Windows の場所です。"
                        "「変更あり」には、ほかのアプリや Linux 側での変更も含まれます。"), "dim-label"))

    def reopen(item):
        if protection.state(item) == "missing":
            raise Problem(tr("ファイルの場所を確認できません。"))
        app.folders.choose_app([item["path"]], precise=True)
        form.close()
        if parent:
            parent.close()

    def loaded(states):
        view = listing()
        for item, status in zip(entries, states):
            source = Path(item["path"])
            jump = button(tr("保存先を開く"), lambda path=source.parent: form.invoke(
                lambda: app.folders.reveal_folder(path)), "folder-open-symbolic", compact=True, style="flat")
            options = [jump]
            if status != "missing":
                options.append(button(tr("開く"), lambda value=item: form.invoke(lambda: reopen(value))))
            badge = {"changed": tr("変更あり"), "missing": tr("場所を確認できません"),
                     "unchanged": tr("アプリに渡したファイル")}[status]
            line = row(source.name, f'{badge}  ·  {item["title"]}  ·  {_stamp(item["started"])}\n'
                       f'{source}  ↔  {item["windows"]}', controls=options)
            line.set_subtitle_lines(5)
            view.append(line)
        form.append(view)

    def clear():
        protection.clear_history(app.store)
        app.dialogs.saved(form, tr("ファイルの履歴を消去しました。"))

    form.append(button(tr("履歴を消去"), lambda: alert(
        form, tr("ファイルの履歴を消去しますか？"), tr("元のファイルとバックアップは残ります。"),
        confirm=tr("消去"), action=lambda: form.invoke(clear))))
    form.present()
    task(app, form, tr("ファイルを確認中…"), lambda _: [protection.state(item) for item in entries], loaded)
    return form


def _copies(app, parent):
    form = Form(app, parent, tr("文書のバックアップ"), width=560, height=520)
    form.append(text(tr("復元するフォルダーを選ぶと、ファイル名に restored と識別番号を付けて保存します。"
                        "同じ名前のファイルがあっても上書きしません。")))
    view = listing()
    more = button(tr("さらに表示"), lambda: form.invoke(load))

    def restore(entry):
        def selected(directory):
            def saved(path):
                alert(form, tr("別のファイルに復元しました"), str(path),
                      confirm=tr("保存先を開く"), destructive=False,
                      action=lambda: form.invoke(lambda: app.folders.reveal_folder(path.parent)))

            task(app, form, tr("復元中…"), lambda _: protection.restore(app.store, entry, directory), saved)

        choose_file(form, selected, programs=False, folder=True, title=tr("復元するフォルダーを選択"))

    cursor = None

    def load():
        nonlocal cursor
        first_page = cursor is None
        entries, cursor = protection.backup_page(app.store, before=cursor)
        if not entries and first_page:
            form.append(text(tr("文書のバックアップはまだありません。")))
        for item in entries:
            action = button(tr("復元"), lambda value=item: form.invoke(lambda: restore(value)))
            stamp = _stamp(item["created"], seconds=True)
            summary = f'{stamp}  ·  {item["id"][:8]}  ·  {_backup_size(item["size"])}\n{item["path"]}'
            view.append(row(Path(item["path"]).name, summary, controls=(action,)))
        more.set_visible(cursor is not None)

    form.append(view, more)
    load()
    form.present()
