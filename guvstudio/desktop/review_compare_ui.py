"""Desktop entry point for opening a saved comparison and recomputing independent variants."""

import json
import math
import re
import tkinter as tk
import webbrowser
from collections import Counter
from dataclasses import dataclass, fields
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guvstudio.core import models
from guvstudio.segmentation import boundary as boundaries
from guvstudio.segmentation import segment as segmentation_modes

PAGE = "参数与追踪复核.html"
PROFILE_LABELS = {
    "recommended": "推荐（按视野选择）",
    "legacy": "原有追踪",
    "adaptive": "自适应追踪",
    "conservative": "保守追踪",
}
SOURCE_MODES = ("本机保存的原图位置", "用主窗口已导入的数据", "逐项指定原图")
DETECTORS = {
    key: segmentation_modes.CANDIDATE_MODES[key]
    for key in ("auto_select", "multiscale", "hybrid", "edge_circle", "hough", "contour")
}
OUTLINES = {
    key: boundaries.STRATEGIES[key]
    for key in ("auto_select", "auto", "disk", "rim", "edge_circle", "best_circle")
}


def has_comparison(project):
    return (project / PAGE).is_file() and (project / "data" / "review_variants.js").is_file()


def comparison_project_id(project):
    manifest = project / "data" / "review_variants.js"
    if not manifest.is_file():
        return None
    with manifest.open(encoding="utf-8-sig") as stream:
        header = stream.read(2048).split('"fields"', 1)[0]
    match = re.search(r'"projectId"\s*:\s*("(?:\\.|[^"\\])*")', header)
    return json.loads(match.group(1)) if match else None


def load_selection_files(paths, existing, project_id=None, field_keys=()):
    result = dict(existing)
    active = project_id or next((s["projectId"] for s in result.values()), None)
    for path in paths:
        payload = json.loads(Path(path).read_text("utf-8-sig"))
        if (
            not isinstance(payload, dict)
            or type(payload.get("version")) is not int
            or payload["version"] != 1
        ):
            raise ValueError(f"{Path(path).name} 的方案格式或版本无法识别")
        pid = payload.get("projectId")
        if not isinstance(pid, str) or not pid.strip() or (active is not None and active != pid):
            raise ValueError("选择文件与已选项目或其他选择文件不属于同一项目")
        active = pid
        items = payload.get("selections") if payload.get("kind") == "guv-review-selections" else [payload]
        if not isinstance(items, list) or not items:
            raise ValueError("方案文件没有视野选择")
        for item in items:
            if (
                not isinstance(item, dict)
                or item.get("kind") != "guv-review-selection"
                or type(item.get("version")) is not int
                or item["version"] != 1
                or item.get("projectId") != pid
            ):
                raise ValueError("文件内的视野选择格式或项目编号不一致")
            key = item.get("fieldKey")
            if not isinstance(key, str) or not key or (field_keys and key not in field_keys):
                raise ValueError("选择文件内含有母项目中不存在的视野")
            if key in result and item != result[key]:
                raise ValueError(f"视野 {key} 有不同选择，请清空后只载入最终方案")
            result[key] = item
    return result


@dataclass
class Request:
    project: Path
    sources: list | None
    destination: Path
    custom: dict | None
    action: str = "full"
    selections: list | None = None
    default_fields: list | None = None


def project_folder(value):
    if not str(value).strip():
        raise ValueError("请先选择全场母项目")
    path = Path(str(value).strip().strip('"')).expanduser().resolve()
    if path.is_file():
        path = path.parent.parent if path.name == "study.js" and path.parent.name == "data" else path.parent
    if not (path / "data" / "study.js").is_file():
        raise ValueError("请选择包含 data/study.js 的全场结果目录")
    return path


def sequence_names(record):
    return [Path(name).name for name in record.get("files") or ()]


def bind_source(record, location, files=None):
    """Restore the saved channels, Z plane and calibration to the selected raw file(s)."""
    args = {f.name: record[f.name] for f in fields(models.Source) if f.name in record}
    location = Path(location).resolve()
    if not location.exists():
        raise ValueError("所选原图位置不存在")
    expected = sequence_names(record)
    if expected:
        candidates = (
            [Path(p).resolve() for p in files]
            if files is not None
            else [location / name for name in expected]
        )
        if not candidates or any(not p.is_file() for p in candidates):
            raise ValueError("此位置缺少母项目清单中的原始图片")
        names = [p.name.casefold() for p in candidates]
        keys = [n.casefold() for n in expected]
        if Counter(names) != Counter(keys):
            raise ValueError("所选图片的文件名或数量与原序列清单不符")
        if names != keys:
            if len(set(keys)) != len(keys):
                raise ValueError("序列中有重名文件，请按原始顺序重新选择")
            lookup = dict(zip(names, candidates))
            candidates = [lookup[k] for k in keys]
        args.update(path=str(candidates[0].parent), files=tuple(map(str, candidates)))
    else:
        if files or location.name.casefold() != Path(record["path"]).name.casefold():
            raise ValueError("原始文件或目录名称与母项目不符")
        args.update(path=str(location), files=None)
    return models.Source(**args)


def match_imported(records, sources):
    matched, used = [], set()
    for record in records:
        hits = []
        for i, source in enumerate(sources):
            if i in used:
                continue
            try:
                linked = bind_source(record, source.path, source.files)
            except (ValueError, OSError):
                continue
            hits.append((i, linked))
        if len(hits) != 1:
            raise ValueError(f"无法唯一匹配 {Path(record['path']).name}，可逐项指定原图")
        i, source = hits[0]
        used.add(i)
        matched.append(source)
    return matched


def ask_review(parent, project, sources, destination):
    dialog = ReviewDialog(parent, project, sources, destination)
    dialog.win.wait_window()
    return dialog.result


class ReviewDialog:
    def __init__(self, parent, project, sources, destination):
        self.win = tk.Toplevel(parent)
        self.win.title("复核 / 调参对比 · GUV Studio")
        self.win.transient(parent)
        self.win.protocol("WM_DELETE_WINDOW", self.win.destroy)
        w = min(820, self.win.winfo_screenwidth() - 48)
        h = min(580, self.win.winfo_screenheight() - 95)
        self.win.geometry(f"{w}x{h}")
        self.win.minsize(min(600, w), min(415, h))
        self.result = self.project = None
        self.records, self.manual, self.imported = [], {}, list(sources)
        self.selection_files = {}
        self.export_mode = tk.StringVar(self.win, "files")
        self.field_scope = tk.StringVar(self.win, "one")
        self.field_labels = {}
        self.project_var = tk.StringVar(self.win, str(project or ""))
        self.destination = tk.StringVar(self.win, str(destination or ""))
        self.source_mode = tk.StringVar(self.win, SOURCE_MODES[0])
        self.append = tk.BooleanVar(self.win, False)
        self.smart = tk.BooleanVar(self.win, False)
        self.previous_smart = False
        self.method_choices = {
            True: {
                "candidate_mode": DETECTORS["auto_select"],
                "segmentation_strategy": OUTLINES["auto_select"],
            }
        }
        self.sensitivity = tk.StringVar(self.win, "1.0")
        self.message = tk.StringVar(self.win)
        p = ttk.Frame(self.win, padding=12)
        p.pack(fill="both", expand=True)
        p.columnconfigure(1, weight=1)
        p.rowconfigure(2, weight=1)
        for row, (label, variable, action) in enumerate(
            (
                ("全场母项目", self.project_var, self.choose_project),
                ("新包保存位置", self.destination, self.choose_output),
            )
        ):
            ttk.Label(p, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=4)
            entry = ttk.Entry(p, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=4)
            if row == 0:
                self.project_entry = entry
                entry.bind("<FocusOut>", lambda _: self.load())
                entry.bind("<Return>", lambda _: self.load())
            ttk.Button(p, text="选择目录…", command=action).grid(row=row, column=2)
        book = ttk.Notebook(p)
        book.enable_traversal()
        book.grid(row=2, column=0, columnspan=3, sticky="nsew", pady=8)
        self.raw_tab = ttk.Frame(book, padding=9)
        settings = ttk.Frame(book, padding=9)
        formal = ttk.Frame(book, padding=9)
        book.add(self.raw_tab, text="母项目与原图")
        book.add(settings, text="自选检测与追踪参数")
        book.add(formal, text="确认并导出正式统计")
        raw = self.raw_tab
        raw.columnconfigure(0, weight=1)
        raw.rowconfigure(2, weight=1)
        modes = ttk.Frame(raw)
        modes.grid(row=0, column=0, columnspan=2, sticky="w")
        for mode in SOURCE_MODES:
            ttk.Radiobutton(
                modes, text=mode, variable=self.source_mode, value=mode, command=self.refresh
            ).pack(side="left", padx=(0, 8))
        ttk.Label(raw, text="重新计算会读取原始图像。已生成的对比包可以直接离线打开。").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(6, 5)
        )
        self.tree = ttk.Treeview(
            raw, columns=("data", "file"), show="headings", height=3, selectmode="browse"
        )
        for name, title, width in (("data", "母项目输入", 230), ("file", "原图来源", 360)):
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, minwidth=75)
        self.tree.grid(row=2, column=0, sticky="nsew")
        bar = ttk.Scrollbar(raw, orient="vertical", command=self.tree.yview)
        bar.grid(row=2, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        row = ttk.Frame(raw)
        row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(5, 0))
        ttk.Button(row, text="为选中项选文件…", command=lambda: self.pick(False)).pack(side="left")
        ttk.Button(row, text="为选中项选目录…", command=lambda: self.pick(True)).pack(side="left", padx=6)
        self.append_box = ttk.Checkbutton(
            settings, text="追加一套自选方案", variable=self.append, command=self.sync_settings
        )
        self.append_box.grid(row=0, column=0, columnspan=2, sticky="w")
        self.smart_box = ttk.Checkbutton(
            settings, text="从智能校准结果微调", variable=self.smart, command=self.sync_settings
        )
        self.smart_box.grid(row=1, column=0, columnspan=2, sticky="w", pady=3)
        self.controls = {}
        for n, (name, label, values, initial) in enumerate(
            (
                ("candidate_mode", "候选检测", DETECTORS, "multiscale"),
                ("segmentation_strategy", "定位轮廓", OUTLINES, "disk"),
                ("tracking_profile", "追踪方式", PROFILE_LABELS, "recommended"),
            ),
            start=2,
        ):
            ttk.Label(settings, text=label).grid(row=n, column=0, sticky="w", padx=(0, 12), pady=3)
            box = ttk.Combobox(settings, values=tuple(values.values()), state="readonly", width=28)
            box.set(values[initial])
            box.grid(row=n, column=1, sticky="ew", pady=3)
            self.controls[name] = box
        self.sensitivity_label = ttk.Label(settings)
        self.sensitivity_label.grid(row=5, column=0, sticky="w", pady=3)
        self.sensitivity_entry = ttk.Entry(settings, textvariable=self.sensitivity, width=10)
        self.sensitivity_entry.grid(row=5, column=1, sticky="w", pady=3)
        ttk.Label(settings, text="可填 0.65–1.50。智能微调中的 1.0 表示使用自动值。").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=4
        )
        self.sync_settings()
        formal.columnconfigure(0, weight=1)
        self.file_radio = ttk.Radiobutton(
            formal,
            text="使用对比页保存的方案 JSON（支持多视野合并文件）",
            value="files",
            variable=self.export_mode,
            command=self.sync_export,
        )
        self.file_radio.grid(row=0, column=0, sticky="w")
        files = ttk.Frame(formal)
        files.grid(row=1, column=0, sticky="ew", pady=(3, 8))
        self.add_json = ttk.Button(files, text="添加选择 JSON…", command=self.pick_json)
        self.add_json.pack(side="left")
        self.clear_json = ttk.Button(files, text="清空", command=self.clear_files)
        self.clear_json.pack(side="left", padx=5)
        self.json_count = tk.StringVar(self.win, "尚未选择文件")
        ttk.Label(files, textvariable=self.json_count).pack(side="left")
        ttk.Radiobutton(
            formal,
            text="使用母项目原方案、原大小范围与严格单球设置",
            value="baseline",
            variable=self.export_mode,
            command=self.sync_export,
        ).grid(row=2, column=0, sticky="w")
        scope = ttk.Frame(formal)
        scope.grid(row=3, column=0, sticky="ew", pady=4)
        self.one = ttk.Radiobutton(
            scope, text="单个视野", value="one", variable=self.field_scope, command=self.sync_export
        )
        self.one.pack(side="left")
        self.field_box = ttk.Combobox(scope, width=22, state="readonly")
        self.field_box.pack(side="left", padx=(2, 7))
        self.all_fields = ttk.Radiobutton(
            scope, text="全部视野", value="all", variable=self.field_scope, command=self.sync_export
        )
        self.all_fields.pack(side="left")
        ttk.Label(formal, text="正式统计将按确认的编号、大小和形态条件另存。").grid(
            row=4, column=0, sticky="w", pady=4
        )
        ttk.Button(
            formal, text="确认方案并导出正式统计", style="Primary.TButton", command=self.confirm_export
        ).grid(row=5, column=0, sticky="w", pady=4)
        self.sync_export()
        footer = ttk.Frame(p)
        footer.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.existing = ttk.Button(footer, text="即时筛选 / 已有对比", command=lambda: self.open_saved(True))
        self.existing.pack(side="left")
        self.original = ttk.Button(footer, text="原分析结果", command=lambda: self.open_saved(False))
        self.original.pack(side="left", padx=5)
        ttk.Button(footer, text="全帧重算对比包", style="Primary.TButton", command=self.start).pack(
            side="right"
        )
        ttk.Button(footer, text="先试前 3 帧", command=lambda: self.start("preview")).pack(
            side="right", padx=5
        )
        ttk.Button(footer, text="关闭", command=self.win.destroy).pack(side="right", padx=5)
        ttk.Label(p, textvariable=self.message, wraplength=650, foreground="#365d66").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(0, 6)
        )
        self.load()
        self.win.bind("<Escape>", lambda _: self.win.destroy())
        self.win.bind(
            "<Control-Return>",
            lambda _: self.confirm_export() if book.select() == str(formal) else self.start(),
        )
        for number, tab, first in (
            (1, self.raw_tab, self.tree),
            (2, settings, self.append_box),
            (3, formal, self.file_radio),
        ):
            self.win.bind(
                f"<Alt-Key-{number}>", lambda _, tab=tab, first=first: (book.select(tab), first.focus_set())
            )
        self.win.grab_set()
        self.project_entry.focus_set()

    def sync_export(self):
        files = self.export_mode.get() == "files"
        for btn in (self.add_json, self.clear_json):
            btn.configure(state="normal" if files else "disabled")
        for btn in (self.one, self.all_fields):
            btn.configure(state="disabled" if files else "normal")
        self.field_box.configure(
            state="readonly" if not files and self.field_scope.get() == "one" else "disabled"
        )

    def clear_files(self):
        self.selection_files = {}
        self.json_count.set("尚未选择文件")

    def pick_json(self):
        if not self.load():
            return
        paths = filedialog.askopenfilenames(
            parent=self.win, title="按视野添加选择 JSON", filetypes=[("选择方案", "*.json")]
        )
        if not paths:
            return
        try:
            self.selection_files = load_selection_files(
                paths, self.selection_files, comparison_project_id(self.project), self.field_labels
            )
            self.json_count.set(f"已载入 {len(self.selection_files)} 个视野的选择")
            self.message.set("")
        except (OSError, ValueError) as exc:
            self.message.set(str(exc))

    def confirm_export(self):
        if not self.load():
            return
        try:
            dest = self.output_path()
            chosen = None
            fields = None
            if self.export_mode.get() == "files":
                if not self.selection_files:
                    raise ValueError("请添加选择 JSON，或明确选用母项目原方案")
                chosen = list(self.selection_files.values())
                names = list(self.selection_files)
            else:
                if not self.field_labels:
                    raise ValueError("母项目缺少可确认的视野清单")
                if self.field_scope.get() == "one":
                    if self.field_box.get() not in self.field_labels:
                        raise ValueError("请选择要确认的视野")
                    fields = [self.field_labels[self.field_box.get()]]
                names = fields or list(self.field_labels.values())
            labels = "、".join(names[:5]) + (" 等" if len(names) > 5 else "")
            description = "所载入 JSON 中的选择" if chosen else "母项目原方案、原大小范围与严格单球设置"
            if not messagebox.askyesno(
                "确认正式统计",
                f"按{description}导出 {len(names)} 个视野（{labels}）？\n\n新结果将保存至\n{dest}",
                parent=self.win,
            ):
                return
            self.result = Request(self.project, None, dest, None, "finalize", chosen, fields)
            self.win.destroy()
        except (OSError, ValueError) as exc:
            self.message.set(str(exc))

    def choose_project(self):
        selected = filedialog.askdirectory(parent=self.win, title="选择已有全场母项目", mustexist=True)
        if selected:
            self.project_var.set(selected)
            self.load()

    def choose_output(self):
        selected = filedialog.askdirectory(parent=self.win, title="选择新对比包的保存位置")
        if selected:
            self.destination.set(selected)

    def load(self):
        old = self.project
        try:
            from guvstudio.records.submission import project_id

            project = project_folder(self.project_var.get())
            project_id(project)
            if old == project:
                return True
            self.project = project
            metadata = project / "分析参数.json"
            info = json.loads(metadata.read_text("utf-8-sig")) if metadata.is_file() else {}
            self.records = info.get("inputs", [])
            if not isinstance(self.records, list) or any(
                not isinstance(r, dict) or not r.get("path") for r in self.records
            ):
                raise ValueError("母项目的输入清单格式不完整")
            self.manual = {}
            self.clear_files()
            self.field_labels = {
                row["field"]: row["field"] for row in info.get("cohorts", []) if row.get("field")
            }
            self.field_box.configure(values=tuple(self.field_labels))
            self.field_box.set(next(iter(self.field_labels), ""))
            if not self.destination.get().strip() or (old and Path(self.destination.get()) == old.parent):
                self.destination.set(str(project.parent))
            self.message.set("")
        except (OSError, ValueError) as exc:
            self.project = None
            self.records = []
            self.manual = {}
            self.field_labels = {}
            self.field_box.set("")
            self.clear_files()
            self.message.set(str(exc))
        self.refresh()
        return self.project is not None

    def refresh(self):
        active = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        use_imported = self.source_mode.get() == SOURCE_MODES[1]
        found = []
        if use_imported and self.records:
            try:
                found = match_imported(self.records, self.imported)
                self.message.set("")
            except ValueError as exc:
                self.message.set(str(exc))
        for i, rec in enumerate(self.records):
            names = sequence_names(rec)
            label = f"{Path(rec['path']).name} · {len(names)} 张" if names else Path(rec["path"]).name
            if self.source_mode.get() == SOURCE_MODES[0]:
                value = "按本机登记查找"
            elif use_imported:
                value = found[i].path if found else "未唯一匹配"
            else:
                value = self.manual[i].path if i in self.manual else "待指定"
            self.tree.insert("", "end", iid=str(i), values=(label, value))
        if self.records:
            self.tree.selection_set(active[0] if active and self.tree.exists(active[0]) else "0")
        self.existing.configure(
            state="normal" if self.project and has_comparison(self.project) else "disabled"
        )
        self.original.configure(state="normal" if self.project else "disabled")

    def pick(self, folder):
        selected = self.tree.selection()
        if not selected:
            self.message.set("请先选择母项目和一个数据源")
            return
        i = int(selected[0])
        rec = self.records[i]
        names = sequence_names(rec)
        try:
            if folder:
                location = filedialog.askdirectory(
                    parent=self.win, title="选择原始数据或序列所在目录", mustexist=True
                )
                if not location:
                    return
                linked = bind_source(rec, location)
            elif names:
                paths = filedialog.askopenfilenames(
                    parent=self.win, title=f"选择这条序列的 {len(names)} 张原图"
                )
                if not paths:
                    return
                linked = bind_source(rec, Path(paths[0]).parent, paths)
            else:
                location = filedialog.askopenfilename(parent=self.win, title="选择对应的原始文件")
                if not location:
                    return
                linked = bind_source(rec, location)
            self.manual[i] = linked
            self.source_mode.set(SOURCE_MODES[2])
            self.message.set("")
            self.refresh()
        except (ValueError, OSError) as exc:
            self.message.set(str(exc))

    def sync_settings(self):
        active = self.append.get()
        smart = self.smart.get()
        if smart != self.previous_smart:
            self.method_choices[self.previous_smart] = {
                name: self.controls[name].get() for name in ("candidate_mode", "segmentation_strategy")
            }
            for name, label in self.method_choices[smart].items():
                self.controls[name].set(label)
            self.previous_smart = smart
        self.smart_box.configure(state="normal" if active else "disabled")
        for name, choices in (
            ("candidate_mode", DETECTORS),
            ("segmentation_strategy", OUTLINES),
            ("tracking_profile", PROFILE_LABELS),
        ):
            box = self.controls[name]
            values = [label for key, label in choices.items() if key != "auto_select" or smart]
            box.configure(values=values, state="readonly" if active else "disabled")
            if box.get() not in values:
                box.set(
                    choices[
                        {
                            "candidate_mode": "multiscale",
                            "segmentation_strategy": "disk",
                            "tracking_profile": "recommended",
                        }[name]
                    ]
                )
        self.sensitivity_entry.configure(state="normal" if active else "disabled")
        self.sensitivity_label.configure(text="推荐灵敏度倍数" if self.smart.get() else "灵敏度绝对值")

    def open_saved(self, comparison):
        if not self.load():
            return
        names = (PAGE,) if comparison else ("智能分析结果.html", "index.html")
        target = next((self.project / name for name in names if (self.project / name).is_file()), None)
        if target:
            webbrowser.open(target.as_uri())

    def output_path(self):
        if not self.destination.get().strip():
            raise ValueError("请选择新结果保存位置")
        dest = Path(self.destination.get()).expanduser().resolve()
        if dest.is_relative_to(self.project):
            raise ValueError("请选择母项目以外的保存位置")
        return dest

    def start(self, action="full"):
        if not self.load():
            return
        try:
            if not self.records:
                raise ValueError("母项目缺少用于重新计算的输入清单")
            dest = self.output_path()
            if self.source_mode.get() == SOURCE_MODES[0]:
                sources = None
            elif self.source_mode.get() == SOURCE_MODES[1]:
                sources = match_imported(self.records, self.imported)
            else:
                if len(self.manual) != len(self.records):
                    raise ValueError("请为清单中的每一项指定对应的原始数据")
                sources = [self.manual[i] for i in range(len(self.records))]
            custom = None
            if self.append.get():
                try:
                    sensitivity = float(self.sensitivity.get())
                except ValueError:
                    raise ValueError("灵敏度请输入数值") from None
                if not math.isfinite(sensitivity) or not 0.65 <= sensitivity <= 1.5:
                    raise ValueError("灵敏度须在 0.65–1.50 之间")
                custom = {
                    name: next(key for key, label in choices.items() if label == self.controls[name].get())
                    for name, choices in (
                        ("candidate_mode", DETECTORS),
                        ("segmentation_strategy", OUTLINES),
                        ("tracking_profile", PROFILE_LABELS),
                    )
                }
                custom.update(smart=self.smart.get(), sensitivity=sensitivity)
        except (OSError, ValueError) as exc:
            self.message.set(str(exc))
            return
        self.result = Request(self.project, sources, dest, custom, action)
        self.win.destroy()
