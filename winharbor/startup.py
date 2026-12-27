"""Follow startup separately from the lifetime of a shared Wine server."""

import time

from .common import digest
from .i18n import tr
from .jobs import PHASES, launch_failed
from .widgets import GLib, report_errors, text
from .workspace import task


class LaunchMonitor:
    def review_launch(self, form, record, info, start):
        """Confirm a changed image in place. Do not carry forward desktop trust."""
        previous = self.jobs.known_digest(record, info)
        if not previous:
            form.invoke(lambda: start(record))
            return

        def ready(fingerprint):
            if fingerprint == previous:
                start(record, fingerprint)
                return
            self.show_change(form, info, fingerprint)

            def approve():
                current = self.apps.confirm(record, info, game=bool(record["game"]), fingerprint="")
                start(current, fingerprint)

            form.submit(tr("変更を確認して開く"), approve)

        task(self.app, form, tr("アプリを確認中…"), lambda _: digest(info), ready)

    @staticmethod
    def show_change(form, info, fingerprint):
        form.append(text(tr("アプリ本体が変更されました。ご自身で更新し、配布元を信頼できる場合のみ開いてください。"),
                         "warning"), text(info.path, selectable=True),
                    text("SHA-256  " + fingerprint, "caption", selectable=True))

    def watch(self, form, key, *, installer=False, game=False, pending=None, review=None):
        """Show setup progress without waiting for other applications to terminate."""
        form.dismiss.set_label(tr("閉じる"))
        form.busy(tr("起動を待っています…"))
        self.app.refresh()
        first_pid = None
        probing = shown = False
        next_probe = 0.0

        def observed(visible):
            nonlocal probing, shown
            probing, shown = False, visible

        def poll():
            nonlocal first_pid, probing, next_probe
            if not form.get_visible():
                return GLib.SOURCE_REMOVE
            with report_errors(form.failure):
                job = self.jobs.get(key)
                if job["phase"] in ("stopped", "app_stopped"):
                    self.saved(form, PHASES[job["phase"]])
                    return GLib.SOURCE_REMOVE
                if (job["phase"] in ("failed", "lost") or job["error"]
                        or (job["code"] and job["phase"] not in ("stopping", "app_stopping"))):
                    self._launch_problem(form, job, installer=installer, game=game, pending=pending, review=review)
                    return GLib.SOURCE_REMOVE
                form.busy(tr("終了を確認中…") if job["phase"] == "draining" else PHASES[job["phase"]])
                if installer:
                    if job["code"] is not None and job["phase"] != "running":
                        self.app.installers.finished(form, job, game=game, pending=pending)
                        return GLib.SOURCE_REMOVE
                    if job["pid"] is not None:
                        form.busy(tr("この画面を閉じてもインストールは続きます。"))
                    return GLib.SOURCE_CONTINUE
                if job["pid"] is not None and first_pid is None:
                    first_pid = time.monotonic()
                if job["ended"] is not None:
                    msg = tr("環境を初期化しました") if job["kind"] == "init" else tr("「{0}」の処理が終了しました", job["title"])
                    self.saved(form, msg)
                    return GLib.SOURCE_REMOVE
                now = time.monotonic()
                if first_pid is not None and (shown or now - first_pid >= 2):
                    message = (tr("「{0}」のウィンドウを確認しました", job["title"]) if shown
                               else tr("「{0}」に起動を依頼しました", job["title"]))
                    self.saved(form, message)
                    self._monitor_start(key)
                    return GLib.SOURCE_REMOVE
                if first_pid is not None and not probing and now >= next_probe and job["kind"] == "exe":
                    probing, next_probe = True, now + 0.45
                    self.app.background(lambda: self.jobs.visible(key), observed)
                return GLib.SOURCE_CONTINUE
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(160, poll)

    def _monitor_start(self, key):
        deadline = time.monotonic() + 15

        standalone = not self.app.window
        if standalone:
            self.app.hold()

        def check():
            keep = tick()
            if not keep and standalone:
                self.app.release()
            return keep

        def tick():
            with report_errors(lambda exc: self.app.notify(str(exc))):
                job = self.jobs.get(key)
                if launch_failed(job) or job["error"]:
                    if standalone:
                        form = self.form(tr("アプリの起動"))
                        form.present()
                        self._launch_problem(form, job, installer=False,
                                             game=False, pending=None, review=None)
                        return GLib.SOURCE_REMOVE
                    self.app.notify(tr("「{0}」の起動中に問題がありました", job["title"]),
                                    action=tr("ログを表示"), callback=lambda: self.log(job))
                    return GLib.SOURCE_REMOVE
                return not job["ended"] and time.monotonic() < deadline
            return GLib.SOURCE_REMOVE

        GLib.timeout_add_seconds(1, check)
