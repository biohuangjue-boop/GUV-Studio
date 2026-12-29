"""Run the desktop handoff against a temporary five-frame sequence.

Run directly with Python on Windows or macOS. No browser launches or real project changes.
"""

import os
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep
from tkinter import messagebox, ttk
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener
from zipfile import ZipFile

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from guvstudio import __version__, updates
from guvstudio.cli import create_root
from guvstudio.project.templates import VIEWER
from guvstudio.review.session import DesktopReviewServer
from guvstudio.selection.postselection import load_project


def make_sequence(path):
    path.mkdir()
    for frame in range(5):
        plane = np.zeros((240, 320), np.uint16)
        for x, y, r in [(60, 60, 24), (110, 110, 26), (208, 80, 32), (220, 175, 40)]:
            cv2.circle(plane, (x + frame, y), r, 2000, 3)
        plane = cv2.GaussianBlur(plane, (5, 5), 1.0)
        cv2.imencode(".png", plane)[1].tofile(path / f"frame{frame + 8}.png")


def exercise(root, folder):
    errors = []

    def fail(*args, **kwargs):
        errors.append(args)

    root.report_callback_exception = fail
    messagebox.showerror = messagebox.showwarning = fail
    app = App(root)
    p = app.simple
    pages = []
    app.open_simple_page = lambda project, **kw: pages.append((Path(project), kw))
    app.directory.set(str(folder / "result"))
    app.params["workers"].set("2")

    def wait(until, timeout=75):
        deadline = monotonic() + timeout
        while not until():
            root.update()
            if errors:
                raise AssertionError(errors)
            if monotonic() >= deadline:
                raise AssertionError((app.task, app.status.get()))
            sleep(0.015)
        root.update()
        if errors:
            raise AssertionError(errors)

    def launch_advanced(text):
        def visit(parent):
            for item in parent.winfo_children():
                yield item
                yield from visit(item)

        p.advanced_button.invoke()
        editor = app.advanced_settings
        editor.withdraw()
        assert not app.advanced.winfo_manager() and p.winfo_manager()
        choice = next(w for w in visit(editor) if isinstance(w, ttk.Button) and w["text"] == text)
        choice.invoke()
        assert not editor.winfo_exists()

    # No outbound network access or real installations during automated tests.
    with patch("guvstudio.desktop.update_ui.webbrowser.open", return_value=True) as browser:
        p.feedback_button.invoke()
        browser.assert_called_once_with(updates.FEEDBACK)
    with patch("guvstudio.desktop.window.open_local") as opened:
        assert "使用说明" in p.manual_button["text"] and root.bind("<F1>")
        p.manual_button.invoke()
        app.manual_button.invoke()
        assert opened.call_count == 2
        assert all(c.args == (VIEWER / "使用说明.html",) for c in opened.call_args_list)
        assert (VIEWER / "使用说明.html").is_file()
    if sys.platform == "win32":
        check_windows_updates(app, p, folder, wait)
    elif sys.platform == "darwin":
        root.after_cancel(app.drop_timer)
        app.enable_drop()
        assert app.drop is not None and not hasattr(p, "update_button")
    testdata = folder / "sequence"
    make_sequence(testdata)
    app.import_files(list(reversed(sorted(testdata.glob("*.png")))))
    assert app.busy and app.task == "intake"
    wait(lambda: not app.busy)
    assert len(app.sources) == 1
    info = next(iter(app.source_info.values()))
    assert [f.stem for f in info.files] == [f"frame{n}" for n in range(8, 13)]
    app.import_files([testdata])
    wait(lambda: not app.busy)
    assert len(app.sources) == 1
    p.use_trial.set(True)
    p.detection_box.current(2)
    p.change_detection_policy()
    p.outline_box.current(1)
    p.change_outline_mode()
    assert not p.clear_only.get()
    # Translate a populated project. Changing the captions must not reset a selection,
    # alter its serialized settings, start work, or show the wrong help page.
    from guvstudio.language import preferred_language
    snapshot = p.run_settings()
    p.language_button.invoke()
    root.update()
    assert preferred_language() == "en" and p.language_button["text"] == "中文"
    assert p.run_settings() == snapshot and not app.busy
    assert p.outline_box.current() == 1 and p.detection_box.current() == 2
    assert not any("\u4e00" <= c <= "\u9fff" for c in p.outline_box.get())
    with patch("guvstudio.desktop.window.open_local") as opened:
        p.manual_button.invoke()
        opened.assert_called_once_with(VIEWER / "Guide.html")
    p.language_button.invoke()
    root.update()
    assert preferred_language() == "zh" and p.language_button["text"] == "English"
    assert p.run_settings() == snapshot and not errors
    launch_advanced("试跑")
    assert app.task == "simple_trial"
    wait(lambda: not app.busy)
    assert p.trial and pages[-1][1]["review"]
    assert len(p.trial.fields[0]["frames"]) == 3
    assert pages[-1][1]["query"]["workers"] == 2
    assert pages[-1][1]["query"]["trialFrames"] == 3
    p.draw()
    assert len(p.pick_points) == 4, (len(p.pick_points), p.counts_label["text"])
    old_photo = p.photo
    p.toggle_raw()
    assert all(p.canvas.itemcget(i, "state") == "hidden" for i in p.canvas.find_withtag("overlay"))
    p.toggle_raw()
    p.ranges["px"][0].set("30")
    p.strength_value.set(10)
    p.draw()
    assert p.photo is old_photo and "补测" not in p.stale_label["text"]
    p.strength_value.set(5)
    trial = p.trial
    assert "无需读取原图" in p.retry_explanation(), p.retry_explanation()
    p.trial_count.set("5")
    assert "试跑窗口" in p.retry_explanation(), p.retry_explanation()
    p.trial_count.set("3")
    p.retry_button.invoke()
    wait(lambda: not app.busy)
    assert p.trial.root != trial.root
    assert p.trial.study["simpleAnalysis"]["reusedFrom"] == trial.study["study"]
    assert p.trial.study["smartAnalysis"]["ranges"]["px"] == [30, 0]
    print("Trial preview, frame overlays, channel intake and cached trial filters passed.", flush=True)
    p.limit_enabled.set(True)
    p.limit_value.set("2")
    p.scope_box.current(3)
    p.edit_scope()
    p.scope_number.set("2")
    p.strength_value.set(7)
    wanted = p.run_settings()
    launch_advanced("运行全段并复核")
    assert wanted == p.run_settings()
    assert app.busy and app.task == "simple_full"
    wait(lambda: not app.busy)
    result = load_project(p.finished)
    cfg = result.study["simpleAnalysis"]
    assert cfg["topN"] == 2 and cfg["cohort"] == wanted.cohort
    assert cfg["relink"] == wanted.relink
    assert cfg["workers"] == 2
    assert len(result.fields[0]["frames"]) == 5
    assert p.can_continue_review()
    assert pages[-1][0] == result.root and not pages[-1][1].get("review")
    assert not (result.root / "正式统计").exists()
    assert "custom-export" in (result.root / "单球原图与轨迹.html").read_text("utf-8")
    assert all((result.root / name).is_file() for name in ("metric_export.js", "metric_export.css", "数据简表.html"))
    print("Advanced trial and full analysis share the modern workspace and export controls.", flush=True)
    with patch("webbrowser.open", return_value=True) as opened, patch(
        "guvstudio.desktop.library_ui._pref_file", return_value=folder / "library-settings.json"
    ):
        p.library_button.invoke()
        dlg = app.library_dialog
        assert not dlg.source.get()
        dlg.destroy()
        p.saved_button.invoke()
        browser = app.project_browser
        wait(lambda: not browser.loading)
        choice = next(k for k, entry in browser.visible.items() if entry.root == result.root)
        browser.tree.selection_set(choice)
        browser.describe()
        browser.library_button.invoke()
        dlg = app.library_dialog
        assert Path(dlg.source.get()) == result.root
        share = folder / "共享实验"
        share.mkdir()
        dlg.folder.set(str(share))
        dlg.author.set("示例")
        dlg.destination.set(str(folder / "取回"))
        dlg.primary.invoke()
        wait(lambda: not dlg.winfo_exists() or not dlg.primary.instate(["disabled"]))
        assert not dlg.winfo_exists(), dlg.status.get()
        opened.assert_called_once()
        with build_opener(ProxyHandler({})).open(opened.call_args.args[0], timeout=5) as page:
            assert b"new-experiment" in page.read()
        space = next(iter(app.desk.library_server.projects.values()))
        assert space.pending["stage"] == "review" and space.pending["frames"] == 5
        assert space.author == "示例" and space.library.list_records() == []
    print("Home, archive dialog, library session and five-frame analysis summary passed.", flush=True)
    p.scope_box.current(2)
    p.edit_scope()
    p.scope_number.set("3")
    p.run_button.invoke()
    wait(lambda: not app.busy)
    after = load_project(p.finished)
    assert after.study["simpleAnalysis"]["reusedFrom"] == result.study["study"]
    assert after.study["simpleAnalysis"]["cohort"] == {"mode": "reference", "frames": {"01_00": 3}}
    print("Full run, top N, relink level, timeline, reference and cached rescreen passed.", flush=True)
    server = DesktopReviewServer(
        activity=lambda state: app.messages.put(("web_activity", state)), task_lock=app.task_lock
    )
    app.review_server = server
    server._url(after.root, "单球原图与轨迹.html")
    local = build_opener(ProxyHandler({}))
    for doc in ("使用说明.html", "Guide.html", "给AI的说明.md", "数据简表.html", "metric_export.js",
                "metric_export.css", "ui_words.js", "review_words.js", "workspace_ui.css", "review_nav.js"):
        with local.open(server._url(after.root, doc), timeout=5) as guide:
            assert guide.read() == (VIEWER / doc).read_bytes()
    for lang in ("en", "zh"):
        p.language_button.invoke()
        with local.open(server._url(after.root, "ui_locale.js"), timeout=5) as response:
            js = response.read()
            assert js.startswith(f'window.GUVLanguageDefault="{lang}";'.encode())
            assert js.endswith((VIEWER / "ui_locale.js").read_bytes())
    print("Desktop, F1 binding and local review documentation passed.", flush=True)
    settings = p.run_settings().payload()
    settings.update(workers=3, clearOnly=True, topN=1)
    status, _ = server.submit(server.by_root[after.root], settings)
    assert status == 202, status
    wait(lambda: app.handled_web_job == 1 and not app.busy)
    assert app.params["workers"].get() == "3"
    assert p.limit_value.get() == "1" and p.clear_only.get() and p.can_continue_review()
    assert p.finished != after.root
    result = p.finished
    server._url(result, "单球原图与轨迹.html")
    status, _ = server.submit(server.by_root[result], dict(action="confirm"))
    assert status == 202, status
    wait(lambda: app.handled_web_job == 2 and not app.busy)
    assert p.finished != result
    assert (p.finished / "正式统计/入选组逐帧汇总.csv").is_file()
    assert "../数据简表.html" in (p.finished / "正式统计/index.html").read_text("utf-8")
    assert p.can_continue_review()
    p.share_button.invoke()
    assert app.task == "archive"
    wait(lambda: not app.busy)
    package = p.finished.with_name(p.finished.name + ".zip")
    with ZipFile(package) as zipped:
        assert zipped.testzip() is None
        expected = [
            "使用说明.html",
            "给AI的说明.md",
            "正式统计/入选组逐帧汇总.csv",
            "单球原图与轨迹.html",
            "viewer.js",
            "review_data.js",
            "data/study.js",
        ]
        assert all(p.finished.name + "/" + name in zipped.namelist() for name in expected)
        for doc in ("使用说明.html", "Guide.html", "给AI的说明.md", "数据简表.html", "metric_export.js",
                "metric_export.css", "ui_words.js", "review_words.js", "workspace_ui.css", "review_nav.js"):
            assert zipped.read(p.finished.name + "/" + doc) == (VIEWER / doc).read_bytes()
    assert not errors, errors
    print(
        "Desktop review server, browser parameter adoption, confirmed statistics and ZIP passed.", flush=True
    )
    app.close()


def check_windows_updates(app, p, folder, wait):
    current = updates.Release(__version__, 100, "0" * 64, "test")
    with patch.object(updates, "check_latest", return_value=current):
        p.update_button.invoke()
        ui = app.update_window
        wait(lambda: ui.title.get() == "当前无需更新")
        assert not ui.action.winfo_manager()
        ui.dismiss.invoke()
        assert ui.closed and not app.busy
    with patch.object(
        updates, "check_latest", side_effect=[updates.LocalProxyUnavailable("local proxy"), current, current]
    ) as network:
        p.update_button.invoke()
        ui = app.update_window
        wait(lambda: ui.title.get() == "本机代理连接失败")
        assert not ui.direct and network.call_count == 1 and ui.action["text"] == "直连重试"
        ui.action.invoke()
        wait(lambda: ui.title.get() == "当前无需更新")
        assert network.call_args.kwargs["direct"] is True
        ui.close()
        p.update_button.invoke()
        ui = app.update_window
        wait(lambda: ui.title.get() == "当前无需更新")
        assert not ui.direct and network.call_args.kwargs["direct"] is False
        ui.close()
    new = updates.Release("9999.0.1", 100, "1" * 64, "mock version")
    with (
        patch.object(updates, "check_latest", return_value=new),
        patch.object(updates, "installation", return_value=folder),
        patch.object(updates, "download") as download,
        patch.object(updates, "launch") as launch,
    ):
        p.update_button.invoke()
        ui = app.update_window
        wait(lambda: ui.title.get().startswith("发现新版"))
        assert ui.action["text"] == "下载并更新" and not download.called
        app.task_lock.acquire()
        try:
            ui.action.invoke()
            assert ui.title.get() == "正在分析或复核" and not download.called
        finally:
            app.task_lock.release()
        dest = folder / "mock.exe"
        dest.write_bytes(b"synthetic")
        download.return_value = dest
        launch.side_effect = OSError("blocked")
        ui.action.invoke()
        wait(lambda: ui.title.get() == "未能启动安装")
        launch.assert_called_once_with(dest, new)
        assert not app.task_lock.locked()
        ui.close()
        assert not dest.exists()
    with patch.object(updates, "check_latest", side_effect=updates.UpdateError("offline")):
        p.update_button.invoke()
        ui = app.update_window
        wait(lambda: ui.title.get() == "更新未完成")
        assert ui.action["text"] == "重试" and ui.detail.get() == "offline"
        ui.close()
    print("Update, feedback, busy-task guard and error recovery passed.", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="guv-start-") as path:
        with patch.dict(os.environ, LOCALAPPDATA=path):
            root = create_root()
            root.withdraw()
            exercise(root, Path(path))
