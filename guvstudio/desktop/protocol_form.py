"""Edit canonical v2 objects in place. Unedited properties stay intact."""
import json
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from guvstudio.records import native, schema, submission

LABELS = {path.split(".")[-1]: node for path, node in schema.field_index().items()}
TITLES = dict(name="名称", kind="类别", note="备注", layer="层别", inputs="加入原料",
              tubes="批次管数", source="配方原文", mode="层别模式", source_steps="操作原文",
              channels="通道", timepoints="时间点", raw_notes="其他记录", no_enzyme="无酶对照")
KINDS = dict(lipid="脂质", dna="DNA 支架", protein="纯蛋白", component="其他原料",
             buffer="缓冲液", water="水", bsa="BSA", atp="ATP", crowder="拥挤剂")


class RecordForm:
    def __init__(self, dialog):
        self.dialog = dialog
        self.body = dialog.card.body
        self.doc = dialog.doc
        self.template = native.blank()
        self.edits = []
        self.targets = []
        self.traces = []
        self.last = None

    def close(self):
        for var, token in self.traces:
            var.trace_remove("write", token)
        self.traces.clear()
        self.edits.clear()
        self.targets.clear()
        self.body = self.dialog = self.last = None

    def section(self, title, add=None):
        bar = tk.Frame(self.body, bg="#153F46", padx=10, pady=6)
        bar.pack(fill="x", pady=(8, 5))
        tk.Label(bar, text=title, font="TkHeadingFont", bg="#153F46", fg="white").pack(side="left")
        if add:
            self.button(bar, "＋ 添加", add)

    def button(self, parent, title, action):
        def apply():
            self.dialog.collect()
            action()
            self.dialog.render(reset=False)
        ttk.Button(parent, text=title, command=lambda: self.dialog.attempt(apply)).pack(side="right")

    def panel(self, title, delete=None, add=None):
        box = tk.Frame(self.body, bg="white", highlightthickness=1, highlightbackground="#89B3B4")
        box.pack(fill="x", pady=4)
        header = tk.Frame(box, bg="#E6F4F3", padx=9, pady=4)
        header.pack(fill="x")
        tk.Label(header, text=title, bg="#E6F4F3", fg="#153F46", font="TkHeadingFont").pack(side="left")
        if delete:
            self.button(header, "删除", delete)
        if add:
            self.button(header, "＋ 加入原料", add)
        return box

    def entry(self, parent, row, key, path, *, choices=None, numeric=False, required=False):
        old = row.get(key)
        structured = isinstance(old, (dict, list, bool))
        value = json.dumps(old, ensure_ascii=False) if structured else "" if old is None else str(old)
        if choices:
            value = choices.get(old, value)
        var = tk.StringVar(self.dialog, value)
        self.dialog.fields[path] = (var, value)
        if choices:
            widget = ttk.Combobox(parent, values=list(choices.values()), textvariable=var,
                                  state="readonly", width=14)
        else:
            widget = ttk.Entry(parent, textvariable=var, width=10)
        widget.pack(side="left", expand=True, fill="x", padx=4, pady=3)
        hint = tk.Label(parent, text="", fg="#984409", bg="white")
        hint.pack(side="left")
        def parse():
            text = var.get().strip()
            if not text:
                return None
            if choices:
                return next(k for k, v in choices.items() if v == text)
            if numeric:
                return float(text)
            if structured:
                return json.loads(text)
            return text
        self.edits.append((row, key, var, value, parse, required, widget, hint))
        self.traces.append((var, var.trace_add("write", self.update)))

    def update(self, *_):
        self.targets.clear()
        for _, _, var, _, parse, required, widget, hint in self.edits:
            try:
                msg = "待补" if required and not var.get().strip() else ""
                parse()
            except (ValueError, StopIteration):
                msg = "格式错误"
            if msg:
                self.targets.append(widget)
            hint.configure(text=msg)
        self.dialog.gap_button.configure(text=f"下一处待处理（{len(self.targets)}）",
                                         state="normal" if self.targets else "disabled")

    def collect(self):
        changes = []
        for row, key, var, value, parse, *_ in self.edits:
            if var.get() != value:
                try:
                    changes.append((row, key, parse()))
                except (ValueError, StopIteration):
                    raise ValueError(f"请核对 {key} 的格式") from None
        for row, key, value in changes:
            row[key] = value

    def jump(self):
        if self.targets:
            i = self.targets.index(self.last) + 1 if self.last in self.targets else 0
            self.last = self.targets[i % len(self.targets)]
            self.dialog.card.reveal(self.last)
            self.last.focus_set()

    def properties(self, box, row, prefix, defaults=(), skip=(), required=()):
        for key in dict.fromkeys([*defaults, *row]):
            if key in skip:
                continue
            line = tk.Frame(box, bg="white")
            line.pack(fill="x", padx=8)
            spec = LABELS.get(key, {})
            title = TITLES.get(key, spec.get("label", key))
            if spec.get("unit"):
                title += " (" + spec["unit"] + ")"
            tk.Label(line, text=title, anchor="w", width=24, bg="white").pack(side="left")
            options = {"kind": KINDS, "size_unit": {"px":"px", "µm":"µm"},
                       "mode": {"shared":"共用", "separate":"分层"}}.get(key)
            if options:
                options = options.copy()
                if row.get(key):
                    options.setdefault(row[key], row[key])
            self.entry(line, row, key, prefix+"."+key, choices=options,
                       numeric=spec.get("type") == "number" or key == "tubes",
                       required=key in required)

    def batch(self, batch, title, path, delete=None, allow_mix=False):
        rows = batch["inputs"]
        def add():
            if not self.doc["ingredients"] and not allow_mix:
                raise ValueError("请先在原料清单添加原料")
            rows.append(dict(ingredient="", n=None, unit="µL"))
        box = self.panel(title, delete, add)
        fields = ("name", "note") if path.startswith("groups[") else ()
        self.properties(box, batch, path, fields, skip=("inputs", "id"), required=("name",))
        refs = {k: f"{v.get('name') or '未命名'} · {k}" for k,v in self.doc["ingredients"].items()}
        if allow_mix:
            refs[self.doc["work_process"]["mix"]["id"]] = "Mix · 整批配制"
        for i, dose in enumerate(rows):
            line = tk.Frame(box, bg="white")
            line.pack(fill="x", padx=8)
            self.button(line, "移除", lambda j=i: rows.pop(j))
            key = f"{path}.inputs[{i}]"
            self.entry(line, dose, "ingredient", key+".ingredient", choices=refs, required=True)
            tk.Label(line, text="×", bg="white").pack(side="left")
            self.entry(line, dose, "n", key+".n", numeric=True, required=True)
            self.entry(line, dose, "unit", key+".unit", required=True)
            if dose.get("note"):
                self.properties(box, dose, key, skip=set(dose)-{"note"})

    def build(self):
        d = self.doc
        p = d["work_process"]
        items = d["ingredients"]
        self.properties(self.panel("记录信息"), d["meta"], "meta", schema.blank_record()["meta"],
                        required=("title", "date"))
        def add():
            items[uuid4().hex[:10]] = dict(name="", kind="component")
        self.section("01  原料清单", add)
        def remove(key):
            if any(x["ingredient"] == key for b in native.batches(d) for x in b["inputs"]):
                raise ValueError("此原料仍在使用，请先移除对应的加入量。")
            del items[key]
        for key, row in items.items():
            kind = row.get("kind")
            extra = {"lipid": ("stock_mg_per_ml", "layer"), "dna": ("conc_ng_per_ul","construct"),
                     "protein": ("stock_um","final_um"), "atp": ("final_mm",)}.get(kind, ())
            box = self.panel(f"{KINDS.get(kind, kind)}  ·  {row.get('name') or '新原料'}",
                             lambda k=key: remove(k))
            self.button(box, "更新类别", lambda: None)
            self.properties(box, row, "ingredients."+key, ("name","kind",*extra,"note"), required=("name",))
        self.section("02  脂质配制")
        self.batch(p["lipid_preparation"], "脂质", "lipid_preparation")
        self.section("03  Mix 配制")
        self.batch(p["mix"], "整批用量", "mix")
        tubes = p["dispensing"]["tubes"]
        self.section("04  分装实验组", lambda: tubes.append(dict(name="", inputs=[], note="")))
        self.properties(self.panel("分装信息"), p["dispensing"], "dispensing", skip=("tubes",))
        for i, tube in enumerate(tubes):
            self.batch(tube, f"实验组 {i+1}  ·  {tube.get('name') or ''}", f"groups[{i}]",
                       lambda j=i: tubes.pop(j), True)
        self.batch(p["unassigned"], "待确认归属的用量", "unassigned", allow_mix=True)
        self.section("05  条件与成像")
        for key, label in (("emulsification","乳化"), ("centrifugation","离心"), ("incubation","孵育"),
                           ("other_membrane","其他条件"), ("imaging","成像"), ("analysis","分析")):
            self.properties(self.panel(label), (d if key in d else p)[key], key, self.template.get(key, self.template["work_process"].get(key, {})))
        self.properties(self.panel("操作步骤与备注"), p, "work_process", skip=set(p)-{"source_steps"})
        self.properties(self.body, d, "record", ("raw_notes",), skip=set(d)-{"raw_notes"})
        reasons = d.setdefault("not_applicable", {})
        box = self.panel("不适用说明 · 仅在对应条件不适用且已留空时填写")
        for key in sorted(submission.OPTIONAL):
            line = tk.Frame(box, bg="white")
            line.pack(fill="x")
            ttk.Label(line, text=schema.field_index()[key]["label"], width=26).pack(side="left")
            self.entry(line, reasons, key, "exempt."+key)
        self.update()
