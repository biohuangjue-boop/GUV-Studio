"""Local immutable protocol revisions. Only the revision identifier travels with a project."""
import copy
import datetime as dt
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path

from guvstudio.project.registry import local_folder
from guvstudio.records import schema
from guvstudio.records.convert import _assemble, _dig, unproven

OPTIONAL = {
    "inner_phase.atp.final_mm", "inner_phase.protein.final_um", "inner_phase.scaffolds",
    "membrane.centrifugation_rcf_g", "membrane.centrifugation_min",
    "incubation.temperature_c", "incubation.duration_min",
}
LOCKED = "请先提交与当前图像对应的实验记录。"
LINK = "记录版本.json"


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def source_pdf(file):
    from pypdf import PdfReader

    file = Path(file)
    try:
        pages = len(PdfReader(file).pages)
        if not pages:
            raise ValueError
    except Exception as exc:
        raise ValueError("无法读取 PDF，请检查文件或解除加密。") from exc
    return dict(file=file.name, pages=pages, sha256=digest(file.read_bytes()), mode="manual")


def draft(file):
    return _assemble({}, source_pdf(file))


def check_shape(document):
    if not isinstance(document, dict) or document.get("schema_version") != schema.SCHEMA_VERSION:
        raise ValueError("记录版本不支持。")
    if not all(isinstance(document.get(k, {}), dict) for k in ("origin", "sources", "not_applicable")):
        raise ValueError("记录来源或不适用标记无效。")
    if any(not isinstance(i, dict) for i in document.get("sources", {}).values()):
        raise ValueError("记录来源格式无效。")
    if not isinstance(document.get("ambiguities", []), list) or any(
        not isinstance(i, dict) for i in document.get("ambiguities", [])
    ):
        raise ValueError("存疑清单格式无效。")

    def walk(fields, record, prefix):
        if not isinstance(record, dict):
            raise ValueError(f"{prefix} 需要对象")
        for key, node in fields.items():
            path = prefix + key
            value = record.get(key)
            if "fields" in node:
                walk(node["fields"], value, path + ".")
            elif node.get("type") == "list":
                if not isinstance(value, list) and key in record:
                    raise ValueError(f"{path} 需要列表")
                for i, row in enumerate(value or []):
                    walk(node["item"]["fields"], row, f"{path}[{i}].")
            elif value is not None:
                kind = node["type"]
                if kind == "number":
                    valid = type(value) in (float, int) and math.isfinite(value)
                elif kind == "bool":
                    valid = isinstance(value, bool)
                else:
                    valid = isinstance(value, str)
                clean, error = schema.coerce(re.sub(r"\[\d+\]", "[]", path), value, node)
                if not valid or error or clean != value:
                    raise ValueError(error or f"{path} 格式错误")

    walk(schema.SPEC, document.get("record"), "")


def validate(document):
    if document.get("schema_version") == 2:
        from .native import check
        return check(document, complete=True)
    check_shape(document)
    record = document["record"]
    na = document.get("not_applicable", {})
    for path, reason in na.items():
        if (path not in OPTIONAL or not isinstance(reason, str) or not reason.strip()
                or _dig(record, path) not in (None, [])):
            raise ValueError(f"{path} 不适用标记无效，请清除已有值或填写原因。")
    gaps = schema.find_gaps(record, na)
    if gaps:
        raise ValueError("待补充 " + "、".join(g["label"] for g in gaps))
    names = [row["name"] for row in record["groups"]]
    if len(names) != len(set(names)):
        raise ValueError("分组名称不能重复。")
    return names


def signature(source):
    files = []
    paths = source.files or (source.path,)
    if not source.files and Path(source.path).is_dir():
        from guvstudio.imaging.media import is_single_picture, natural_path

        paths = sorted((p for p in Path(source.path).iterdir() if is_single_picture(p)), key=natural_path)
        if not paths:
            raise ValueError("未找到图片序列。")
    for item in paths:
        path = Path(item).resolve(strict=True)
        stat = path.stat()
        if not path.is_file():
            raise ValueError("请使用实际图像文件或已导入的图片序列。")
        files.append([str(path), stat.st_size, stat.st_mtime_ns])
    return digest(encode([files, source.pixel_um]))


def store(record_id):
    if not isinstance(record_id, str) or not re.fullmatch("[0-9a-f]{64}", record_id):
        raise ValueError(LOCKED)
    return local_folder("实验记录") / (record_id + ".json")


def submit(document, pdf, sources, groups, *, confirmed=False):
    if confirmed is not True:
        raise ValueError("请先人工核对原文、存疑提示和分组。")
    names = validate(document)
    origin = source_pdf(pdf)
    prior = document.get("origin") or {}
    if prior.get("sha256") and prior["sha256"] != origin["sha256"]:
        raise ValueError("所选 PDF 与草稿来源不同。")
    if not prior.get("sha256") and prior.get("file") != origin["file"]:
        raise ValueError("旧记录必须与原 PDF 文件名一致。")
    if not sources or len(sources) != len(groups) or any(g not in names for g in groups):
        raise ValueError("请为每份图像选择记录中已有的分组。")
    imaging = document.get("record", document)["imaging"]
    bindings = []
    for src, group in zip(sources, groups, strict=True):
        if imaging["size_unit"] != ("µm" if src.pixel_um else "px"):
            raise ValueError("成像单位与原图标定不符，请核对原图或记录。")
        if imaging.get("pixel_size_um") is not None and (
            not src.pixel_um or not math.isclose(src.pixel_um, imaging["pixel_size_um"], rel_tol=1e-5)
        ):
            raise ValueError("像素标定与原图不一致。")
        bindings.append(dict(source=signature(src), group=group, file=Path(src.path).name))
    if len({b["source"] for b in bindings}) != len(bindings):
        raise ValueError("输入图像重复，请核对分组。")
    result = copy.deepcopy(document)
    result.update(origin={**origin, "mode": prior.get("mode", "manual")}, gaps=[],
                  unverified=unproven(result) if "record" in result else result.get("unverified", []), bindings=bindings, status="submitted",
                  confirmed_at=dt.datetime.now(dt.timezone.utc).isoformat())
    from .workflow import pack
    data = encode(pack(result) if "record" in result else result)
    record_id = digest(data)
    atomic(store(record_id), data)
    return record_id


def read(record_id):
    try:
        data = store(record_id).read_bytes()
        if digest(data) != record_id:
            raise ValueError
        from .workflow import unpack
        doc = json.loads(data)
        if "recorded_amounts" in doc:
            doc = unpack(doc)
        names = validate(doc)
        if (doc["status"] != "submitted" or not doc["confirmed_at"] or not doc["bindings"]
                or not doc["origin"]["sha256"] or any(b["group"] not in names for b in doc["bindings"])):
            raise ValueError
        return doc
    except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
        raise ValueError(LOCKED) from None


def require_sources(sources):
    ids = {src.record_id for src in sources}
    if len(ids) != 1:
        raise ValueError(LOCKED)
    record_id = ids.pop()
    approved = {b["source"] for b in read(record_id)["bindings"]}
    if any(signature(src) not in approved for src in sources):
        raise ValueError("图像或标定已更改，请重新提交实验记录。")
    return record_id


def link(root, record_id):
    atomic(Path(root) / LINK, encode({"record_id": record_id}))


def project_id(root):
    root = Path(root)
    try:
        manifest = root / "分析参数.json"
        if manifest.is_file():
            if manifest.is_symlink():
                raise ValueError
            obj = json.loads(manifest.read_text("utf-8-sig"))
            record_id = obj.get("record_id")
            if record_id:
                bindings = read(record_id)["bindings"]
                approved = {row["source"] for row in bindings}
                if not obj.get("protocol_inputs") or not set(obj["protocol_inputs"]) <= approved:
                    raise ValueError
                if len(obj["inputs"]) != len(obj["protocol_inputs"]):
                    raise ValueError
                for src, key in zip(obj["inputs"], obj["protocol_inputs"], strict=True):
                    if src.get("record_id", record_id) != record_id:
                        raise ValueError
                    if not any(b["source"] == key and b["file"] == src["path"] for b in bindings):
                        raise ValueError
                return record_id
        path = root / LINK
        if path.is_symlink():
            raise ValueError
        info = json.loads(path.read_bytes())
        record_id = info["record_id"]
        read(record_id)
        if manifest.exists() or (root / "data/study.js").exists():
            raise ValueError
        return record_id
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        raise ValueError(LOCKED) from None


def attach(root, record_id):
    """Backfill an existing local project only after verifying its registered originals."""
    from guvstudio.core.models import Source
    from guvstudio.project.manifest import read_manifest
    from guvstudio.project.registry import _local_record
    from guvstudio.project.study import read_study

    root = Path(root)
    manifest = read_manifest(root)
    if manifest.get("record_id") or (root / LINK).exists():
        raise ValueError("项目已关联记录，请另存新版本。")
    study = read_study(root / "data/study.js")["study"]
    sources = [Source(**{**src, "record_id": record_id}) for src in
               json.loads(_local_record(study).read_text("utf8"))]
    require_sources(sources)
    if [Path(s.path).name for s in sources] != [item["path"] for item in manifest["inputs"]]:
        raise ValueError(LOCKED)
    for src in manifest["inputs"]:
        src["record_id"] = record_id
    manifest.update(record_id=record_id, protocol_inputs=[signature(src) for src in sources])
    atomic(root / "分析参数.json", encode(manifest))
