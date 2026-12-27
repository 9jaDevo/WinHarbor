"""Read-only capability checks, separate from configuration and downloads."""

import os
import subprocess

from . import components, graphics, media, resolve
from .common import Problem
from .i18n import tr


def encoder_status(session):
    if os.environ.get("WINHARBOR_DISABLE_ADAPTERS") == "1":
        return tr("互換機能が無効です。")
    if session.wine.version != "11.0" or session.env.get("WINEARCH") != "win64":
        return tr("この機能には検証済みの Wine 11.0 と 64 bit の環境が必要です。")
    if not media.verified_builtin(session):
        return tr("Wine 標準の動画用 DLL が未確認の版です。既存の DLL は変更しません。")
    if not media._probe(session):
        return tr("GStreamer の openh264enc または nvcudah264enc が必要です。")
    payload = media._payload()
    directory = media.bundle_id(payload)
    path = session.prefix / "drive_c/WinHarbor Media" / directory
    if path.resolve() != path or (path.exists() and not media._installed(path, payload)):
        return tr("追加のエンコーダーを確認できません。既存のファイルは変更しません。")
    if path.exists() and media._registered(session.prefix, directory) == set(payload):
        return tr("H.264 と AAC を登録済みです。")
    return tr("準備に必要な条件を満たしています。ほかのアプリを閉じてから 64 bit アプリを起動してください。")


def check(envs, env):
    wine = envs.wine(env)
    prefix = envs.prefix(env)
    results = [(tr("実行環境"), f'{env["name"]} · Wine {wine.version} · {env["arch"]}')]
    if not prefix or env["phase"] != "ready":
        status = tr("初期化した後で確認できます。")
    else:
        try:
            status = encoder_status(wine.session(prefix, env["arch"]))
        except (OSError, Problem, subprocess.TimeoutExpired) as exc:
            status = tr("確認できませんでした。{0}", exc)
    results.append(("Media Foundation · H.264 / AAC", status))
    try:
        graphics.check(envs.store, env, wine)
        status = tr("DXVK と VKD3D-Proton を導入済みです。")
    except Problem as exc:
        status = str(exc)
    results.append(("DirectX", status))
    try:
        for component in resolve.COMPONENTS:
            components.check_platform(component)
        graphics.check_runtime(env, wine)
        status = (tr("対象のアプリで準備できます。") if resolve.driver_present()
                  else tr("NVIDIA のドライバーが見つかりません。"))
    except Problem as exc:
        status = str(exc)
    results.append(("NVIDIA CUDA", status))
    return results


def inspect(envs):
    gpu = graphics.gpu(envs.store)
    result = [("Vulkan", gpu["message"] or ", ".join(item["name"] for item in gpu["devices"]))]
    for env in envs.list():
        try:
            result.extend(check(envs, env))
        except (OSError, Problem) as exc:
            result.append((env["name"], str(exc)))
    if len(result) == 1:
        result.append((tr("実行環境"), tr("最初のアプリを追加してから、もう一度確認してください。")))
    return result


def show(app):
    from .widgets import listing, row, text
    from .workspace import task

    form = app.dialogs.form(tr("この PC の診断"), width=560, height=580)
    form.append(text(tr("この PC で使える機能を調べます。個々のアプリでの書き出しや再生は、短い素材でお試しください。")))

    def display(results):
        form.busy("")
        for name, description in results:
            form.append(listing(row(name, description)))

    form.present()
    task(app, form, tr("確認中…"), lambda _: inspect(app.envs), display)
