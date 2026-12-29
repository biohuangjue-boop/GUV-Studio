"""Opt-in version notices, manual installation and public feedback. Network I/O runs outside the Tk thread."""

import tkinter as tk
import webbrowser
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.words import tr
from guvstudio import __version__, updates


def open_link(app, url):
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    app.root.clipboard_clear()
    app.root.clipboard_append(url)
    app.status.set("已复制 GitHub 链接，请粘贴到浏览器。")


def check_updates(app):
    for panel in app.desk.cards:
        active = getattr(panel, "update_window", None)
        if active and not active.closed:
            active.window.lift()
            return
    app.update_window = UpdateWindow(app)


class UpdateWindow:
    def __init__(self, app):
        self.app = app
        self.closed = False
        self.direct = False
        self.cancel = Event()
        self.queue = Queue()
        self.timer = self.ready = None
        window = self.window = tk.Toplevel(app.root)
        window.title(tr("检查更新 · GUV Studio"))
        window.transient(app.root)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _: self.close())
        panel = ttk.Frame(window, padding=(22, 18))
        panel.pack(fill="both", expand=True)
        ui.Label(panel, text=f"GUV Studio  ·  当前版本 {__version__}", style="Hint.TLabel").pack(anchor="w")
        self.title = tk.StringVar(window)
        self.detail = tk.StringVar(window)
        ui.Label(panel, textvariable=self.title, font=("Microsoft YaHei UI", 14, "bold")).pack(
            anchor="w", pady=(8, 5)
        )
        span = int(440 * app.ui_scale)
        ui.Label(panel, textvariable=self.detail, wraplength=span, justify="left").pack(anchor="w")
        self.progress = ttk.Progressbar(panel, length=span, maximum=100, style="Slim.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(15, 14))
        self.notice = app.desk.notice
        if self.notice:
            self.auto = tk.BooleanVar(window, self.notice.enabled)
            self.auto_button = ui.Checkbutton(
                panel, text="启动时检查 GitHub 更新（每天最多一次，仅提示）",
                variable=self.auto, command=self.set_notice,
            )
            self.auto_button.pack(anchor="w", pady=(0, 10))
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x")
        ui.Button(buttons, text="版本页", command=lambda: open_link(app, updates.LATEST)).pack(side="left")
        self.action = ui.Button(buttons, style="Primary.TButton")
        self.dismiss = ui.Button(buttons, text="关闭", command=self.close)
        self.dismiss.pack(side="right")
        self.check()
        window.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - window.winfo_reqwidth()) // 2
        y = app.root.winfo_rooty() + max(10, (app.root.winfo_height() - window.winfo_reqheight()) // 3)
        window.geometry(f"+{max(0, x)}+{max(0, y)}")
        window.grab_set()

    def set_notice(self):
        try:
            self.notice.toggle(self.auto.get())
        except OSError:
            self.auto.set(self.notice.enabled)
            self.detail.set("未能保存更新提醒偏好，已保留原设置。")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.cancel.set()
        if self.timer:
            self.window.after_cancel(self.timer)
        self.progress.stop()
        if self.ready:
            try:
                self.ready.unlink(missing_ok=True)
            except OSError:
                pass
        self.window.destroy()
        # Tk variables must be released on this thread, including on mid-download cancel.
        self.title = self.detail = self.auto = None
        self.app.update_window = None

    def display(self, title, detail, button=None, command=None):
        self.title.set(title)
        self.detail.set(detail)
        self.dismiss.configure(text="关闭")
        self.action.pack_forget()
        if button:
            self.action.configure(text=button, command=command)
            self.action.pack(side="right", padx=(0, 7))

    def work(self, action, completed):
        self.dismiss.configure(text="取消")

        cancel, queue = self.cancel, self.queue

        def worker():
            try:
                result = action()
                if cancel.is_set() and hasattr(result, "unlink"):
                    result.unlink(missing_ok=True)
                    return
                queue.put(("done", result))
            except updates.LocalProxyUnavailable as error:
                queue.put(("proxy", str(error)))
            except updates.UpdateError as error:
                queue.put(("error", str(error)))
            except Exception:
                queue.put(("error", "请检查网络、磁盘空间和写入权限，再试一次。"))

        def poll():
            self.timer = None
            try:
                while True:
                    kind, data = self.queue.get_nowait()
                    if kind == "progress":
                        done, total = data
                        self.progress.configure(value=100 * done / total)
                        self.title.set(f"正在下载  ·  {done / 2**20:.1f} / {total / 2**20:.1f} MB")
                    else:
                        self.progress.stop()
                        self.progress.configure(mode="determinate", value=0)
                        if kind == "proxy":
                            self.display("本机代理连接失败", data, "直连重试", self.retry_direct)
                        elif kind == "error":
                            self.display("更新未完成", data, "重试", self.check)
                        else:
                            completed(data)
                        return
            except Empty:
                self.timer = self.window.after(80, poll)

        Thread(target=worker, name="GUV update", daemon=True).start()
        poll()

    def retry_direct(self):
        self.direct = True
        self.check()

    def check(self):
        method = "本次直连 GitHub" if self.direct else "正在向 GitHub"
        self.display("正在检查更新", method + " 查询最新正式版。不会上传图像或项目。")
        self.progress.configure(mode="indeterminate")
        self.progress.start(20)
        cancel, direct = self.cancel, self.direct
        self.work(lambda: updates.check_latest(cancel, direct=direct), self.checked)

    def checked(self, release):
        if self.notice:
            self.notice.record(release)
        if not release.newer():
            self.display("当前无需更新", f"GitHub 最新正式版为 {release.version}。")
            return
        self.release = release
        heading = f"发现新版 {release.version}  ·  {release.size / 2**20:.0f} MB"
        if not updates.installation():
            self.display(
                heading, release.notes + "\n\n当前为便携版或源码版。请从版本页下载安装版，现有目录将保留。"
            )
            return
        self.display(
            heading,
            release.notes + "\n\n请先保存复核修改。下载通过校验后，软件将关闭并自动安装、重启。",
            "下载并更新",
            self.download,
        )

    def busy(self):
        return self.app.desk.running()

    def download(self):
        if self.busy():
            self.display("正在分析或复核", "当前任务结束后再更新。", "下载并更新", self.download)
            return
        root = updates.installation()
        if root is None:
            self.display("安装位置已更改", "请从版本页下载安装包。")
            return
        self.display("正在连接 GitHub", "下载完成会校验安装包。取消不会影响已安装的版本。")
        release, cancel, queue, direct = self.release, self.cancel, self.queue, self.direct
        self.work(
            lambda: updates.download(
                release, root / "updates", cancel, lambda i, n: queue.put(("progress", (i, n))), direct=direct
            ),
            self.install,
        )

    def install(self, path):
        self.ready = path
        acquired = []
        if not self.busy():
            for panel in self.app.desk.cards:
                if not panel.task_lock.acquire(blocking=False):
                    break
                acquired.append(panel.task_lock)
        if not acquired or len(acquired) != len(self.app.desk.cards):
            for lock in acquired:
                lock.release()
            self.display(
                "下载已完成",
                "请等待分析或复核任务结束，再安装并重启。",
                "安装并重启",
                lambda: self.install(path),
            )
            return
        try:
            updates.launch(path, self.release)
        except (OSError, updates.UpdateError):
            for lock in acquired:
                lock.release()
            self.display("未能启动安装", "请关闭其他 GUV Studio 窗口，或从版本页重新下载安装包。")
            return
        # Keep task_lock until the local review server is down. No job may start during handoff.
        self.ready = None
        self.close()
        self.app.close()
