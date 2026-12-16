"""Inspect files and build input records for desktop and agent workflows."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from guvstudio.core import models
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.media import IMAGE_EXTENSIONS, file_revision, is_single_picture, natural_path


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
    return primary, membrane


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

    @property
    def name(self):
        return f"图片序列 · {self.path.name}" if self.kind == "图片序列" else self.path.name

    def count(self, source):
        return self.frame_counts.get((source.z, source_io.tracking_channel(source)), 0)

    def detail(self, source):
        unit = f"{source.pixel_um:.5g} µm/px" if source.pixel_um else "尺寸单位 px"
        return f"{self.kind} · {len(self.scenes)} 个视野 · {len(self.channels)} 个通道 · {unit}"

    def tooltip(self, source):
        order = f"\n{self.files[0].name} → {self.files[-1].name}" if len(self.files) > 1 else ""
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


def inspect_source(path, frames, stopped=lambda: False):
    if not path.exists():
        raise ValueError("路径不存在")
    key = str(path) if not frames else "series-" + hashlib.sha256("\0".join(frames).encode()).hexdigest()
    data = source_io.dataset(str(path), frames)
    primary, membrane = guess(data)
    source = models.Source(str(path), primary, membrane, data.z[0], data.pixel_um, files=frames or None)
    scene = data.scenes[0]
    counts = {}
    # A CZI or TIFF stack may contain many Z slices. Scan its plane index once.
    if isinstance(data.entries, dict):
        for s, level, _, channel in data.entries:
            if s == scene:
                counts[level, channel] = counts.get((level, channel), 0) + 1
    else:
        counts = {(z, c): len(data.times(scene, z, c)) for z in data.z for c in data.channels}
    files = tuple(getattr(data, "files", ()))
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
        source_revision(path, files, stopped),
    )


def inspect_inputs(files, series=None, progress=lambda *a: None, stopped=lambda: False):
    """Group all single stills in each drop. Other datasets keep their input order."""
    errors, paths, pictures = [], [], set()
    incomplete = False

    def check():
        if stopped():
            raise models.Cancelled("已取消载入")

    unique = list(dict.fromkeys(Path(path) for path in files))
    for i, original in enumerate(unique):
        check()
        if i % 16 == 0:
            progress(i, len(unique), "检查文件")
        try:
            path = original.resolve()
            if not path.exists():
                raise ValueError("路径不存在")
            if series or len(unique) > 1 and is_single_picture(path):
                pictures.add(path)
            paths.append(path)
        except Exception as exc:
            incomplete |= bool(series or original.suffix.lower() in IMAGE_EXTENSIONS)
            errors.append(f"{original.name} · {exc}")
    if incomplete and pictures:
        # Skipping a corrupt frame would silently change the time points of all later frames.
        errors.append("图片序列未载入，以免跳帧。请修复文件后重新选择整组图片。")
        paths = [p for p in paths if p not in pictures]
        pictures.clear()
    inputs = [(p, ()) for p in paths]
    if pictures and (series or len(pictures) > 1):
        frames = tuple(str(p) for p in sorted(pictures, key=natural_path))
        first = next(path for path in paths if path in pictures)
        inputs = [
            (Path(frames[0]).parent, frames) if path == first else (path, ())
            for path in paths
            if path == first or path not in pictures
        ]
    records = []
    for i, (path, frames) in enumerate(inputs):
        check()
        progress(i, len(inputs), "读取数据 · " + path.name)
        try:
            records.append(inspect_source(path, frames, stopped))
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
