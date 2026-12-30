"""Protocol intake, local draft editing and explicit human submission."""
from uuid import uuid4
import json
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk

from guvstudio.desktop.layout import ScrollCard
from guvstudio.desktop.protocol_form import RecordForm
from guvstudio.project.registry import local_folder
from guvstudio.records import client, intake, native, submission


class ProtocolDialog(tk.Toplevel):
    def __init__(self, app, original=None, project=None):
        super().__init__(app.root)
        self.app = app
        self.project = project
        self.sources = list(app.sources.values())
        self.title("实验记录  ·  GUV Studio")
        self.geometry(f"{min(1020, self.winfo_screenwidth()-50)}x{min(760, self.winfo_screenheight()-100)}")
        self.minsize(680, 440)
        self.transient(app.root)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.file = self.doc = None
        self.running = False
        self.text = ""
        self.fields = {}
        self.exemptions = {}
        self.assignments = [tk.StringVar(self) for _ in self.sources]
        self.title_var = tk.StringVar(self, "选择 Benchling 或其他实验记录 PDF")
        self.note = tk.StringVar(self, "PDF 在本机读取。可离线填写，自动提取会发送文档文字。")
        top = ttk.Frame(self, padding=12)
        top.pack(fill="x")
        self.buttons = []
        self.top = top
        actions = [("重新上传", self.choose), ("恢复草稿", self.restore), ("导入 JSON", self.import_json),
                   ("导出草稿", self.export), ("导出 Protocol", self.export_protocol)]
        for label, command in actions:
            button = ttk.Button(top, text=label, command=lambda c=command: self.attempt(c))
            button.pack(side="left", padx=(0, 6))
            self.buttons.append(button)
        ttk.Label(top, textvariable=self.title_var).pack(side="left", padx=6)
        footer = ttk.Frame(self, padding=12)
        footer.pack(side="bottom", fill="x")
        self.save_btn = ttk.Button(footer, text="保存草稿", command=lambda: self.attempt(self.save))
        self.save_btn.pack(side="left")
        self.submit_btn = ttk.Button(footer, text="核对并提交", style="Primary.TButton",
                                     command=lambda: self.attempt(self.submit))
        self.submit_btn.pack(side="right")
        self.buttons.extend([self.save_btn, self.submit_btn])
        ttk.Label(footer, textvariable=self.note, wraplength=430).pack(side="left", padx=14)
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=12)
        self.form = ttk.Frame(self.tabs)
        self.tabs.add(self.form, text="  1   实验条件  ")
        self.editor = None
        toolbar = ttk.Frame(self.form)
        toolbar.pack(fill="x")
        self.gap_button = ttk.Button(toolbar, text="下一处待处理", state="disabled",
                                     command=lambda: self.editor.jump() if self.editor and not self.running else None)
        self.gap_button.pack(side="right", padx=6)
        ttk.Label(toolbar, text="确认原料与各组用量，橙色提示为待核对项").pack(side="left", pady=6)
        self.card = ScrollCard(self.form, hide_scrollbar=True)
        self.card.pack(fill="both", expand=True)
        self.review = tk.Text(self.tabs, wrap="word", padx=14, pady=10, width=65)
        self.tabs.add(self.review, text="  2   原文与待核对项  ")
        self.mapping = ScrollCard(self.tabs, hide_scrollbar=True)
        self.tabs.add(self.mapping, text="  3   图像与分组  ")
        self.tabs.bind("<<NotebookTabChanged>>", self.change_tab)
        self.footer = footer
        self.upload = ttk.Frame(self, padding=40)
        self.show_upload()
        ttk.Label(self.upload, text="上传实验记录", style="Title.TLabel").pack(pady=(70, 18))
        ttk.Label(self.upload, text="每次选择 PDF 都会重新识别。文档文字与表格将发送到配置的 API。").pack()
        self.pick = ttk.Button(self.upload, text="选择 PDF 并自动识别", style="Primary.TButton",
                               command=lambda: self.attempt(self.choose))
        self.pick.pack(pady=18)
        self.offline = ttk.Button(self.upload, text="离线填写或恢复草稿",
                                  command=lambda: self.attempt(lambda: self.choose(False)))
        self.offline.pack(pady=8)
        ttk.Label(self.upload, textvariable=self.note, wraplength=580).pack(pady=10)
        self.note.set("支持 Benchling 或其他带有文字层的 PDF")
        if original:
            self.attempt(lambda: self.load(Path(original)))

    def show_upload(self):
        for widget in (self.top, self.footer, self.tabs):
            widget.pack_forget()
        self.upload.pack(fill="both", expand=True)

    def show_result(self):
        self.upload.pack_forget()
        self.top.pack(fill="x")
        self.footer.pack(side="bottom", fill="x")
        self.tabs.pack(fill="both", expand=True, padx=12)
        self.tabs.select(0)
        self.enable()
        self.render()

    def enable(self):
        for i, button in enumerate(self.buttons):
            ready = not self.running and (i == 0 or self.doc is not None)
            button.configure(state="normal" if ready else "disabled")

    def attempt(self, action):
        try:
            action()
        except (ValueError, TypeError, KeyError, AttributeError, OSError, client.ApiError, ImportError) as exc:
            messagebox.showwarning("实验记录", str(exc), parent=self)

    def choose(self, auto=True):
        file = filedialog.askopenfilename(parent=self, filetypes=[("实验记录 PDF", "*.pdf")])
        if file:
            if self.doc:
                self.save()
            self.load(Path(file), auto)

    def load(self, path, auto=False):
        origin = submission.source_pdf(path)
        self.cache = local_folder("实验记录草稿") / (origin["sha256"] + "-" + uuid4().hex + ".json")
        self.doc = native.blank(origin)
        self.file = path
        try:
            self.text = intake.read_pdf(path)
        except ImportError:
            from guvstudio.records import pdf
            self.text = pdf.extract_text(path)[0] or ""
        self.title_var.set(path.name)
        for var in self.assignments:
            var.set("")
        if not auto:
            self.show_result()
            self.note.set("离线模式。可手工填写、导入 JSON 或恢复草稿。")
            return
        if not self.text:
            self.show_result()
            self.note.set("没有可读文字，请使用 OCR 后的文件，或导入 JSON、手动填写。")
            return
        self.show_upload()
        self.offline.configure(state="disabled")
        self.pick.configure(state="disabled")
        text = self.text
        self.run_job(lambda: intake.extract(path, text), "正在读取并复核实验记录…", self.recognized)

    def recognized(self, doc):
        native.check(doc)
        self.doc = doc
        self.show_result()

    def run_job(self, fn, message, done):
        queue = Queue()
        self.running = True
        self.enable()
        self.note.set(message)
        def worker():
            try:
                queue.put((fn(), None))
            except Exception as exc:
                queue.put((None, str(exc)))
        def poll():
            try:
                result, error = queue.get_nowait()
            except Empty:
                self.after(120, poll)
                return
            self.running = False
            self.offline.configure(state="normal")
            self.pick.configure(state="normal")
            self.enable()
            if error is not None:
                if self.upload.winfo_manager():
                    self.show_result()
                self.note.set("自动处理失败，可重试或手填。" + error[:130])
            else:
                self.attempt(lambda: done(result))
        Thread(target=worker, daemon=True).start()
        self.after(120, poll)

    def restore(self):
        digest = self.doc["origin"]["sha256"]
        files = sorted((f for f in self.cache.parent.glob(digest+"*.json") if f != self.cache),
                       key=lambda f: f.stat().st_mtime, reverse=True)
        if not files:
            raise ValueError("没有其他草稿")
        if messagebox.askyesno("恢复草稿", "用上一份本地草稿替换当前显示内容？", parent=self):
            self.import_json(files[0])

    def import_json(self, file=None):
        file = file or filedialog.askopenfilename(parent=self, filetypes=[("实验记录 JSON", "*.json")])
        if not file:
            return
        doc = native.migrate(json.loads(Path(file).read_text("utf-8-sig")))
        native.check(doc)
        origin = doc.get("origin", {})
        if origin.get("sha256") != self.doc["origin"]["sha256"]:
            raise ValueError("来源 PDF 与当前文件不一致。")
        for key in ("bindings", "status", "confirmed_at"):
            doc.pop(key, None)
        self.recognized(doc)

    def collect(self):
        self.editor.collect()
        reasons = self.doc.get("not_applicable", {})
        for k in list(reasons):
            if not reasons[k]:
                del reasons[k]

    def save(self):
        self.collect()
        submission.atomic(self.cache, submission.encode(self.doc))
        self.note.set("草稿已保存。再次上传会重新识别，可用恢复草稿找回。")

    def export(self):
        self.collect()
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                                             initialfile=self.file.stem + ".实验记录.json")
        if path:
            submission.atomic(Path(path), submission.encode(self.doc))

    def export_protocol(self):
        self.collect()
        name = filedialog.asksaveasfilename(parent=self, defaultextension=".md",
                                            initialfile=self.file.stem+".protocol.md")
        if not name:
            return
        text = submission.encode(self.doc).decode()
        def write():
            from guvstudio.records.reverse import generate
            import asyncio
            cfg = next(c for c in client.endpoints() if c["dialect"] == "anthropic")
            md, _ = asyncio.run(generate(json.loads(text), cfg))
            Path(name).write_text(md, encoding="utf-8")
        if messagebox.askyesno("导出 Protocol", "将当前 JSON 发送至配置的 API 生成核对稿？", parent=self):
            self.run_job(write, "正在生成核对稿…", lambda _: self.note.set("已导出 Protocol"))

    def render(self, reset=True):
        if self.editor:
            self.editor.close()
        for child in self.card.body.winfo_children():
            child.destroy()
        self.fields, self.exemptions = {}, {}
        if self.doc.get("schema_version") == 1:
            self.doc = native.migrate(self.doc)
        count = len(native.review_notes(self.doc))
        self.note.set(f"原料引用提示 {count} 项。请到第 2 页核对原文与复核结果。")
        self.editor = RecordForm(self)
        self.editor.build()
        self.card.protect_values()
        if reset:
            self.card.view.yview_moveto(0)
        self.change_tab()

    def change_tab(self, *_):
        if not self.doc:
            return
        index = self.tabs.index("current")
        if index == 1:
            notes = native.review_notes(self.doc) + list(map(str, self.doc.get("warnings") or []))
            for key in ("coverage", "ambiguities", "sources"):
                notes.append(json.dumps(self.doc.get(key, []), ensure_ascii=False, indent=2))
            self.review.configure(state="normal")
            self.review.delete("1.0", "end")
            self.review.insert("1.0", "\n".join(["待核对项", *notes, "\nPDF 文本", self.text]))
            self.review.configure(state="disabled")
        elif index == 2:
            body = self.mapping.body
            for child in body.winfo_children():
                child.destroy()
            names = [self.fields[f"groups[{i}].name"][0].get().strip() for i in range(len(self.doc["work_process"]["dispensing"]["tubes"]))]
            names = [n for n in names if n]
            ttk.Label(body, text="为每份输入指定实验分组" if self.sources else "请先保存草稿，返回主界面添加图像。",
                      style="Title.TLabel").pack(anchor="w")
            for src, var in zip(self.sources, self.assignments):
                if var.get() not in names:
                    var.set(names[0] if len(names) == 1 else "")
                frame = ttk.Frame(body)
                frame.pack(fill="x", pady=6)
                ttk.Combobox(frame, values=names, textvariable=var, state="readonly").pack(side="right")
                ttk.Label(frame, text=f"{Path(src.path).name}   ·   {src.pixel_um or '未标定'}"
                          + (" µm/px" if src.pixel_um else " px")).pack(side="left")

            self.mapping.protect_values()

    def submit(self):
        self.collect()
        submission.validate(self.doc)
        self.tabs.select(2)
        self.change_tab()
        groups = [var.get() for var in self.assignments]
        if not groups or not all(groups):
            raise ValueError("请先添加图像并选择对应的分组。")
        summary = "\n".join(f"{Path(src.path).name}  →  {g}" for src, g in zip(self.sources[:5], groups))
        if not messagebox.askyesno("提交实验记录", f"{summary}\n已核对原文、存疑项和 {len(groups)} 份输入的分组？"
                                   "\n提交后将保存独立版本，并允许分析。", parent=self):
            return
        self.save()
        rid = submission.submit(self.doc, self.file, self.sources, groups, confirmed=True)
        if self.project:
            submission.attach(self.project, rid)
        self.app.sources.update({k: replace(v, record_id=rid) for k, v in self.app.sources.items()})
        self.app.simple.sync_sources()
        self.app.simple.sync_controls()
        self.app.status.set(f"实验记录已提交 · {rid[:12]} · 可以开始分析")
        if messagebox.askyesno("记录已提交", f"版本 {rid[:12]} 已保存。复制完整版本号用于 MCP 或脚本？", parent=self):
            self.clipboard_clear()
            self.clipboard_append(rid)
        self.destroy()

    def destroy(self):
        # Release Tk-owned variables here, never in a worker's cyclic garbage collection.
        if self.editor:
            self.editor.close()
        self.fields.clear()
        self.exemptions.clear()
        self.assignments.clear()
        self.title_var = self.note = None
        super().destroy()

    def close(self):
        if self.running and not messagebox.askyesno("关闭", "提取尚未完成，关闭将忽略本次结果。继续？", parent=self):
            return
        if self.doc and not self.running:
            try:
                self.save()
            except (ValueError, OSError) as exc:
                if not messagebox.askyesno("草稿未保存", f"{exc}\n放弃未保存的修改？", parent=self):
                    return
        self.destroy()
