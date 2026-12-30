"""Canonical v2 document. Legacy conversion is confined to import."""
import copy
import math

from . import schema, workflow

KINDS = ("lipid", "dna", "protein", "component", "crowder", "bsa", "atp", "water", "buffer")
UNITS = ("µL", "mL", "nL", "ng", "µg", "mg", "fmol", "pmol")
AMOUNTS = {"volume_ul": "µL", "mass_ng": "ng", "amount_fmol": "fmol"}


def blank(origin=None):
    doc = workflow.pack(schema.new_document())
    doc.pop("recorded_amounts")
    doc["origin"] = origin or {}
    doc["work_process"]["unassigned"] = {"inputs": []}
    return doc


def batches(doc):
    p = doc["work_process"]
    yield p["lipid_preparation"]
    yield p["mix"]
    yield from p["dispensing"]["tubes"]
    yield p["unassigned"]


def migrate(source):
    doc = copy.deepcopy(source) if source.get("schema_version") == 2 else workflow.pack(source)
    p = doc["work_process"]
    for k, v in blank()["work_process"].items():
        p.setdefault(k, v)
    old = doc.pop("recorded_amounts", [])
    for key, row in doc["ingredients"].items():
        for field, unit in AMOUNTS.items():
            value = row.pop(field, None)
            if value is not None:
                old.append(dict(ingredient=key, n=value, unit=unit))
    # Historical summaries can restate an existing process dose. Never add them up.
    for item in old:
        if item.get("n") is None:
            continue
        if not any(all(x.get(k) == item.get(k) for k in ("ingredient", "unit", "n"))
                   for b in batches(doc) for x in b["inputs"]):
            p["unassigned"]["inputs"].append(item)
    return doc


def check(doc, complete=False):
    if doc.get("schema_version") != 2 or "recorded_amounts" in doc:
        raise ValueError("需要新版 v2 记录")
    items = doc["ingredients"]
    p = doc["work_process"]
    if not all(isinstance(doc.get(key), dict) for key in ("meta", "imaging", "analysis", "ingredients")):
        raise ValueError("记录信息、成像、分析和原料必须为对象")
    for key in ("emulsification", "centrifugation", "incubation", "other_membrane", "dispensing"):
        if not isinstance(p.get(key), dict):
            raise ValueError(f"操作部分缺少 {key}")
    if not isinstance(p["dispensing"]["tubes"], list):
        raise ValueError("实验组必须为列表")
    mix_id = doc["work_process"]["mix"]["id"]
    if not mix_id or mix_id in items:
        raise ValueError("Mix 编号冲突")
    for key, row in items.items():
        if not isinstance(row, dict) or not isinstance(row.get("name", ""), str):
            raise ValueError("请核对原料对象与名称")
        if not key or AMOUNTS.keys() & row.keys():
            raise ValueError("原料表不能保存用量")
        if complete and not str(row.get("name") or "").strip():
            raise ValueError("请填写原料名称")
    for idx, batch in enumerate(batches(doc)):
        if not isinstance(batch.get("inputs"), list):
            raise ValueError("每批用量必须为列表")
        for item in batch["inputs"]:
            ref = item["ingredient"]
            if ref not in items and not (idx >= 2 and ref == mix_id):
                raise ValueError("原料引用不存在或循环引用")
            n = item.get("n")
            if n is not None and (type(n) not in (int, float) or not math.isfinite(n) or n < 0):
                raise ValueError("用量必须是非负数字")
            if not isinstance(item.get("unit"), str) or not item["unit"].strip() or (complete and n is None):
                raise ValueError("请补充用量和单位")
    if complete:
        from . import submission
        r = schema.blank_record()
        p = doc["work_process"]
        for k in ("meta", "imaging", "analysis", "incubation"):
            r[k].update((p if k == "incubation" else doc)[k])
        r["membrane"].update(p["centrifugation"])
        r["groups"] = [{"name": t["name"]} for t in p["dispensing"]["tubes"]]
        inner = r["inner_phase"]
        for key, row in items.items():
            kind = row.get("kind")
            if kind == "lipid":
                doses = [x for x in p["lipid_preparation"]["inputs"] if x["ingredient"] == key]
                inner["lipids"].append(dict(row, volume_ul=doses[0]["n"] if doses else None))
            elif kind in ("dna", "group_scaffold"):
                inner["scaffolds"].append(row)
            elif kind in ("protein", "atp") and any(v is not None for v in row.values()):
                if kind == "atp" or row.get("final_um") is not None:
                    inner[kind].update(row)
        return submission.validate(dict(schema.new_document(r), not_applicable=doc.get("not_applicable", {})))


def review_notes(doc):
    """Surface possible identity conflicts without silently changing a reference."""
    from collections import Counter
    items = doc["ingredients"]
    tubes = doc["work_process"]["dispensing"]["tubes"]
    notes = []
    for ref, row in items.items():
        name = row.get("name") or ref
        if "+" in name and row.get("kind") in ("dna", "protein"):
            notes.append(f"请核对组合名称是否需要拆成独立原料 · {name}")
    for tube in tubes:
        refs = Counter(x.get("ingredient") for x in tube["inputs"])
        for ref, count in refs.items():
            if count > 1:
                notes.append(f"{tube.get('name')} · {ref} 出现 {count} 次，请核对是否重复")
    # A shared table column can represent a different named input for each group.
    prefixes = {workflow.key((t.get("name") or "").split("+")[0]) for t in tubes}
    for tube in tubes:
        prefix = workflow.key((tube.get("name") or "").split("+")[0])
        for dose in tube["inputs"]:
            ref = dose.get("ingredient")
            name = items.get(ref, {}).get("name")
            if name and workflow.key(name) in prefixes - {prefix} and prefix:
                notes.append(f"{tube.get('name')} · 引用了与另一组同名的原料 {name}，请对照表头")
    return notes
