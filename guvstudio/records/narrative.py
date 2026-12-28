"""Write a review copy from record JSON. Source data stays authoritative."""
import re
import tempfile
from html import escape

from . import convert, reverse, schema, submission


def fmt(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return re.sub(r"([\\|*_`\[\]])", r"\\\1", escape(" ".join(str(value).split()), quote=False))


def table(headers, rows):
    def line(cells):
        return "| " + " | ".join(fmt(x) for x in cells) + " |"

    return "\n".join([line(headers), line(["---"] * len(headers)), *map(line, rows)])


def render(doc):
    submission.check_shape(doc)
    record = doc["record"]
    steps = record.get("steps") or []
    fields = schema.field_index()
    gaps = schema.list_gaps(doc)
    issues = doc.get("ambiguities", [])
    out = ["# " + fmt(record["meta"].get("title") or "实验记录"),
           "> **Protocol 核对稿**　按记录顺序整理。表格来自 JSON，空白以 — 表示。请与原始 PDF 核对后使用。",
           "来源　" + fmt(doc.get("origin", {}).get("file"))]
    for issue in issues:
        if issue.get("path") == "meta.date":
            out.append("> **日期待核对**　" + fmt(issue.get("reason")))
    out.append("## 操作记录")
    if not steps:
        out.append("没有记录操作步骤，未根据配方推断流程。")
    for i, row in enumerate(steps, 1):
        text = row.get("action") or "未记录"
        title = "记录摘录"
        tag = "　".join(x for x in (
            f"第 {fmt(row['page'])} 页" if row.get("page") else "",
            f"组别 {fmt(row['group'])}" if row.get("group") else "") if x)
        out.append(f"{i}. **{fmt(title)}**　{fmt(text)}" + (f"　*（{tag}）*" if tag else ""))

    scalars = []
    for path, node in fields.items():
        if "[]" in path or path in ("steps", "meta.title", "meta.source_name", "meta.source_url"):
            continue
        value = convert._dig(record, path)
        if value in (None, "", []):
            continue
        if node["type"] == "list":
            cols = [(k, n) for k, n in node["item"]["fields"].items()
                    if any(row.get(k) not in (None, "") for row in value)]
            if cols:
                out.extend(["## " + node["label"],
                            table([label(n) for k, n in cols], [[r.get(k) for k, n in cols] for r in value])])
        else:
            owner = path.split(".")[-2] if "." in path else ""
            prefix = {"bsa":"BSA", "atp":"ATP", "crowder":"拥挤剂", "protein":"蛋白",
                      "incubation":"孵育", "imaging":"成像"}.get(owner, "")
            scalars.append(((prefix + " " + label(node)).strip(), value))
    if scalars:
        out.extend(["## 其他记录条件", table(["字段", "记录值"], scalars)])
    if gaps:
        out.append("## 提交前待补充")
        for gap in gaps:
            path = gap["path"]
            rows = gap.get("rows", [])
            names = []
            if rows:
                items = convert._dig(record, path.split("[]")[0])
                names = [items[j].get("name") or f"第 {j+1} 行" for j in rows]
            out.append(f"- {fmt(gap['label'])}　`{path}` " + "、".join(map(fmt, names)))
    notes = [a for a in issues if a.get("path") != "meta.date"]
    if notes or doc.get("warnings") or doc.get("not_applicable"):
        out.append("## 抽取时的疑点与说明")
        out.extend(f"- {fmt(a.get('reason'))}" for a in notes)
        out.extend("- " + fmt(w) for w in doc.get("warnings", []))
        out.extend(f"- `{path}` 不适用　{fmt(reason)}" for path, reason in doc.get("not_applicable", {}).items())
    missing = convert.unproven(doc)
    if missing:
        out.append("## 缺少引文的字段")
        out.append("、".join(fmt(path) for path in missing))
    return "\n\n".join(out) + "\n"


def label(node):
    return node["label"] + (f"（{node['unit']}）" if node.get("unit") else "")


def write(doc, path, *, sdk=False, model=None):
    if path.exists():
        raise FileExistsError("目标文件已存在，请另选文件名")
    submission.check_shape(doc)
    if sdk:
        if path.with_suffix(".reverse.json").exists():
            raise FileExistsError("同名逆向结果已存在，请另选文件名")
        return reverse.save_result(reverse.run(doc, model), path)
    content = render(doc)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return []
