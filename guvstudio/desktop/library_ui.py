"""Enter a library from the desktop. The browser cannot choose filesystem paths."""

import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from uuid import uuid4

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.words import tr
from guvstudio.project.registry import local_folder

_pref_lock = threading.Lock()


def _pref_file():
    return local_folder("项目库") / "本机设置.json"


def _preferences():
    try:
        obj = json.loads(_pref_file().read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            return {k: v for k, v in obj.items() if isinstance(v, str) and v.strip()}
    except (ValueError, OSError):
        pass
    return {}


def _remember(**changes):
    with _pref_lock:
        path = _pref_file()
        tmp = path.with_name(uuid4().hex + ".tmp")
        try:
            path.parent.mkdir(exist_ok=True, parents=True)
            tmp.write_text(json.dumps({**_preferences(), **changes}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _open_space(folder, source, destination, author, default_folder):
    from guvstudio.library.session import Workspace
    from guvstudio.library.store import Library

    def absolute(value):
        path = Path(value).expanduser()
        if not value or not path.is_absolute():
            raise ValueError("请选择完整的目录路径。")
        return path

    base = absolute(folder)
    src = absolute(source) if source else None
    dest = absolute(destination)
    if base == default_folder:
        base.mkdir(parents=True, exist_ok=True)
    path = base if base.name.casefold() == "guv-library" else base / "GUV-Library"
    location = path.resolve()
    if src and (location.is_relative_to(src.resolve()) or src.resolve().is_relative_to(location)):
        raise ValueError("请分开存放项目库和分析项目。")
    if dest.resolve().is_relative_to(location):
        raise ValueError("请把取回目录设在项目库以外。")
    if dest.exists() and not dest.is_dir():
        raise ValueError("请为取回的结果选择文件夹。")
    if "GUV-Library".casefold() in (p.casefold() for p in path.parent.parts):
        raise ValueError("请直接选择 GUV-Library 文件夹，不要选择库内的子目录。")
    return Workspace(Library(base), src, dest, author, lambda value: _remember(author=value))


class LibraryDialog(tk.Toplevel):
    def __init__(self, app, project=None):
        super().__init__(app.root)
        self.withdraw()
        self.app = app
        self.title(tr("GUV Studio · 项目库"))
        self.transient(app.root)
        self.resizable(True, False)
        self.timer = None
        self.messages = queue.Queue()
        prefs = _preferences()
        docs = Path.home() / "Documents"
        self.default_folder = docs / "GUV项目库"
        self.folder = tk.StringVar(self, prefs.get("folder", str(self.default_folder)))
        self.author = tk.StringVar(self, prefs.get("author", ""))
        self.source = tk.StringVar(self, str(project or ""))
        self.destination = tk.StringVar(self, prefs.get("destination", str(docs / "GUV取回结果")))
        self.status = tk.StringVar(self, "仅在项目库页面点保存后才归档分析结果。请保持桌面程序运行。")
        box = ttk.Frame(self, style="Card.TFrame", padding=(22, 18))
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        self.controls = []

        def label(text, row):
            ui.Label(box, text=text, style="Line.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 14), pady=6
            )

        def info(text, row):
            ui.Label(box, text=text, style="Hint.TLabel", wraplength=570, justify="left").grid(
                row=row, column=0, columnspan=3, sticky="w", pady=(0, 11)
            )

        def path_entry(title, row, var):
            label(title, row)

            def browse():
                path = filedialog.askdirectory(parent=self, mustexist=True, title=tr(title))
                if path:
                    var.set(path)

            inp = ttk.Entry(box, textvariable=var, width=48)
            inp.grid(row=row, column=1, sticky="ew", pady=5)
            inp.xview_moveto(1)
            choose = ui.Button(box, text="选择…", width=7, command=browse)
            choose.grid(row=row, column=2, padx=(8, 0))
            self.controls.extend([choose, inp])

        ui.Label(box, text="打开项目库", style="Line.TLabel", font=("Microsoft YaHei UI", 15, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )
        info("先在本机试用，或选择团队共用的群晖文件夹。首次打开会在该处建立 GUV-Library。", 1)
        path_entry("项目库位置", 2, self.folder)
        label("我的姓名", 3)
        name = ttk.Entry(box, textvariable=self.author)
        name.grid(row=3, column=1, sticky="ew", pady=5)
        self.controls.append(name)
        info("姓名用于版本署名，可稍后填写。访问权限由共享文件夹管理。", 4)
        ttk.Separator(box).grid(row=5, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        path_entry("关联分析（可选）", 6, self.source)
        bar = ttk.Frame(box, style="Card.TFrame")
        bar.grid(row=7, column=1, sticky="w", pady=(0, 6))
        current = getattr(app.simple, "finished", None)
        if current:
            attach = ui.Button(bar, text="使用当前结果", command=lambda: self.source.set(str(current)))
            attach.pack(side="left", padx=(0, 8))
            self.controls.append(attach)
        clear = ui.Button(bar, text="不关联", command=lambda: self.source.set(""))
        clear.pack(side="left")
        self.controls.append(clear)
        path_entry("取回到本机", 8, self.destination)
        info("可归档待复核或已确认的结果，不复制原始成像文件。每次取回会创建独立副本。", 9)
        self.feedback = ui.Label(
            box, textvariable=self.status, style="Hint.TLabel", wraplength=560, justify="left"
        )
        self.feedback.grid(row=10, column=0, columnspan=3, sticky="w", pady=(0, 12))
        foot = ttk.Frame(box, style="Card.TFrame")
        foot.grid(row=11, column=0, columnspan=3, sticky="ew")
        self.primary = ui.Button(foot, text="打开项目库", style="Primary.TButton", command=self.connect)
        self.primary.pack(side="right")
        self.controls.append(self.primary)
        ui.Button(foot, text="关闭", command=self.destroy).pack(side="right", padx=9)
        self.update_idletasks()
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        self.deiconify()
        self.grab_set()
        name.focus_set()

    def connect(self):
        params = [var.get().strip() for var in (self.folder, self.source, self.destination, self.author)]
        params.append(self.default_folder)
        self.status.set("正在检查目录和分析记录，请稍候…")
        self.feedback.configure(foreground="#245961")
        for item in self.controls:
            item.state(["disabled"])
        mailbox = self.messages

        def worker():
            try:
                mailbox.put(_open_space(*params))
            except Exception as exc:
                mailbox.put(str(exc) or "无法读取项目库，请检查目录与访问权限。")

        threading.Thread(target=worker, name="GUV library connection", daemon=True).start()
        self.timer = self.after(65, self.poll)

    def poll(self):
        self.timer = None
        try:
            result = self.messages.get_nowait()
        except queue.Empty:
            self.timer = self.after(100, self.poll)
            return
        try:
            if isinstance(result, str):
                raise ValueError(result)
            from guvstudio.library.session import DesktopLibrary

            desk = self.app.desk
            result.on_review = desk.review_restored
            if getattr(desk, "library_server", None) is None:
                desk.library_server = DesktopLibrary()
            desk.library_server.open(result)
        except Exception as exc:
            self.status.set(str(exc))
            self.feedback.configure(foreground="#a23b31")
            for item in self.controls:
                item.state(["!disabled"])
            return
        _remember(folder=str(result.library.path), author=result.author, destination=str(result.destination))
        self.destroy()

    def destroy(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()
        # Do not let the next worker's cyclic garbage collection release Tk variables.
        self.controls.clear()
        self.primary = self.feedback = None
        if getattr(self.app, "library_dialog", None) is self:
            self.app.library_dialog = None
