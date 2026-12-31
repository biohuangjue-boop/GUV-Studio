"""Durable per-user review notes and frame bookmarks for an opened acquisition."""

import hashlib
import json
import math
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from guvstudio.project.reader import StudyReader
from guvstudio.project.registry import local_folder
from guvstudio.project.study import read_study

COLLECTIONS = ("notes", "bookmarks")
TYPES = {"身份错配", "漏检", "误检", "重复检出", "轮廓偏差", "核心区偏移", "通过", "其他"}
MAX_BYTES = 10 * 1024 * 1024
_STREAM_AT = 32 * 1024 * 1024
SNAPSHOT_NAME = "复核意见与关键帧.json"
_thread_lock = threading.RLock()


# The two formats we write begin with {"version":...,"study":...} or
# {"study":...}. An unfamiliar prefix must fall back to the validated index.
_HEADER = re.compile(r'\s*\{\s*(?:"version"\s*:\s*\d+\s*,\s*)?"study"\s*:\s*')


def _header_name(path, *, wrapped=False):
    with path.open(encoding="utf-8-sig") as stream:
        text = stream.read(1024)
    if wrapped:
        prefix = re.match(r"\s*window\.GUV_STUDY\s*=\s*", text)
        if not prefix:
            return None
        text = text[prefix.end():]
    match = _HEADER.match(text)
    if match:
        name, _ = json.JSONDecoder().raw_decode(text, match.end())
        if isinstance(name, str) and name:
            return name
    return None


def _empty_read(root, directory):
    """Rule out a match without decoding the entire image history. Never authorize a write here."""
    if (root / SNAPSHOT_NAME).is_file():
        return None
    try:
        study = _header_name(root / "data/study.js", wrapped=True)
        if not study:
            return None
        if directory.is_dir():
            for path in directory.iterdir():
                if path.suffix == ".json" and _header_name(path) in (None, study):
                    return None
    except (OSError, ValueError):
        return None
    return dict(schema=1, study=study, notes=[], bookmarks=[])


@lru_cache(maxsize=8)
def _index(root, size, mtime):
    path = root / "data/study.js"
    if size < _STREAM_AT:
        return _study_index(read_study(path))
    # Only the frame numbers and distinct IDs are needed to validate annotations.
    ids = {}

    def frame(i, _ordinal, row):
        ids.setdefault(i, set()).update(o[0] for o in row.get("objects", ()) if o and o[0])
        return {"sourceFrame": row["sourceFrame"]}

    with path.open(encoding="utf-8-sig") as stream:
        data = StudyReader(stream).read(frame)
    for i, field in enumerate(data["fields"]):
        field["cohort"] = set(field.get("cohort") or ()).union(ids.get(i, ()))
    return _study_index(data)


def _study_index(data):
    fields = {}
    signature = []
    for f in data["fields"]:
        frames = f["frames"]
        ids = {o[0] for fr in frames for o in fr.get("objects", ()) if o and o[0]}
        ids.update(f.get("cohort") or [])
        source_frames = [fr["sourceFrame"] for fr in frames]
        fields[f["key"]] = (source_frames, set(source_frames), ids, f["width"], f["height"])
        signature.append([f["key"], f.get("source"), f.get("label"), f["width"], f["height"], source_frames])
    study = data["study"]
    key = hashlib.sha256(
        json.dumps([study, signature], ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    return study, fields, key


def _text(v, limit, required=False):
    if not isinstance(v, str) or len(v) > limit or (required and not v.strip()):
        raise ValueError("复核记录文字字段无效")
    return v


def _record(raw, collection, fields):
    if not isinstance(raw, dict) or raw.get("field") not in fields:
        raise ValueError("未知视野")
    rid = _text(raw.get("id"), 200, True)
    key = raw["field"]
    frames, numbers, ids, width, height = fields[key]
    obj = _text(raw.get("object") or "", 100)
    if obj and obj not in ids:
        raise ValueError("此视野没有该编号")
    common = dict(id=rid, field=key, object=obj, updated=_text(raw.get("updated") or "", 50))
    if collection == "bookmarks":
        source = raw.get("sourceFrame")
        if type(source) is not int or source not in numbers:
            raise ValueError("此视野没有该原始帧")
        return dict(common, sourceFrame=source)
    frame = raw.get("frame")
    if type(frame) is not int or not 1 <= frame <= len(frames) or raw.get("type") not in TYPES:
        raise ValueError("复核帧或类型无效")
    if "sourceFrame" in raw and raw["sourceFrame"] != frames[frame - 1]:
        raise ValueError("原始帧与复核帧不符")

    def coord(k, maximum):
        v = raw.get(k)
        if v is None:
            return None
        if type(v) not in (int, float) or not math.isfinite(v) or v < 0 or v > maximum:
            raise ValueError("复核建议数值无效")
        return v

    geometry = {}
    if "sketch" in raw:
        points = raw["sketch"]
        if (not isinstance(points, list) or not 6 <= len(points) <= 1024 or len(points) % 2
                or any(type(v) not in (int, float) or not math.isfinite(v)
                       or not 0 <= v <= (height if i % 2 else width) - 1 for i, v in enumerate(points))):
            raise ValueError("试跑描边超出原图或点数无效")
        geometry["sketch"] = points
    return dict(
        common,
        **geometry,
        frame=frame,
        sourceFrame=frames[frame - 1],
        reviewer=_text(raw.get("reviewer"), 80, True),
        type=raw["type"],
        replacement=_text(raw.get("replacement", ""), 50),
        text=_text(raw.get("text", ""), 2000),
        created=_text(raw.get("created", ""), 50),
        x=coord("x", width - 1),
        y=coord("y", height - 1),
        diameter=coord("diameter", float("inf")),
    )


@contextmanager
def _locked(path):
    # Serialize edits both across application instances and within this process.
    with _thread_lock, path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def access(project_root, changes=None, *, loaded_study=None):
    root = Path(project_root)
    directory = local_folder("复核记录")
    if loaded_study is None and changes is None:
        empty = _empty_read(root, directory)
        if empty is not None:
            return empty
    if loaded_study is None:
        stat = (root / "data/study.js").stat()
        study, fields, key = _index(root, stat.st_size, stat.st_mtime_ns)
    else:
        study, fields, key = _study_index(loaded_study)
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / (key + ".json")
    with _locked(file.with_suffix(".lock")):
        state = (
            json.loads(file.read_text("utf8"))
            if file.is_file()
            else dict(study=study, notes={}, bookmarks={}, removed={"notes": [], "bookmarks": []})
        )
        if state.get("study") != study:
            raise ValueError("复核记录的项目不符")
        dirty = False
        shared = root / SNAPSHOT_NAME
        if (
            shared.is_file()
            and shared.resolve().is_relative_to(root.resolve())
            and shared.stat().st_size <= MAX_BYTES
        ):
            package = shared.read_bytes()
            signature = hashlib.sha256(package).hexdigest()
            if state.get("importedHash") != signature:
                try:
                    seed_data = json.loads(package.decode("utf-8-sig"))
                    if seed_data.get("schema") == 1 and seed_data.get("study") == study:
                        for collection in COLLECTIONS:
                            incoming = seed_data.get(collection, [])
                            if not isinstance(incoming, list):
                                continue
                            for raw in incoming:
                                try:
                                    item = _record(raw, collection, fields)
                                except (KeyError, ValueError, TypeError):
                                    continue
                                rid = item["id"]
                                values = state[collection]
                                if rid not in state["removed"][collection] and (
                                    rid not in values or item["updated"] > values[rid]["updated"]
                                ):
                                    values[rid] = item
                except (UnicodeError, ValueError, AttributeError, RecursionError):
                    pass
                state["importedHash"] = signature
                dirty = True
        if changes is not None:
            if (
                not isinstance(changes, dict)
                or changes.get("study") != study
                or changes.get("collection") not in COLLECTIONS
            ):
                raise ValueError("复核记录的项目或类型不符")
            collection = changes["collection"]
            seed = changes.get("seed", False)
            put = changes.get("put")
            remove = changes.get("remove")
            if (
                type(seed) is not bool
                or not isinstance(put, list)
                or not isinstance(remove, list)
                or (seed and remove)
            ):
                raise ValueError("复核修改格式无效")
            if len(put) + len(remove) > 32000:
                raise ValueError("一次提交的复核记录过多")
            values = state[collection]
            removed = set(state["removed"][collection])
            for raw in put:
                item = _record(raw, collection, fields)
                rid = item["id"]
                if seed and (rid in removed or rid in values and values[rid]["updated"] >= item["updated"]):
                    continue
                values[rid] = item
                removed.discard(rid)
            for rid in remove:
                _text(rid, 200, True)
                values.pop(rid, None)
                removed.add(rid)
            state["removed"][collection] = sorted(removed)
            dirty = True
        if dirty:
            with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=directory, delete=False) as out:
                temp = Path(out.name)
            try:
                temp.write_text(
                    json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
                    encoding="utf8",
                )
                temp.replace(file)
            finally:
                temp.unlink(missing_ok=True)
        return dict(
            schema=1,
            study=study,
            notes=list(state["notes"].values()),
            bookmarks=list(state["bookmarks"].values()),
        )


def snapshot(project_root, *, loaded_study=None):
    """Share the project-scoped annotations without exporting machine paths or tombstones."""
    if not (Path(project_root) / "data/study.js").is_file():
        return None
    records = access(project_root, loaded_study=loaded_study)
    return records if records["notes"] or records["bookmarks"] else None
