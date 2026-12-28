"""One versioned experiment record per result, shared by Review, Library and Agent.

Reading never creates files. Only experiment.json follows an exported project.
Previous edits and the writer lock are private to the editable result directory.
An origin is an immutable reference to a library version, never a filesystem path.
"""

import json
import os
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from guvstudio.library import store
from guvstudio.project.marks import _locked

FILENAME = "experiment.json"
HISTORY = ".experiment-history"
SCHEMA = "guv.project-experiment.v1"
_KEYS = {"schema", "version", "parent", "savedAt", "data", "origin"}
_MAX = store._LIMIT + 8192


class StaleExperiment(ValueError):
    """Another tab or process has already updated this project."""


def _folder(root):
    if not isinstance(root, (str, os.PathLike)) or not str(root).strip():
        raise ValueError("请选择分析项目。")
    path = Path(root).absolute()
    store._checked(path)
    return path


def _origin(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"libraryId", "recordId", "version"}:
        raise ValueError("关联的实验来源无效。")
    return {k: store._identifier(v) for k, v in value.items()}


def _validate(record):
    if not isinstance(record, dict) or set(record) != _KEYS or record["schema"] != SCHEMA:
        raise ValueError("实验记录格式或版本无效。")
    store._identifier(record["version"])
    if record["parent"] is not None and store._identifier(record["parent"]) == record["version"]:
        raise ValueError("父版本不能指向自身。")
    _origin(record["origin"])
    stamp = record["savedAt"]
    if not isinstance(stamp, str) or len(stamp) > 64 or datetime.fromisoformat(stamp).tzinfo is None:
        raise ValueError("实验记录的保存时间无效。")
    store._check_size(record["data"], None)
    if store._normalize(record["data"]) != record["data"]:
        raise ValueError("实验记录缺少完整字段。")
    return record


def _single(path):
    info = store._checked(path, folder=False)
    if info.st_nlink > 1:
        raise ValueError("实验记录不能使用硬链接。")
    return info


def _read(path):
    _single(path)
    with path.open("rb") as reader:
        # Recheck the opened file, so an atomic replacement cannot mix metadata
        # from one revision with data from another.
        if not os.path.samestat(os.fstat(reader.fileno()), _single(path)):
            raise StaleExperiment("实验记录已变更，请刷新后重试。")
        body = reader.read(_MAX + 1)
    if len(body) > _MAX:
        raise ValueError("实验记录超出允许大小。")
    try:
        return _validate(json.loads(body.decode("utf-8")))
    except (ValueError, RecursionError) as exc:
        raise ValueError("实验记录格式无效，已保留原文件。") from exc


def load(root):
    """Return the current revision or None for a project with no saved experiment."""
    root = _folder(root)
    try:
        return _read(root / FILENAME)
    except FileNotFoundError:
        store._checked(root)
        return None


def read_version(root, version):
    """Look up a local revision by id, without following a link to the library."""
    version = store._identifier(version)
    root = _folder(root)
    # A previously saved revision remains readable even with a damaged HEAD.
    try:
        folder = _folder(root / HISTORY)
        result = _read(folder / (version + ".json"))
    except FileNotFoundError:
        current = load(root)
        if current and current["version"] == version:
            return current
        raise
    if result["version"] != version:
        raise ValueError("实验历史与请求的版本编号不符。")
    return result


@contextmanager
def _writer(root):
    folder = root / HISTORY
    folder.mkdir(exist_ok=True)
    identity = store._checked(folder)
    lock = folder / "write.lock"
    try:
        _single(lock)
    except FileNotFoundError:
        pass
    with _locked(lock):
        _single(lock)
        if not os.path.samestat(identity, store._checked(folder)):
            raise ValueError("项目目录已变更，请重新打开。")
        yield folder


def _replace(folder, path, record):
    tmp = folder / (uuid4().hex + ".writing")
    stream = tmp.open("xb")
    try:
        with stream:
            stream.write(store._encode(record))
            stream.flush()
            os.fsync(stream.fileno())
        # A reader on Windows can briefly keep the destination open.
        for delay in (0.01, 0.05, 0.15, 0.35, None):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def save(root, data, *, base, origin=None):
    """Publish only if the version on disk is exactly the one the user edited."""
    root = _folder(root)
    if base is not None:
        store._identifier(base)
    source = _origin(origin)
    clean = store._normalize(data)
    store._check_size(clean, None)
    with _writer(root) as folder:
        current = load(root)
        if (current["version"] if current else None) != base:
            raise StaleExperiment("其他窗口已保存新版本。请先保留本次编辑，刷新后再核对。")
        if current:
            previous = folder / (current["version"] + ".json")
            try:
                if _read(previous) != current:
                    raise ValueError("上一版本的历史与当前记录不一致，未覆盖任何内容。")
            except FileNotFoundError:
                _replace(folder, previous, current)
            if source is None:
                source = current["origin"]
        record = dict(
            schema=SCHEMA,
            version=uuid4().hex,
            parent=base,
            savedAt=datetime.now(UTC).isoformat(timespec="microseconds"),
            data=clean,
            origin=source,
        )
        _replace(folder, root / FILENAME, record)
        return record


def inherit(source, destination):
    """Carry the source revision into a derived result, never the edit history or lock."""
    current = load(source)
    if current is None:
        return None
    destination = _folder(destination)
    with _writer(destination) as folder:
        existing = load(destination)
        if existing is None:
            _replace(folder, destination / FILENAME, current)
        elif existing != current:
            raise StaleExperiment("目标分析项目已有其他实验记录，未覆盖。")
    return current


def attach(root, record, library_id, *, base=None):
    """Bind a local result to a selected library revision without editing that branch."""
    if not isinstance(record, dict) or not {"data", "version", "recordId"} <= record.keys():
        raise ValueError("缺少项目库记录。")
    origin = dict(libraryId=library_id, recordId=record["recordId"], version=record["version"])
    return save(root, record["data"], base=base, origin=origin)
