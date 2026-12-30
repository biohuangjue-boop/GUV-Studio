"""Versioned project records for an ordinary shared folder.

Each save publishes one new directory. There is no mutable HEAD, shared
database file, or lock on the share. Concurrent children are both retained.
Only application-owned paths derived from validated IDs are ever opened.
"""

import hashlib
import json
import os
import re
import stat
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

_NAME = "GUV-Library"
_SCHEMA = "guvstudio.library/1"
_ID = re.compile(r"[0-9a-f]{32}")
_LIMIT = 4 * 1024**2
_REQUIRED = {"project", "experiment", "author"}
_FIELDS = {
    "project": 500,
    "experiment": 500,
    "author": 160,
    "date": 10,
    "sample": 2000,
    "batch": 500,
    "replicate": 500,
    "condition": 10000,
    "instrument": 2000,
    "protocol": 100000,
    "notes": 100000,
    "findings": 100000,
    "conclusion": 100000,
}
_DETAIL = {"category": 500, "name": 500, "value": 10000, "unit": 200, "note": 10000}
# Optional sections are absent in pre-notebook snapshots. Include them only
# when supplied so historical revisions remain byte-for-byte verifiable.
_NARRATIVE = {"purpose": 100000, "pending": 100000}
_LINKS = {
    "groups": (dict(name=500, sample=2000, condition=10000, fields=10000, note=10000), "sample"),
    "sources": (dict(name=500, location=10000, note=10000), "location"),
}
_KEYS = {"version", "recordId", "parent", "savedAt", "data", "result"}
TEMPLATE_SCHEMA = "guv.experiment.v1"
_TIME = dict(start=8, timezone=6, zero=2000, interval=100, unit=3, duration=100, durationUnit=3, note=10000)
_QUANTITY = dict(value=100, unit=200, note=10000)
_TABLES = {
    "lipids": ("脂质", dict(name=500, **_QUANTITY)),
    "dna": ("DNA", dict(name=500, **_QUANTITY)),
    "dyes": ("染料", dict(name=500, channel=500, target=500, **_QUANTITY)),
    "osmotic": ("渗透", dict(side=500, method=2000, **_QUANTITY)),
}


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("项目库或版本编号无效。")
    return value


def _text(value, key, limit, required=False):
    if not isinstance(value, str) or "\x00" in value or len(value) > limit:
        raise ValueError(f"字段 {key} 需要有效文字，最多 {limit} 个字符。")
    if required and not value.strip():
        raise ValueError("请填写项目、实验和记录人，并检查成员姓名及条件、结果的名称。")
    return value


def _strings(raw, limits):
    if not isinstance(raw, dict) or raw.keys() - limits.keys():
        raise ValueError("实验模板包含无法识别的字段，请检查版本。")
    return {key: _text(raw.get(key, ""), key, limit) for key, limit in limits.items()}


def _quantity(value, unit, label):
    # Preserve the precision the user entered, and distinguish a blank from zero.
    if value and not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", value):
        raise ValueError(f"{label}请填写非负十进制数，未测请留空。")
    if value and not unit.strip():
        raise ValueError(f"{label}需注明单位。")


def normalize_template(raw):
    if (
        not isinstance(raw, dict)
        or raw.get("schema") != TEMPLATE_SCHEMA
        or raw.keys() - _TABLES.keys() - {"schema", "timing"}
    ):
        raise ValueError("实验模板格式或版本无效。")
    timing = _strings(raw.get("timing", {}), _TIME)
    if timing["start"] and not re.fullmatch(
        r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", timing["start"]
    ):
        raise ValueError("时间请写成 HH:MM 或 HH:MM:SS。")
    if timing["timezone"] and not re.fullmatch(
        r"[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00)", timing["timezone"]
    ):
        raise ValueError("时区请填写 UTC 偏移，例如 +08:00。")
    for key, unit, label in (("interval", "unit", "时间间隔"), ("duration", "durationUnit", "持续时间")):
        if timing[unit] not in ("", "ms", "s", "min", "h"):
            raise ValueError(f"{label}单位仅支持 ms、s、min、h。")
        _quantity(timing[key], timing[unit], label)
    clean = dict(schema=TEMPLATE_SCHEMA, timing=timing)
    for table, (label, limits) in _TABLES.items():
        rows = raw.get(table, [])
        if not isinstance(rows, list) or len(rows) > 500:
            raise ValueError(f"{label}记录最多可填写 500 行。")
        clean[table] = []
        for i, row in enumerate(rows, 1):
            item = _strings(row, limits)
            if table == "osmotic" and not item["side"].strip():
                raise ValueError(f"渗透记录第 {i} 行需填写位置。")
            if table == "dyes" and not (item["name"].strip() or item["channel"].strip()):
                raise ValueError(f"染料第 {i} 行需填写名称或通道。")
            if table in ("lipids", "dna") and not item["name"].strip():
                raise ValueError(f"{label}第 {i} 行需填写名称。")
            _quantity(item["value"], item["unit"], f"{label}第 {i} 行")
            clean[table].append(item)
    return clean


def _normalize(data):
    if not isinstance(data, dict) or data.keys() - _FIELDS.keys() - _NARRATIVE.keys() - _LINKS.keys() - {
        "members",
        "conditions",
        "outcomes",
        "template",
    }:
        raise ValueError("实验记录包含无法识别的字段。")
    clean = {k: _text(data.get(k, ""), k, limit, k in _REQUIRED) for k, limit in _FIELDS.items()}
    for key, limit in _NARRATIVE.items():
        if key in data:
            clean[key] = _text(data[key], key, limit)
    for section, (limits, alternate) in _LINKS.items():
        if section not in data:
            continue
        rows = data[section]
        if not isinstance(rows, list) or len(rows) > 500:
            raise ValueError("分组和来源请分别提供不超过 500 行的列表。")
        clean[section] = []
        for i, row in enumerate(rows, 1):
            item = _strings(row, limits)
            if not (item["name"].strip() or item[alternate].strip()):
                if section == "groups":
                    raise ValueError(f"分组第 {i} 行需填写组名或样本。")
                raise ValueError(f"来源第 {i} 行需填写名称或位置。")
            clean[section].append(item)
    # A missing template identifies an older record. Never materialize defaults
    # in it during reads, comparison or integrity verification.
    if "template" in data:
        clean["template"] = normalize_template(data["template"])
    if clean["date"]:
        try:
            if date.fromisoformat(clean["date"]).isoformat() != clean["date"]:
                raise ValueError
        except ValueError:
            raise ValueError("实验日期请填写有效的 YYYY-MM-DD 日期。") from None
    members = data.get("members", [])
    if not isinstance(members, list) or len(members) > 250:
        raise ValueError("请提供成员姓名列表，最多 250 位。")
    clean["members"] = [_text(name, "members", 160, True) for name in members]
    for section in ("conditions", "outcomes"):
        rows = data.get(section, [])
        if not isinstance(rows, list) or len(rows) > 500:
            raise ValueError("条件和结果请分别提供不超过 500 行的列表。")
        clean[section] = []
        for row in rows:
            if not isinstance(row, dict) or row.keys() - _DETAIL.keys():
                raise ValueError("条件或结果中包含无法识别的字段。")
            clean[section].append(
                {k: _text(row.get(k, ""), k, limit, k == "name") for k, limit in _DETAIL.items()}
            )
    return clean


def _encode(value):
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    except (TypeError, ValueError, RecursionError):
        raise ValueError("项目记录包含无效的文字或数值。") from None


def _check_size(data, result):
    if result is not None and not isinstance(result, dict):
        raise ValueError("分析摘要格式无效。")
    if len(_encode(data)) > _LIMIT or len(_encode(result)) > _LIMIT:
        raise ValueError("单条实验记录和结果摘要各自不能超过 4 MiB。")


def _checked(path, *, folder=True):
    info = path.lstat()
    expected = stat.S_ISDIR if folder else stat.S_ISREG
    if (
        not expected(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("项目库目录和记录需要使用实际文件，不能使用链接或挂接目录。")
    return info


def _read(path, limit):
    info = _checked(path, folder=False)
    if not 0 < info.st_size <= limit:
        raise ValueError("项目库文件大小异常。")
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) != info.st_size:
        raise ValueError("项目记录未读取完整，请检查连接后重试。")
    try:
        value = json.loads(raw.decode("utf8"))
    except (ValueError, RecursionError):
        raise ValueError("项目库记录格式错误。") from None
    if not isinstance(value, dict):
        raise ValueError("项目库记录格式错误。")
    return value


def _publish(target, filename, body, *, initialize=False):
    # Do not recreate a missing parent. A share may have disconnected since
    # it was opened. Regular mkdir inherits permissions on Windows 3.13.
    stage = target.with_name(f"GUV-{uuid4().hex}.running")
    stage.mkdir()
    identity = _checked(stage)
    try:
        if initialize:
            (stage / "versions").mkdir()
        with (stage / filename).open("xb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        if os.path.lexists(target):
            raise FileExistsError("同名目录已存在，未覆盖任何记录。")
        stage.rename(target)
    except BaseException:
        try:
            if os.path.samestat(identity, _checked(stage)):
                (stage / filename).unlink(missing_ok=True)
                if initialize:
                    (stage / "versions").rmdir()
                stage.rmdir()
        except (ValueError, OSError):
            pass  # A disconnected share can leave a .running directory. Never read it.
        raise


class Library:
    """A single selected share, identified again on every public operation."""

    def __init__(self, root):
        if not isinstance(root, (str, os.PathLike)) or not str(root).strip():
            raise ValueError("请先选择项目库所在的共享文件夹。")
        parent = Path(root).absolute()
        _checked(parent)
        existing = parent.name.casefold() == _NAME.casefold()
        self.path = parent if existing else parent / _NAME
        self._versions = self.path / "versions"
        self.warnings = []
        if not existing and not os.path.lexists(self.path):
            marker = {"schema": _SCHEMA, "id": uuid4().hex}
            try:
                _publish(self.path, "library.json", _encode(marker), initialize=True)
            except OSError:
                # A second client may have completed initialization first.
                if not os.path.lexists(self.path):
                    raise
        self.library_id = self._identity()

    def _identity(self):
        _checked(self.path.parent)
        _checked(self.path)
        try:
            marker = _read(self.path / "library.json", 1024)
            _checked(self._versions)
        except FileNotFoundError:
            raise ValueError("缺少项目库标识或版本目录，请核对共享位置与连接。") from None
        if set(marker) != {"schema", "id"} or marker["schema"] != _SCHEMA:
            raise ValueError("该目录不是支持的 GUV 项目库，请检查所选目录及软件版本。")
        return _identifier(marker["id"])

    def _check(self):
        try:
            current = self._identity()
        except OSError as exc:
            raise OSError("项目库暂时不可用，请检查共享目录、网络连接与权限。") from exc
        if current != self.library_id:
            raise ValueError("此路径已指向另一个项目库，请重新打开。")

    def _load(self, version):
        folder = self._versions / _identifier(version)
        _checked(folder)
        envelope = _read(folder / "record.json", 2 * _LIMIT + 8192)
        record = envelope.get("record")
        if (
            envelope.get("schema") != _SCHEMA
            or envelope.get("libraryId") != self.library_id
            or not isinstance(record, dict)
            or set(record) != _KEYS
            or record["version"] != version
            or envelope.get("sha256") != hashlib.sha256(_encode(record)).hexdigest()
        ):
            raise ValueError("记录的版本、所属库或完整性校验不一致。")
        _identifier(record["recordId"])
        if record["parent"] is not None:
            _identifier(record["parent"])
        stamp = record["savedAt"]
        if not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None:
            raise ValueError("保存时间无效。")
        _check_size(record["data"], record["result"])
        if record["data"] != _normalize(record["data"]):
            raise ValueError("实验记录缺少完整字段。")
        return record

    def list_records(self):
        self._check()
        versions = {}
        warnings = []
        for folder in self._versions.iterdir():
            if not _ID.fullmatch(folder.name):
                continue
            try:
                versions[folder.name] = self._load(folder.name)
            except (ValueError, FileNotFoundError):
                warnings.append(f"{folder.name} · 版本损坏、链接或缺少记录，已跳过。")
        # Verify each ancestry chain, independent of directory ordering and
        # clock differences between collaborators. Never hide a sibling edit.
        valid, invalid = set(), set()
        for version, record in versions.items():
            seen = set()
            node = version
            while node is not None and node not in valid and node not in invalid and node not in seen:
                parent = versions.get(node)
                if not parent or parent["recordId"] != record["recordId"]:
                    break
                seen.add(node)
                node = parent["parent"]
            if node is None or (node in valid and versions[node]["recordId"] == record["recordId"]):
                valid.update(seen)
            else:
                invalid.update(seen)
        warnings.extend(f"{v} · 父版本缺失或不匹配，已跳过。" for v in sorted(invalid))
        self._check()
        self.warnings = warnings
        return sorted((versions[v] for v in valid), key=lambda r: (r["savedAt"], r["version"]), reverse=True)

    def get(self, version):
        self._check()
        try:
            record = self._load(version)
            seen = {version}
            node = record["parent"]
            while node is not None:
                parent = self._load(node)
                if node in seen or parent["recordId"] != record["recordId"]:
                    raise ValueError("父版本关系无效，请检查记录。")
                seen.add(node)
                node = parent["parent"]
        except FileNotFoundError:
            raise ValueError("找不到此版本或其父版本，请刷新列表并核对项目库。") from None
        return record

    def save(self, payload, *, parent=None, result=None):
        data = _normalize(payload)
        _check_size(data, result)
        record_id = self.get(parent)["recordId"] if parent is not None else uuid4().hex
        record = dict(
            version=uuid4().hex,
            recordId=record_id,
            parent=parent,
            savedAt=datetime.now(UTC).isoformat(timespec="microseconds"),
            data=data,
            result=result,
        )
        # Snapshot before hashing. JSON converts numeric channel IDs to strings,
        # which can change the sorted key order (for example, 2 and 10).
        snapshot = json.loads(_encode(record))
        envelope = {
            "schema": _SCHEMA,
            "libraryId": self.library_id,
            "record": snapshot,
            "sha256": hashlib.sha256(_encode(snapshot)).hexdigest(),
        }
        self._check()
        _publish(self._versions / record["version"], "record.json", _encode(envelope))
        return envelope["record"]
