"""Protocol intake, local draft editing and explicit human submission."""
import copy
import json
import tkinter as tk
from importlib.util import find_spec
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from urllib.parse import urlsplit

from guvstudio.desktop.layout import ScrollCard
from guvstudio.project.registry import local_folder
from guvstudio.records import client, convert, pdf, schema, submission
from guvstudio.records.tables import reconcile


def display(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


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
        self.only_required = tk.BooleanVar(self, True)
        self.title_var = tk.StringVar(self, "选择 Benchling 或其他实验记录 PDF")
        self.note = tk.StringVar(self, "PDF 在本机读取。可离线填写，自动提取会发送文档文字。")
        top = ttk.Frame(self, padding=12)
        top.pack(fill="x")
        self.buttons = []
        actions = [("选择 PDF", self.choose)]
        if find_spec("claude_agent_sdk") and find_spec("pdfplumber"):
            actions.append(("自主提取", lambda: self.extract(sdk=True)))
        actions.extend([("分节提取", self.extract), ("导入 JSON", self.import_json), ("导出草稿", self.export)])
        actions.append(("导出 Protocol", self.export_protocol))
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
        self.filter_button = ttk.Checkbutton(self.form, text="只看必填条件", variable=self.only_required,
                        command=lambda: self.attempt(self.refresh))
        self.filter_button.pack(anchor="w", pady=6)
        self.card = ScrollCard(self.form)
        self.card.pack(fill="both", expand=True)
        self.review = ScrolledText(self.tabs, wrap="word", padx=14, pady=10, width=65)
        self.tabs.add(self.review, text="  2   原文与待核对项  ")
        self.mapping = ScrollCard(self.tabs)
        self.tabs.add(self.mapping, text="  3   图像与分组  ")
        self.tabs.bind("<<NotebookTabChanged>>", self.change_tab)
        self.enable()
        if original:
            self.attempt(lambda: self.load(Path(original)))

    def enable(self):
        for i, button in enumerate(self.buttons):
            ready = not self.running and (i == 0 or self.doc is not None)
            button.configure(state="normal" if ready else "disabled")

    def attempt(self, action):
        try:
            action()
        except (ValueError, TypeError, KeyError, AttributeError, OSError, client.ApiError, ImportError) as exc:
            messagebox.showwarning("实验记录", str(exc), parent=self)

    def choose(self):
        file = filedialog.askopenfilename(parent=self, filetypes=[("实验记录 PDF", "*.pdf")])
        if file:
            if self.doc:
                self.save()
            self.load(Path(file))

    def load(self, path):
        doc = submission.draft(path)
        cache = local_folder("实验记录草稿") / (doc["origin"]["sha256"] + ".json")
        if cache.is_file():
            saved = json.loads(cache.read_bytes())
            submission.check_shape(saved)
            if saved["origin"].get("sha256") == doc["origin"]["sha256"]:
                doc = saved
        self.file, self.doc, self.cache = path, doc, cache
        self.text = pdf.page_markers(pdf.extract_text(path)[0] or "")
        reconcile(self.doc, self.text)
        self.title_var.set(path.name)
        for var in self.assignments:
            var.set("")
        self.enable()
        self.render()
        self.tabs.select(0)
        if not self.text:
            self.note.set("未提取到文字，可对照 PDF 手填，或导入已有 JSON。")

    def import_json(self):
        file = filedialog.askopenfilename(parent=self, filetypes=[("实验记录 JSON", "*.json")])
        if not file:
            return
        doc = json.loads(Path(file).read_text("utf-8-sig"))
        submission.check_shape(doc)
        origin = doc.get("origin", {})
        if origin.get("sha256"):
            if origin["sha256"] != self.doc["origin"]["sha256"]:
                raise ValueError("来源 PDF 与记录不一致。")
        elif origin.get("file") != self.file.name or not messagebox.askyesno(
            "历史记录", "旧文件仅能核对文件名。已核实来自当前 PDF，并用它替换当前草稿？", parent=self
        ):
            return
        for key in ("bindings", "status", "confirmed_at"):
            doc.pop(key, None)
        doc["origin"] = {**origin, **submission.source_pdf(self.file), "mode": "import"}
        self.doc = doc
        reconcile(self.doc, self.text)
        self.render()
        self.tabs.select(0)

    def collect(self):
        doc = copy.deepcopy(self.doc)
        updates = {p: var.get().strip() for p, (var, old) in self.fields.items() if var.get() != old}
        errors = convert.apply_manual(doc, updates)
        if errors:
            raise ValueError("\n".join(errors[:6]))
        doc["not_applicable"] = {p: v.get().strip() for p, v in self.exemptions.items() if v.get().strip()}
        doc["gaps"] = schema.list_gaps(doc)
        self.doc = doc

    def save(self):
        self.collect()
        convert.save(self.doc, self.cache)
        self.note.set(f"已保存本地草稿，再次选择同一 PDF 可继续。待补 {len(self.doc['gaps'])} 项。")

    def export(self):
        self.collect()
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                                             initialfile=self.file.stem + ".实验记录.json")
        if path:
            convert.save(self.doc, path)

    def export_protocol(self):
        from guvstudio.records import narrative

        self.collect()
        name = filedialog.asksaveasfilename(parent=self, defaultextension=".md",
                                            initialfile=self.file.stem + ".protocol.md", confirmoverwrite=False)
        if not name:
            return
        path = Path(name)
        if path.exists():
            raise ValueError("已存在同名文件，请选择新文件名。")
        doc = copy.deepcopy(self.doc)
        sdk = False
        if find_spec("claude_agent_sdk"):
            endpoint = next((c for c in client.endpoints() if c["dialect"] == "anthropic"), None)
            if endpoint and endpoint["api_key"]:
                host = urlsplit(endpoint["base_url"]).hostname
                sdk = messagebox.askyesnocancel("生成完整 Protocol",
                    f"让 Agent 撰写整篇 Protocol？将结构化记录、缺项、疑点及本地脂质补充发往 {host}。保存 Markdown 和逆向 JSON。选择「否」可离线排版。",
                    parent=self)
                if sdk is None:
                    return
        if not sdk:
            narrative.write(doc, path)
            self.note.set(f"已导出 {path.name}")
            return
        queue = Queue()
        self.running = True
        self.enable()
        self.note.set("Agent 正在生成完整 Protocol…")

        def worker():
            try:
                checks = narrative.write(doc, path, sdk=True)
                queue.put((None, checks))
            except Exception as exc:
                queue.put((str(exc), []))

        def poll():
            try:
                error, checks = queue.get_nowait()
            except Empty:
                self.after(120, poll)
                return
            self.running = False
            self.enable()
            self.note.set("导出未完成，草稿已保留。" if error else f"已导出 {path.name}")
            if error or checks:
                messagebox.showwarning("导出 Protocol", error or "已保存原始草稿，以下项目待核对：\n" + "\n".join(checks), parent=self)

        Thread(target=worker, daemon=True).start()
        self.after(120, poll)

    def refresh(self):
        self.collect()
        self.render()

    def modify(self, path, rows, index=None):
        self.collect()
        rows = convert._dig(self.doc["record"], path)
        if index is None:
            rows.append({})
        else:
            rows.pop(index)
            # A row deletion changes all following indices. Keep provenance aligned.
            sources = {}
            for key, value in self.doc.get("sources", {}).items():
                if key.startswith(path + "["):
                    before, _, suffix = key.partition("]")
                    n = before.split("[")[-1]
                    if n.isdigit():
                        if int(n) == index:
                            continue
                        if int(n) > index:
                            key = f"{path}[{int(n)-1}]{suffix}"
                sources[key] = value
            self.doc["sources"] = sources
        self.doc.setdefault("sources", {})[path] = {"from": "manual", "quote": ""}
        self.render(reset=False)

    def render(self, reset=True):
        body = self.card.body
        for child in body.winfo_children():
            child.destroy()
        self.fields, self.exemptions = {}, {}
        self.doc["record"].setdefault("steps", [])
        self.doc["gaps"] = schema.list_gaps(self.doc)
        self.note.set(f"待补 {len(self.doc['gaps'])} 项  ·  标 * 为必填。未使用的条件请在右侧写明原因。")
        body.columnconfigure(1, weight=1)
        number = 0

        def row(label, node=None, path=None, value=None, action=None):
            nonlocal number
            ttk.Label(body, text=label, style="Card.TLabel" if node else "Caption.TLabel").grid(
                row=number, column=0, sticky="w", padx=4, pady=4 if node else 9)
            if action:
                ttk.Button(body, text=action[0], command=lambda: self.attempt(action[1])).grid(
                    row=number, column=1, sticky="w")
            if node:
                initial = display(value)
                var = tk.StringVar(self, initial)
                self.fields[path] = (var, initial)
                choices = ("px", "µm") if path == "imaging.size_unit" else ("", "是", "否") if node["type"] == "bool" else ()
                field = (ttk.Combobox(body, textvariable=var, values=choices, state="readonly") if choices
                         else ttk.Entry(body, textvariable=var))
                field.grid(row=number, column=1, sticky="ew", padx=6)
            if path in submission.OPTIONAL:
                reason = tk.StringVar(self, self.doc.get("not_applicable", {}).get(path, ""))
                self.exemptions[path] = reason
                ttk.Label(body, text="不适用原因", style="Hint.TLabel").grid(row=number, column=2)
                ttk.Entry(body, textvariable=reason, width=17).grid(row=number, column=3, padx=5)
            number += 1

        def visit(fields, record, prefix="", label=""):
            for key, node in fields.items():
                path = prefix + key
                value = record.get(key)
                title = node["label"]
                if "fields" in node:
                    visit(node["fields"], value, path + ".", title)
                elif self.only_required.get() and not node.get("required"):
                    continue
                elif node["type"] == "list":
                    rows = record.setdefault(key, [])
                    row(title + (" *" if node.get("required") else ""), path=path,
                        action=("＋ 添加一行", lambda p=path, r=rows: self.modify(p, r)))
                    for i, item in enumerate(rows):
                        row(f"{title}  {i+1}", action=("删除此行", lambda p=path, r=rows, j=i: self.modify(p, r, j)))
                        visit(node["item"]["fields"], item, f"{path}[{i}].")
                else:
                    name = (label + " · " if label else "") + title
                    if node.get("unit"):
                        name += " (" + node["unit"] + ")"
                    row(name + (" *" if node.get("required") else ""), node, path, value)

        visit(schema.SPEC, self.doc["record"])
        del visit  # Release recursive closure and Tk variables on this thread.
        self.card.protect_values()
        if reset:
            self.card.view.yview_moveto(0)
        self.change_tab()

    def change_tab(self, *_):
        if not self.doc:
            return
        index = self.tabs.index("current")
        if index == 1:
            notes = list(map(str, self.doc.get("warnings", [])))
            notes += [f"{i.get('path')}   {i.get('reason')}" for i in self.doc.get("ambiguities", [])]
            notes += ["缺少引用   " + p for p in convert.unproven(self.doc)]
            notes += ["\n字段出处"] + [f"{k}   {v.get('quote') or v.get('from')}" for k,v in self.doc.get("sources", {}).items()]
            self.review.configure(state="normal")
            self.review.delete("1.0", "end")
            self.review.insert("1.0", "\n".join(["待核对项", *notes, "\nPDF 文本", self.text]))
            self.review.configure(state="disabled")
        elif index == 2:
            body = self.mapping.body
            for child in body.winfo_children():
                child.destroy()
            names = [self.fields[f"groups[{i}].name"][0].get().strip() for i in range(len(self.doc["record"]["groups"]))]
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

    def extract(self, sdk=False):
        if not self.file or (not self.text and not sdk):
            raise ValueError("未读到文字，请对照原件手填。")
        configs = list(client.endpoints())
        if sdk:
            configs = [c for c in configs if c["dialect"] == "anthropic"][:1]
            if not configs:
                raise ValueError("自主提取需要 Anthropic 兼容接口，可改用分节提取。")
        hosts = list(dict.fromkeys(urlsplit(c["base_url"]).hostname for c in configs))
        method = "Claude Agent SDK 将按需读取当前文档的表格。" if sdk else "将分节发送全文。"
        if not messagebox.askyesno("发送文档文字", method + "接收服务 " + " → ".join(hosts)
                                    + "。发送文件名、正文和表格，保留手工值。继续？", parent=self):
            return
        self.save()
        target, path, text = copy.deepcopy(self.doc), self.file, self.text
        queue = Queue()
        self.running = True
        self.enable()
        self.card.pack_forget()
        self.filter_button.configure(state="disabled")
        self.note.set("正在连接模型服务…")

        def worker():
            try:
                def progress(title):
                    queue.put(("progress", title))

                if sdk:
                    from guvstudio.records.autonomous import extract
                    result = extract(path, into=target, on_chunk=progress)
                else:
                    result = convert.convert_pdf(path, text=text, into=target, on_chunk=progress)
                queue.put(("ok", result))
            except Exception as exc:
                queue.put(("error", str(exc)))

        def poll():
            try:
                kind, value = queue.get_nowait()
            except Empty:
                self.after(120, poll)
                return
            if kind == "progress":
                self.note.set("正在提取 · " + value)
                self.after(120, poll)
                return
            self.running = False
            self.filter_button.configure(state="normal")
            self.enable()
            self.card.pack(fill="both", expand=True)
            if kind == "error":
                self.note.set("自动提取未完成，已保留草稿。可继续手填。")
                messagebox.showwarning("可离线填写", value, parent=self)
                return
            if not sdk:
                value["origin"]["pages"] = target["origin"]["pages"]
            self.doc = value
            self.render()
            self.attempt(self.save)

        Thread(target=worker, daemon=True).start()
        self.after(120, poll)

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
        self.fields.clear()
        self.exemptions.clear()
        self.assignments.clear()
        self.title_var = self.note = self.only_required = None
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
