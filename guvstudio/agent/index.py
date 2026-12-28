"""Index saved observations by UTF-8 byte offset. Never cache images or signal arrays."""

from __future__ import annotations

import hashlib
import io
import json
import os
from contextlib import contextmanager

from guvstudio.agent.access import require
from guvstudio.agent.storage import atomic_write
from guvstudio.measurement.size import final_size, in_range
from guvstudio.project.reader import StudyReader
from guvstudio.project.registry import local_folder
from guvstudio.selection.clear_rules import evaluate


def clear_in_range(o, bounds, level, circle=False):
    d, _ = final_size(o, circle)
    eligible = in_range(d, *(bounds or (0, 0)))
    return bool(eligible and evaluate(o[24] if len(o) > 24 else None, level)["keep"])


class _PositionReader(StudyReader):
    """Track byte offsets across decoder refills, including BOM and multibyte text."""

    def __init__(self, handle, first_byte):
        self.byte = first_byte
        self.mark = 0
        super().__init__(handle)

    def offset(self):
        self.byte += len(self.data[self.mark : self.pos].encode("utf8"))
        self.mark = self.pos
        return self.byte

    def refill(self):
        self.offset()
        super().refill()
        self.mark = 0

    def frame(self):
        spans = {}

        def objects():
            values = []
            for _ in self.entries("[", "]"):
                self.peek()
                start = self.offset()
                obj = self.value()
                end = self.offset()
                if obj is None:
                    continue
                require(isinstance(obj[0], str) and obj[0] not in spans, "同一帧存在无效或重复的 GUV 编号。")
                spans[obj[0]] = (start, end - start)
                values.append(obj)
            return values

        return self.mapping("objects", objects), spans


def _build(file, fields, level):
    rows = []

    def visit(i, ordinal, packed):
        frame, spans = packed
        observations = frame["objects"]
        circle = fields[i].get("circle_size") is True
        sizes = [d for o in observations if (d := final_size(o, circle)[0]) is not None]
        rows.append(
            dict(
                i=i,
                t=frame["sourceFrame"],
                minute=frame.get("minute"),
                spans=spans,
                region_gaps=frame.get("regionGaps", {}),
                summary=dict(
                    detected=len(observations),
                    suspected_contact_regions=len(frame.get("contactRegions") or []),
                    uncertain=sum(o[8] == "身份待定" for o in observations),
                    clear_in_range=sum(
                        clear_in_range(o, fields[i]["size_range"], level, circle) for o in observations
                    ),
                    measured_sizes=len(sizes),
                    mean_diameter=sum(sizes) / len(sizes) if sizes else None,
                ),
            )
        )

    first = 3 if file.read(3) == b"\xef\xbb\xbf" else 0
    file.seek(first)
    text = io.TextIOWrapper(file, encoding="utf8", newline="")
    try:
        study = _PositionReader(text, first).read(visit)
    finally:
        text.detach()
    require([f["key"] for f in study["fields"]] == [f["field"] for f in fields], "项目索引和视野不一致。")
    return rows


def _key(stat, fields, level):
    # Windows can report creation time for path.stat().st_ctime and change time for fstat().
    created = getattr(stat, "st_birthtime_ns", stat.st_ctime_ns)
    return [
        4,  # retain sparse per-observation gap adjustments
        stat.st_size,
        stat.st_mtime_ns,
        created,
        stat.st_dev,
        stat.st_ino,
        level,
        [[f["field"], f["size_range"], f.get("circle_size")] for f in fields],
    ]


def _cache_path(path):
    key = hashlib.sha256(os.path.normcase(str(path)).encode("utf8")).hexdigest()
    return local_folder("Agent索引") / (key + ".idx")


def _read_cache(path, key):
    try:
        if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
            return None
        with path.open("rb") as stream:
            digest, body = stream.read(32), stream.read()
        if hashlib.sha256(body).digest() != digest:
            return None
        data = json.loads(body)
        if data["key"] == key:
            return data["rows"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def _save_cache(path, key, rows):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
            return
        body = json.dumps(
            dict(key=key, rows=rows), ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf8")
        atomic_write(path, hashlib.sha256(body).digest() + body)
    except OSError:
        pass  # A read-only profile can still use the current query.


@contextmanager
def indexed_study(path, fields, level):
    """Reuse the index on subsequent CLI and MCP calls. Always read measurements from the project."""
    cache = _cache_path(path)
    with path.open("rb") as source:
        original = _key(os.fstat(source.fileno()), fields, level)
        rows = _read_cache(cache, original)
        fresh = rows is None
        if fresh:
            rows = _build(source, fields, level)

        def observation(spans, track):
            if track not in spans:
                return None
            start, length = spans[track]
            require(0 <= start < start + length <= original[1], "项目索引指向无效位置。")
            source.seek(start)
            o = json.loads(source.read(length))
            require(o[0] == track, "项目索引和 GUV 编号不一致。")
            return o

        yield rows, observation
        require(_key(path.stat(), fields, level) == original, "查询期间项目已改变，请重试。")
        if fresh:
            _save_cache(cache, original, rows)
