"""Local, version-scoped working copies. No draft is written to a project or shared drive."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from guvstudio.project.marks import _locked
from guvstudio.project.registry import local_folder
from guvstudio.review.settings import validate_update

MAX_BYTES = 2 * 1024 * 1024
FILTERS = {
    "ranges",
    "regionWidths",
    "regionPolicy",
    "stability",
    "clearOnly",
    "clearStrictness",
    "trackingFit",
    "cohort",
    "strategy",
    "relink",
    "topN",
    "quality",
}
LISTS = {"includedIds", "excludedIds", "excludedObservations"}


class StaleDraft(ValueError):
    """An older tab or a replaced result attempted to overwrite a working copy."""


def _version(root):
    root = Path(root).resolve(strict=True)
    study = (root / "data/study.js").resolve(strict=True)
    if not study.is_relative_to(root) or not study.is_file():
        raise ValueError("无效项目")
    stamp = study.stat()
    # The immutable study is potentially hundreds of MB. Use its file identity and
    # write stamp, just like the plan cache, without reopening image or object data.
    key = [os.path.normcase(str(root)), stamp.st_ino, stamp.st_size, stamp.st_mtime_ns]
    return hashlib.sha256(json.dumps(key).encode("ascii")).hexdigest()


def _validate(value):
    if not isinstance(value, dict) or set(value) - {"draft", "manual", "event", "qualityVersion"}:
        raise ValueError("复核草稿格式无效")
    if "qualityVersion" in value and (
        "draft" not in value or type(value["qualityVersion"]) is not int or value["qualityVersion"] != 4
    ):
        raise ValueError("优选草稿版本无效")
    if "draft" in value:
        draft = value["draft"]
        if not isinstance(draft, dict) or set(draft) - FILTERS:
            raise ValueError("复核草稿参数无效")
        validate_update(dict(draft, action="full", trialFrames=None))
    if "event" in value:
        from guvstudio.reporting.size_events import settings

        settings(value["event"])
    if "manual" in value:
        lists = value["manual"]
        if not isinstance(lists, dict) or set(lists) != LISTS:
            raise ValueError("手动名单无效")
        for mapping in lists.values():
            if not isinstance(mapping, dict):
                raise ValueError("按视野指定手动名单")
            for field, items in mapping.items():
                if (
                    not isinstance(field, str)
                    or not 0 < len(field) <= 256
                    or field in {"__proto__", "constructor", "prototype"}
                    or not isinstance(items, list)
                    or any(not isinstance(item, str) or not 0 < len(item) <= 256 for item in items)
                ):
                    raise ValueError("视野或编号格式无效")
    return value


def _path(version):
    return local_folder("复核草稿") / (version + ".json")


def _load(path):
    if path.is_symlink():
        raise ValueError("无效草稿位置")
    if not path.exists():
        return dict(revision=0, value={})
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("草稿过大")
    data = json.loads(path.read_text("utf8"))
    if not isinstance(data, dict) or type(data.get("revision")) is not int or data["revision"] < 0:
        raise ValueError("草稿版本无效")
    return dict(revision=data["revision"], value=_validate(data.get("value")))


def snapshot(root):
    version = _version(root)
    return dict(version=version, **_load(_path(version)))


def read_draft(root):
    """Return saved parameters and manual edits only, or {} for a clean project."""
    return snapshot(root)["value"]


def script_seed(root):
    # Only the trusted application template receives the startup state. Never
    # interpolate draft strings into JavaScript source or into a portable export.
    try:
        seed = json.dumps(snapshot(root), ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, OverflowError):
        seed = '{"unavailable":true}'
    return ('"use strict";\nwindow.GUVDraftSeed=JSON.parse(' + json.dumps(seed) + ");\n").encode("ascii")


def save(root, body):
    if not isinstance(body, dict) or set(body) != {"version", "revision", "value"}:
        raise ValueError("缺少草稿版本")
    version = _version(root)
    if body["version"] != version:
        raise StaleDraft()
    if type(body["revision"]) is not int:
        raise ValueError("无效草稿版本")
    value = _validate(body["value"])
    path = _path(version)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    if lock.is_symlink():
        raise ValueError("无效草稿位置")
    with _locked(lock):
        previous = _load(path)
        if previous["revision"] != body["revision"] or _version(root) != version:
            raise StaleDraft()
        # Keep a revision even after discard, so an old tab cannot resurrect it.
        result = dict(revision=previous["revision"] + 1, value=value)
        encoded = json.dumps(result, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode(
            "utf8"
        )
        if len(encoded) > MAX_BYTES:
            raise ValueError("草稿过大")
        out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(out.name)
        try:
            with out:
                out.write(encoded)
                out.flush()
                os.fsync(out.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return result
