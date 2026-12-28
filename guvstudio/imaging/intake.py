"""Inspect files and build input records for desktop and agent workflows."""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from guvstudio.core import models
from guvstudio.imaging import brightfield
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.media import (
    IMAGE_EXTENSIONS,
    ImageSeries,
    file_revision,
    is_single_picture,
    natural_path,
)

UNKNOWN_ORDER = "未识别帧号，按文件名排序"


def source_display_name(path, files=()):
    """Disambiguate different acquisitions imported from the same directory."""
    if not files:
        return Path(path).name
    first = Path(files[0]).name
    return first if len(files) == 1 else f"{Path(path).name} · {first}"


def guess(data):
    labels = {i: name.lower() for i, name in data.channel_names.items()}
    primary = next((i for i in data.channels if "gfp" in labels[i] or labels[i] == "g"), data.channels[0])
    membrane = next(
        (
            i
            for i in data.channels
            if i != primary and any(x in labels[i] for x in ("647", "far red", "membrane"))
        ),
        None,
    )
    bf = brightfield.identify(data)
    return brightfield.primary_for(data.channels, primary, bf, membrane), None if membrane == bf else membrane


@dataclass(frozen=True)
class SourceInfo:
    key: str
    source: models.Source
    path: Path
    kind: str
    scenes: tuple
    channels: tuple
    channel_names: dict
    z: tuple
    files: tuple
    signal_unit: str
    frame_counts: dict
    revision: bytes
    calibration_note: str = ""
    sequence_note: str = ""

    @property
    def name(self):
        return source_display_name(self.path, self.files)

    @property
    def needs_order_confirmation(self):
        return self.sequence_note == UNKNOWN_ORDER

    def count(self, source):
        return self.frame_counts.get((source.z, source_io.tracking_channel(source)), 0)

    def detail(self, source):
        if len(self.files) > 1:
            files = source.files or self.files
            original = self.source.files or self.files
            if files == original:
                label = "自然升序"
            elif tuple(reversed(original)) == files:
                label = "自然降序"
            else:
                label = "自定义顺序"
            order = f"{label} · {Path(files[0]).name} → {Path(files[-1]).name}"
            note = "未识别帧号" if self.needs_order_confirmation else self.sequence_note
            return f"{order} · {note}" if note else order
        if self.sequence_note:
            return self.sequence_note
        return f"{self.kind} · {len(self.scenes)} 个视野 · {len(self.channels)} 个通道"

    def tooltip(self, source):
        order = ""
        if len(self.files) > 1:
            files = source.files or self.files
            lines = [f"{n} · {Path(p).name}" for n, p in enumerate(files[:8], 1)]
            if len(files) > 8:
                lines.append(f"… {len(files)} · {Path(files[-1]).name}")
            order = "\n" + "\n".join(lines)
        return f"{self.path}{order}\nZ 层 {source.z} · 强度单位 {self.signal_unit}"


def source_revision(path, files, stopped):
    """Stamp sequence membership and file metadata once, outside the Tk thread."""
    stamp = hashlib.sha256()
    for i, image in enumerate(files or (path,)):
        if i % 64 == 0 and stopped():
            raise models.Cancelled("已取消载入")
        stamp.update(str(image).encode())
        stamp.update(repr(file_revision(image)).encode())
    return stamp.digest()


def inspect_source(path, frames, stopped=lambda: False, sequence_note=""):
    if not path.exists():
        raise ValueError("路径不存在")
    key = str(path) if not frames else "series-" + hashlib.sha256("\0".join(frames).encode()).hexdigest()
    data = source_io.dataset(str(path), frames)
    files = tuple(getattr(data, "files", ()))
    revision = source_revision(path, files, stopped)
    if isinstance(data, ImageSeries):
        # ReaderCache intentionally avoids re-statting an entire series per frame.
        # Reimport still needs to detect changes after the first member.
        if getattr(data, "intake_revision", revision) != revision:
            data.refresh_metadata()
        data.intake_revision = revision
    primary, membrane = guess(data)
    source = models.Source(
        str(path), primary, membrane, data.z[0], data.pixel_um,
        files=frames or None, brightfield=brightfield.identify(data),
    )
    scene = data.scenes[0]
    counts = {}
    # A CZI or TIFF stack may contain many Z slices. Scan its plane index once.
    if isinstance(data.entries, dict):
        for s, level, _, channel in data.entries:
            if s == scene:
                counts[level, channel] = counts.get((level, channel), 0) + 1
    else:
        counts = {(z, c): len(data.times(scene, z, c)) for z in data.z for c in data.channels}
    return SourceInfo(
        key,
        source,
        path,
        getattr(data, "kind", "CZI"),
        tuple(data.scenes),
        tuple(data.channels),
        dict(data.channel_names),
        tuple(data.z),
        files,
        source_io.signal_unit(data),
        counts,
        revision,
        getattr(data, "calibration_note", ""),
        sequence_note,
    )


_TIME = re.compile(r"(?:^|[-_. ])(?:time|frame|t)[-_. ]*$")
_OTHER_AXIS = re.compile(
    r"(?:^|[-_. ])(?:ch(?:annel)?|c|z|well|pos(?:ition)?|fov|site|scene|project|plate|sample)[-_. ]*$"
)


def _series_groups(paths, explicit):
    """Within a directory, vary only the time index. Never interleave sites/channels."""
    families = defaultdict(list)
    for path in paths:
        parts = re.split(r"(\d+)", path.name.casefold())
        numbers = tuple(int(num) for num in parts[1::2])
        # Non-numbered images retain the traditional name order, with a desktop confirmation.
        family = tuple(parts[::2]) if numbers and not explicit else ()
        families[family].append((path, numbers))
    for family, members in families.items():
        if not family:
            note = "" if explicit or len(members) == 1 else UNKNOWN_ORDER
            yield [p for p, _ in members], note
            continue
        varying = [i for i in range(len(family) - 1) if len({nums[i] for _, nums in members}) > 1]
        marked = [i for i, label in enumerate(family[:-1]) if _TIME.search(label)]
        axes = [i for i in varying if not _OTHER_AXIS.search(family[i])]
        time = (marked or axes or [None])[-1]
        groups = defaultdict(list)
        for p, nums in members:
            key = tuple(n for i, n in enumerate(nums) if i != time)
            groups[key].append((p, nums[time] if time is not None else 0))
        for group in groups.values():
            indexes = sorted(n for _, n in group)
            if len(set(indexes)) < len(group):
                for p, _ in group:
                    yield [p], "帧号重复，已按单张载入"
                continue
            missing = any(b != a + 1 for a, b in zip(indexes, indexes[1:]))
            yield [p for p, _ in group], "编号不连续，按现有图片顺序计帧" if missing else ""


def inspect_inputs(files, series=None, progress=lambda *a: None, stopped=lambda: False):
    """Keep stacks separate and freeze the membership of each independent time series."""
    errors, paths, pictures = [], {}, defaultdict(list)
    incomplete = set()

    def check():
        if stopped():
            raise models.Cancelled("已取消载入")

    def add(original, folder=False):
        check()
        try:
            path = original.resolve()
            if path in paths:
                return
            if not path.exists():
                raise ValueError("路径不存在")
            if path.is_dir():
                if folder:
                    return
                before = len(paths)
                for child in sorted(path.iterdir(), key=natural_path):
                    if child.suffix.lower() in IMAGE_EXTENSIONS and child.is_file():
                        add(child, folder=True)
                if before == len(paths) and path not in pictures and path not in incomplete:
                    raise ValueError("没有找到支持的单帧图片")
                return
            if is_single_picture(path):
                if series is not False:
                    pictures[path.parent].append(path)
            elif folder:
                return
            elif series:
                raise ValueError("无法作为单张图片加入序列")
            paths[path] = (path, (), "")
        except models.Cancelled:
            raise
        except Exception as exc:
            if series or original.suffix.lower() in IMAGE_EXTENSIONS:
                incomplete.add(original.parent.resolve())
            errors.append(f"{original.name} · {exc}")

    unique = list(dict.fromkeys(Path(path) for path in files))
    for i, original in enumerate(unique):
        if i % 16 == 0:
            progress(i, len(unique), "检查文件")
        add(original)
    for parent, siblings in pictures.items():
        check()
        if parent in incomplete:
            # Never skip a broken frame or drop unrelated directories.
            errors.append(f"{parent.name} · 图片序列未载入，以免跳帧。请修复后重新添加。")
            for p in siblings:
                del paths[p]
            continue
        for group, note in _series_groups(siblings, series):
            if len(group) == 1 and not series:
                paths[group[0]] = (group[0], (), note)
                continue
            frames = tuple(str(p) for p in sorted(group, key=natural_path))
            paths[group[0]] = (parent, frames, note)
            for p in group[1:]:
                del paths[p]
    inputs = list(paths.values())
    records = []
    for i, (path, frames, note) in enumerate(inputs):
        check()
        progress(i, len(inputs), "读取数据 · " + path.name)
        try:
            records.append(inspect_source(path, frames, stopped, note))
        except models.Cancelled:
            raise
        except Exception as exc:
            errors.append(f"{path.name} · {exc}")
    check()
    return records, errors


def dropped_project(files):
    """Recognize a project separately from an ordinary image folder."""
    if len(files) != 1:
        return None
    from guvstudio.project.manifest import STUDY, project_location

    root, is_report = project_location(files[0])
    if (root / STUDY).is_file():
        return root / "正式统计" if is_report else root
    return None
