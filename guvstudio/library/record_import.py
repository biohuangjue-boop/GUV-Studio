"""Local, opt-in experiment import. The parser has no access to a project or a library.

Adapted from the protocol agent's pypdf extraction and page references. A document
can supply *suggestions* but never commands, save operations or guessed values.
"""

import base64
import io
import re
from datetime import date

from guvstudio.library import store

PDF_LIMIT = 12 * 1024**2
REQUEST_LIMIT = 4 * (PDF_LIMIT // 3) + 4096
TEXT_LIMIT = 250_000
PAGE_LIMIT = 100

_LABELS = {
    "project": "项目|项目名|项目名称|project|project name",
    "experiment": "实验|实验名|实验标题|实验名称|标题|title|experiment|experiment title|experiment name",
    "author": "记录人|实验人|实验者|作者|author|recorded by|operator",
    "members": "成员|实验成员|参与者|团队成员|members|contributors|participants",
    "date": "日期|实验日期|date|experiment date",
    "purpose": "目的|实验目的|研究目的|目标|purpose|goal|aim|objective|objectives",
    "sample": "样本|样品|样本编号|样品编号|sample|sample id",
    "batch": "批次|批号|batch|lot",
    "replicate": "重复|重复编号|replicate",
    "condition": "条件|实验条件|条件说明|condition|conditions|experimental conditions",
    "instrument": "仪器|设备|仪器型号|显微镜|instrument|microscope|equipment",
    "protocol": "步骤|方法|实验方案|实验步骤|实验方法|protocol|procedure|methods",
    "findings": "现象|观察|实验现象|观察现象|观察结果|结果|实验结果|observation|observations|findings|results",
    "conclusion": "结论|实验结论|解释|解释与结论|conclusion|conclusions|interpretation",
    "pending": "待核对|待确认|待解决|待核实|待办|pending|to verify|open questions|follow-up",
    "notes": "备注|特殊备注|补充说明|note|notes|comments",
    "start": "开始时间|起始时间|start|start time",
    "timezone": "时区|timezone|time zone",
    "zero": "零时刻|时间零点|time zero",
    "interval": "采集间隔|时间间隔|帧间隔|interval|frame interval",
    "duration": "持续时间|时长|duration",
    "groups": "分组|实验分组|组别|group|groups",
    "conditions": "条件项|自定义条件|condition item",
    "outcomes": "结果项|自定义结果|outcome|result item",
    "lipids": "脂质|脂质组成|脂质配方|lipid|lipids|lipid composition",
    "dna": "DNA|DNA组成|DNA构建|DNA construct",
    "dyes": "染料|荧光染料|染料与通道|染料（通道）|dye|dyes|fluorophore",
    "osmotic": "渗透|渗透压|渗透浓度|osmolality|osmolarity|osmotic pressure",
    "sources": "来源|出处|资料来源|source|reference",
}
_ALIASES = {label.casefold(): key for key, names in _LABELS.items() for label in names.split("|")}
_MULTILINE = {"purpose", "condition", "protocol", "findings", "conclusion", "pending", "notes"}
_TABLES = {
    "groups": "name sample condition fields note",
    "sources": "name location note",
    "conditions": "name value unit category note",
    "outcomes": "name value unit category note",
    "lipids": "name value unit note",
    "dna": "name value unit note",
    "dyes": "name channel target value unit note",
    "osmotic": "side value unit method note",
}
_TEMPLATE_ROWS = {"lipids", "dna", "dyes", "osmotic"}
_TIMES = {"start", "timezone", "zero", "interval", "duration"}
_SECTION_TITLES = {
    "基本信息", "记录信息", "实验信息", "采集设置", "采集通道", "成像参数", "分组与视野", "分组及视野",
    "观察与指标", "结果与讨论", "参考资料", "参考文献", "general information", "acquisition settings",
    "results and discussion", "references",
}


class _UnsupportedPDF(ValueError):
    """Specific, user-facing guidance for an otherwise readable PDF."""


def _read_pdf(encoded):
    if len(encoded) > REQUEST_LIMIT - 4096:
        raise ValueError("请选择不超过 12 MiB 的 PDF。")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError("未能读取 PDF，请重新选择文件。") from None
    if not raw.startswith(b"%PDF-"):
        raise ValueError("请选择包含文字的 PDF 文件。")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("本机缺少 PDF 读取组件，请粘贴文本或更新软件。") from None
    pages, total = [], 0
    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise _UnsupportedPDF("暂不支持加密 PDF，请粘贴需要的文字。")
        if len(reader.pages) > PAGE_LIMIT:
            raise _UnsupportedPDF("一次最多读取 100 页，请只选相关页面。")
        for page in reader.pages:
            text = (page.extract_text() or "").strip()
            total += len(text)
            if total > TEXT_LIMIT:
                raise _UnsupportedPDF("文字过多，请只选相关页面或粘贴不超过 25 万字的文字。")
            pages.append(text)
    except _UnsupportedPDF:
        raise
    except Exception:
        raise ValueError("无法解析 PDF，请尝试粘贴相关文字。") from None
    if not any(pages):
        raise ValueError("未读到可提取的文字。扫描件请先识别文字，再粘贴需要的内容。")
    return pages


def _sections(page):
    """Collect explicit labels and multiline notes. Never match a term in running prose."""
    current, title, lines = "", "", []
    for line in page.splitlines():
        raw = line.strip().strip("\ufeff")
        if not raw:
            continue
        clean = re.sub(r"^(?:#{1,6}\s*|[-*•]\s+|\d{1,2}[.、)]\s*)", "", raw)
        parts = re.split(r"[:：]", clean, maxsplit=1)
        label = " ".join(parts[0].strip(" *").split())
        key = _ALIASES.get(label.casefold())
        if key:
            if current and lines:
                yield current, title, "\n".join(lines)
            current, title, lines = key, label, []
            if len(parts) == 2:
                item = parts[1].strip()
                if item.startswith("**") and raw.startswith("**"):
                    item = item[2:].strip()
                if item:
                    lines.append(item)
        elif label.casefold() in _SECTION_TITLES or raw.startswith("#") or (
            len(parts) == 2 and (not parts[1].strip() or re.fullmatch(r"[^\W\d_][\w -]{0,24}", label))
        ):
            # PDF extraction often separates a numbered subheading from its number.
            if label.casefold() in _SECTION_TITLES and len(lines) > 1 and lines[-1].isdecimal():
                lines.pop()
            if current and lines:
                yield current, title, "\n".join(lines)
            current, lines = "", []
        elif current in _MULTILINE:
            lines.append(raw)
        elif current in _TABLES and ("|" in raw or "｜" in raw):
            lines.append(clean)
        elif current and not lines and len(parts) == 1:
            lines.append(raw)
    if current and lines:
        yield current, title, "\n".join(lines)


def _time(key, value):
    if key == "timezone":
        return {key: value.removeprefix("UTC").strip()}
    if key == "start" and re.fullmatch(r"\d:\d{2}(?::\d{2})?", value):
        value = "0" + value
    if key not in ("interval", "duration"):
        return {key: value}
    match = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)\s*(ms|min|s|h|毫秒|秒|分钟|小时)", value)
    if not match:
        raise ValueError("时间请写明数值和单位。")
    number, unit = match.groups()
    unit = {"毫秒": "ms", "分钟": "min", "秒": "s", "小时": "h"}.get(unit, unit)
    return {key: number, ("unit" if key == "interval" else "durationUnit"): unit}


def _scalar(key, value):
    if key == "date":
        match = re.fullmatch(r"(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?", value)
        if not match:
            raise ValueError("日期请使用年月日。")
        return date(*map(int, match.groups())).isoformat()
    if key == "members":
        return [s.strip() for s in re.split(r"[,，、;；]", value) if s.strip()]
    return value


def _row(key, line):
    columns = _TABLES[key].split()
    # Leading separators represent empty cells, e.g. a known channel with no dye name.
    parts = [v.strip() for v in re.split(r"[|｜]", line)]
    if len(parts) > len(columns):
        raise ValueError("条目分列过多。")
    return dict(zip(columns, parts))


def _check(key, value):
    # Validate only the proposed section, with the same constraints used by Save.
    store._normalize({**dict.fromkeys(("project", "experiment", "author"), "_"), key: value})


def _propose(draft, key, item):
    if key in _TABLES:
        row = _row(key, item)
        if key in _TEMPLATE_ROWS:
            store.normalize_template(dict(schema=store.TEMPLATE_SCHEMA, **{key: [row]}))
            parent = draft.setdefault("template", {"schema": store.TEMPLATE_SCHEMA})
            path = f"template.{key}"
        else:
            _check(key, [row])
            parent, path = draft, key
        rows = parent.setdefault(key, [])
        if len(rows) >= (499 if key == "sources" else 500):
            raise ValueError("条目过多。")
        rows.append(row)
        return [f"{path}.{len(rows) - 1}"]
    if key in _TIMES:
        timing = _time(key, item)
        store.normalize_template(dict(schema=store.TEMPLATE_SCHEMA, timing=timing))
        time = draft.setdefault("template", {"schema": store.TEMPLATE_SCHEMA}).setdefault("timing", {})
        if any(k in time and time[k] != v for k, v in timing.items()):
            raise ValueError("存在不同的时间设置。")
        time.update(timing)
        return [f"template.timing.{name}" for name in timing]
    value = _scalar(key, item)
    if key in draft:
        if draft[key] == value:
            return []
        if key not in _MULTILINE:
            raise ValueError("存在多个值。")
        value = draft[key] + "\n" + value
    _check(key, value)
    draft[key] = value
    return [key]


def import_draft(payload):
    """Read selected content in memory. No path resolution, OCR, network or persistence."""
    if not isinstance(payload, dict) or set(payload) - {"name", "pdf", "text"}:
        raise ValueError("请选择一份 PDF 或粘贴文字。")
    name = payload.get("name", "")
    if not isinstance(name, str) or len(name) > 500 or "\x00" in name:
        raise ValueError("文件名无效。")
    name = re.split(r"[\\/]", name)[-1].strip()
    if ("pdf" in payload) == ("text" in payload):
        raise ValueError("请选择一份 PDF 或粘贴文字。")
    pdf = "pdf" in payload
    content = payload["pdf" if pdf else "text"]
    if not isinstance(content, str) or not content.strip() or "\x00" in content:
        raise ValueError("请提供要提取的内容。")
    if not pdf and len(content) > TEXT_LIMIT:
        raise ValueError("请粘贴不超过 25 万字的文字。")
    pages = _read_pdf(content) if pdf else [content]
    draft, warnings, evidence, seen = {}, [], {}, set()
    for page, text in enumerate(pages, 1):
        where = f"第 {page} 页" if pdf else "文本"
        if not text:
            warnings.append(f"{where}未读到文字，请手动核对。")
            continue
        for key, label, value in _sections(text):
            for item in value.splitlines() if key in _TABLES else [value]:
                try:
                    paths = _propose(draft, key, item)
                except ValueError:
                    warnings.append(f"{where}的「{label}」格式不明或值冲突，请核对原文。")
                    continue
                for path in paths:
                    seen.add(page)
                    sample = " ".join(item.split())
                    snippet = f"{where} · {label}：{sample[:160]}" + ("…" if len(sample) > 160 else "")
                    evidence[path] = (evidence[path] + " / " if path in evidence else "") + snippet
    if seen:
        location = "第 " + "、".join(map(str, sorted(seen))) + " 页" if pdf else "粘贴文本"
        docs = draft.setdefault("sources", [])
        doc = dict(name=name or ("PDF" if pdf else "粘贴文本"), location=location, note="本机提取，请核对原文。")
        evidence[f"sources.{len(docs)}"] = location
        docs.append(doc)
    else:
        warnings.append("未识别到带标题的实验字段。请使用「实验目的：内容」等格式或手动填写。")
    return dict(draft=draft, warnings=list(dict.fromkeys(warnings)), evidence=evidence, pages=len(pages))
