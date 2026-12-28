"""Planar image, sequence, TIFF stack and video inputs."""

import re
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
import tifffile
from PIL import Image

from guvstudio.imaging.czi import INVALID_SCALE, MISSING_SCALE, CziError, Dataset, Plane, pixel_calibration

TIFF_EXTENSIONS = {".tif", ".tiff", ".btf", ".tf8"}
IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".webp",
    ".gif",
    ".apng",
    ".pgm",
    ".ppm",
    ".pbm",
    ".jp2",
    *TIFF_EXTENSIONS,
}
VIDEO_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".avi",
    ".mkv",
    ".webm",
    ".mpg",
    ".mpeg",
    ".mpe",
    ".wmv",
    ".mts",
    ".m2ts",
    ".ts",
    ".3gp",
    ".ogv",
}
SUPPORTED_EXTENSIONS = {".czi", *IMAGE_EXTENSIONS, *VIDEO_EXTENSIONS}
LOSSY_TIFF_COMPRESSIONS = {"OJPEG", "JPEG", "JPEG_2000_LOSSY", "WEBP", "JPEGXL", "JPEGXL_DNG"}


def natural_path(path):
    parts = re.split(r"(\d+)", path.name.casefold())
    return tuple((int(part), len(part)) if index % 2 else part for index, part in enumerate(parts)), str(
        path
    ).casefold()


class _TiffInfo(NamedTuple):
    single: bool
    lossy: bool
    merged: bool
    pixel_um: float | None = None
    calibration_note: str = MISSING_SCALE


def _single_ome_pixels(tif):
    if not tif.is_ome or len(tif.pages) != 1:
        return None
    try:
        (image,) = xml_children(ET.fromstring(tif.ome_metadata), "Image")
        (pixels,) = xml_children(image, "Pixels")
        return pixels
    except (ValueError, TypeError, ET.ParseError):
        return None


def _packed_ome_rgb(tif, pixels=None):
    """Recognize a merged RGB export with one IFD and inconsistent OME SizeC.

    A few microscopes label a single RGB plane as uint24, while their OME
    header still lists the source channel count. Never infer raw channels,
    open another file or collapse a stack from this information.
    """
    if not tif.is_ome or len(tif.pages) != 1:
        return False
    page = tif.pages[0]
    if (
        page.axes != "YXS"
        or page.samplesperpixel != 3
        or page.bitspersample != 8
        or page.photometric.name != "RGB"
        or page.subifds
    ):
        return False
    if pixels is None:
        pixels = _single_ome_pixels(tif)
    if pixels is None:
        return False
    tags = pixels.attrib
    blocks = xml_children(pixels, "TiffData")
    return (
        tags.get("Type") == "uint24"
        and tags.get("SizeT") == tags.get("SizeZ") == "1"
        and tags.get("SizeX") == str(page.imagewidth)
        and tags.get("SizeY") == str(page.imagelength)
        and len(blocks) == 1
        and not len(blocks[0])
        and blocks[0].get("IFD", "0") == "0"
        and blocks[0].get("PlaneCount", "1") == "1"
    )


@lru_cache(maxsize=2048)
def _tiff_info(path, revision):
    """Cache immutable metadata only, never a decoder or pixel data."""
    with tifffile.TiffFile(path) as tif:
        if not len(tif.pages):
            return _TiffInfo(False, False, False)
        pixels = _single_ome_pixels(tif)
        merged = pixels is not None and _packed_ome_rgb(tif, pixels)
        single = merged or (len(tif.pages) == 1 and len(tif.series) == 1)
        first = tif.pages[0]
        scale = (
            _tiff_calibration(first, pixels, tif.imagej_metadata or {}) if single else (None, MISSING_SCALE)
        )
        return _TiffInfo(single, first.compression.name in LOSSY_TIFF_COMPRESSIONS, merged, *scale)


def is_single_picture(path):
    ext = path.suffix.lower()
    if not path.is_file() or ext not in IMAGE_EXTENSIONS:
        return False
    if ext in TIFF_EXTENSIONS:
        path = path.resolve()
        return _tiff_info(path, file_revision(path)).single
    if ext in (".gif", ".apng", ".webp", ".png"):
        with Image.open(path) as image:
            return getattr(image, "n_frames", 1) == 1
    return True


def samples_of(picture):
    if picture.ndim == 2:
        return ["灰度"]
    if picture.ndim == 3 and picture.shape[2] in (3, 4):
        return ["R", "G", "B"]
    raise CziError("图像必须为单通道灰度或 RGB/RGBA")


def plane_info(picture):
    if picture.dtype.kind != "u" or picture.dtype.itemsize not in (1, 2):
        raise CziError("当前分析支持 8 位或 16 位无符号像素")
    h, w = picture.shape[:2]
    if min(w, h) < 32 or max(w, h) > 8192:
        raise CziError("支持的原始图像边长为 32–8192 像素")
    return Plane(0, 0, w, h, int(picture.dtype.itemsize == 2), 0)


def frame_pixels(image, channel):
    # cv2 decodes its color planes as BGR or BGRA.
    values = image if image.ndim == 2 else image[:, :, 2 - channel]
    return np.ascontiguousarray(values)


class FrameEntries(Mapping):
    def __init__(self, count, channels, plane):
        self.count = count
        self.channels = channels
        self.plane = plane

    def __getitem__(self, key):
        scene, z, time, channel = key
        if scene == z == 0 and 0 <= time < self.count and channel in self.channels:
            return self.plane
        raise KeyError(key)

    def __iter__(self):
        return ((0, 0, t, c) for t in range(self.count) for c in self.channels)

    def __len__(self):
        return self.count * len(self.channels)


class Media:
    pixel_um = None
    calibration_note = MISSING_SCALE
    seconds = ()
    time_label = "图像时间戳"
    signal_unit = "像素值"
    signal_note = "读入图像编码的像素值。导出前的采集设置和预处理仍需确认。"
    relative = True
    scenes = (0,)
    z = (0,)

    def scene_name(self, scene):
        return f"视野 {scene + 1}"

    def times(self, scene, z, channel):
        if isinstance(self.entries, FrameEntries):
            return range(self.entries.count) if (scene, z, 0, channel) in self.entries else range(0)
        return sorted(t for s, level, t, c in self.entries if (s, level, c) == (scene, z, channel))

    def check_plane(self, key):
        if key not in self.entries:
            raise CziError(f"{self.path.name} 缺少所选时间、通道或 Z 层")
        return self.entries[key]

    def setup_frame_entries(self, first, count):
        labels = samples_of(first)
        self.channel_names = dict(enumerate(labels))
        self.channels = list(self.channel_names)
        plane = plane_info(first)
        self.entries = FrameEntries(count, self.channels, plane)

    def validate_frame(self, image):
        if plane_info(image) != self.entries[0, 0, 0, 0] or samples_of(image) != list(
            self.channel_names.values()
        ):
            raise CziError(f"{self.path.name} 的图像序列出现尺寸、位深或通道数变化")


def file_revision(path):
    """Distinguish files replaced or repaired in place without decoding pixels."""
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino


def read_picture(path):
    path = Path(path).resolve()
    return _decoded_picture(path, file_revision(path))


@lru_cache(maxsize=3)
def _decoded_picture(path, revision):
    ext = path.suffix.lower()
    if ext in TIFF_EXTENSIONS:
        if not _tiff_info(path, revision).single:
            raise CziError(f"{path.name} 包含多页。请作为独立 TIFF 堆栈打开。")
        with tifffile.TiffFile(path) as tif:
            if len(tif.pages) != 1:
                raise CziError(f"{path.name} 的页数在载入后发生变化，请重新导入。")
            page = tif.pages[0]
            if page.axes not in ("YX", "YXS", "SYX"):
                raise CziError(f"{path.name} 的 TIFF 页面轴不受支持")
            image = page.asarray()
            if page.axes == "SYX":
                image = np.moveaxis(image, 0, -1)
            return image if image.ndim == 2 else image[:, :, :3][:, :, ::-1].copy()
    if ext in (".gif", ".apng", ".webp", ".png"):
        with Image.open(path) as pil:
            if getattr(pil, "n_frames", 1) > 1:
                raise CziError(f"{path.name} 是动画。请作为独立文件打开。")
            if ext in (".gif", ".apng"):
                return np.asarray(pil.convert("RGB"))[:, :, ::-1].copy()
    image = cv2.imdecode(np.fromfile(path, dtype="uint8"), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise CziError(f"无法解码 {path.name}")
    if image.dtype == np.bool_:
        image = image.astype("uint8") * 255
    return image


read_picture.cache_clear = _decoded_picture.cache_clear
read_picture.cache_info = _decoded_picture.cache_info
read_picture.cache_parameters = _decoded_picture.cache_parameters


class ReaderCache:
    """Per-thread reader LRU. Individual sequence frames are checked at decode time."""

    def __init__(self, load, maxsize=5):
        self.load = load
        self.maxsize = maxsize
        self.items = OrderedDict()

    @staticmethod
    def revision(reader, files):
        # A directory enumerates its members. A user-supplied list has fixed
        # membership even when unrelated files are added to the same directory.
        if isinstance(reader, ImageSeries):
            return (None if files else file_revision(reader.path), file_revision(reader.files[0]))
        return file_revision(reader.path)

    def __call__(self, path, files):
        key = path, files
        cached = self.items.get(key)
        if cached:
            reader, version = cached
            try:
                unchanged = self.revision(reader, files) == version
            except FileNotFoundError:
                unchanged = False
            if unchanged:
                self.items.move_to_end(key)
                return reader
            del self.items[key]
        reader = self.load(path, files)
        self.items[key] = reader, self.revision(reader, files)
        if len(self.items) > self.maxsize:
            self.items.popitem(last=False)
        return reader

    def cache_clear(self):
        self.items.clear()


class ImageSeries(Media):
    kind = "图片序列"

    def __init__(self, path, files=()):
        self.path = path
        if files:
            # Intake has already sorted the sequence or the user has reordered it.
            # Keep this exact order when reopening projects and in worker processes.
            chosen = list(dict.fromkeys(Path(file).resolve() for file in files))
            for file in chosen:
                if not is_single_picture(file):
                    raise CziError(f"{file.name} 无法作为单张图片加入序列")
        elif path.is_dir():
            chosen = {file.resolve() for file in path.iterdir() if is_single_picture(file)}
        else:
            chosen = {path.resolve()}
        self.files = chosen if files else sorted(chosen, key=natural_path)
        if not self.files:
            raise CziError("没有找到支持的图片")
        preview = read_picture(self.files[0])
        self.setup_frame_entries(preview, len(self.files))
        if len(self.files) == 1:
            self.kind = "单张图片"
        self.refresh_metadata()

    def refresh_metadata(self):
        """Check every member at import. Frame-by-frame decoding still uses the cached reader."""
        lossy = merged = False
        scales = []
        for f in self.files:
            if f.suffix.lower() in TIFF_EXTENSIONS:
                info = _tiff_info(f, file_revision(f))
                merged |= info.merged
                lossy |= info.lossy
                scales.append((info.pixel_um, info.calibration_note))
            else:
                lossy |= may_have_lossy_pixels(f)
                scales.append((None, MISSING_SCALE))
        self.pixel_um, self.calibration_note = _common_calibration(scales)
        self.relative, self.signal_unit, self.signal_note = (
            Media.relative,
            Media.signal_unit,
            Media.signal_note,
        )
        if lossy:
            self.relative = False
            self.signal_unit = "解码像素值"
            self.signal_note = "序列含可能经过有损编码或调色的图像，记录解码像素值。"
        if merged:
            self.signal_note = (self.signal_note if lossy else "") + (
                "序列含合并的 8 位 RGB 图。各颜色按导出像素值测量，无法由此还原采集器原始强度。"
            )

    def plane(self, scene, z, time, channel):
        self.check_plane((scene, z, time, channel))
        path = self.files[time]
        try:
            picture = read_picture(path)
            self.validate_frame(picture)
        except (ValueError, OSError) as exc:
            raise CziError(f"第 {time + 1} 帧（{path.name}）· {exc}") from exc
        return frame_pixels(picture, channel)


def may_have_lossy_pixels(path):
    ext = path.suffix.lower()
    if ext in TIFF_EXTENSIONS:
        return _tiff_info(path, file_revision(path)).lossy
    return ext in (".jpg", ".jpeg", ".gif", ".webp", ".jp2")


class Animation(Media):
    kind = "动画"
    signal_unit = "解码像素值"
    signal_note = "动画转换为 8 位 RGB 显示像素。"
    relative = False
    time_label = "动画帧时长"

    def __init__(self, path):
        self.path = path
        with Image.open(path) as im:
            self.skip_default = 1 if im.info.get("default_image") else 0
            im.seek(self.skip_default)
            first = np.asarray(im.convert("RGB"))
            starts = []
            elapsed = 0.0
            known = True
            for i in range(self.skip_default, im.n_frames):
                im.seek(i)
                starts.append(elapsed)
                delay = im.info.get("duration", 0) / 1000
                known &= delay > 0
                elapsed += delay
        self.seconds = starts if known else ()
        self.setup_frame_entries(first, len(starts))

    @lru_cache(maxsize=3)
    def image(self, time):
        with Image.open(self.path) as im:
            im.seek(time + self.skip_default)
            return np.asarray(im.convert("RGB"))[:, :, ::-1].copy()

    def plane(self, scene, z, time, channel):
        self.check_plane((scene, z, time, channel))
        image = self.image(time)
        self.validate_frame(image)
        return frame_pixels(image, channel)


class Video(Media):
    kind = "视频"
    signal_unit = "8 位解码像素值"
    signal_note = "视频解码为 8 位 RGB。压缩、伽马和图像合成会改变像素值。"
    relative = False
    time_label = "视频标称 FPS（估算）"

    def __init__(self, path):
        self.path = path
        self.capture = cv2.VideoCapture(str(path))
        if not self.capture.isOpened():
            raise CziError("视频无法打开。请检查文件完整性和编码格式。")
        count = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not 1 <= count <= 2_000_000:
            raise CziError("视频帧数无法确定，或超过支持范围")
        fps = float(self.capture.get(cv2.CAP_PROP_FPS))
        self.seconds = np.arange(count, dtype=float) / fps if np.isfinite(fps) and fps > 0 else ()
        self.index = 0
        self.position = -1
        first = self.image(0)
        self.setup_frame_entries(first, count)

    def image(self, time):
        if self.position == time:
            return self.picture
        if self.index != time and not self.capture.set(cv2.CAP_PROP_POS_FRAMES, time):
            raise CziError(f"视频无法定位到第 {time + 1} 帧")
        ok, decoded = self.capture.read()
        if not ok:
            raise CziError(f"视频第 {time + 1} 帧无法解码")
        self.index = time + 1
        self.position = time
        self.picture = decoded
        return decoded

    def plane(self, scene, z, time, channel):
        self.check_plane((scene, z, time, channel))
        picture = self.image(time)
        self.validate_frame(picture)
        return frame_pixels(picture, channel)


def xml_children(node, name):
    return [child for child in node if child.tag.rsplit("}", 1)[-1] == name]


MICROMETERS = {"µm": 1.0, "μm": 1.0, "um": 1.0, "nm": 0.001, "mm": 1000.0, "m": 1e6}
SECONDS = {"s": 1.0, "sec": 1.0, "ms": 0.001, "µs": 1e-6, "μs": 1e-6, "min": 60.0, "h": 3600.0}


def _tiff_calibration(page, pixels, ij):
    """Trust OME/ImageJ length units, never print resolution alone."""
    if pixels is not None:
        # A resized export may retain the original plane's OME dimensions.
        if any(
            pixels.get(k, str(v)) != str(v)
            for k, v in (("SizeX", page.imagewidth), ("SizeY", page.imagelength))
        ):
            return None, "文件标注尺寸与图片不符"
        return pixel_calibration(
            pixels.get("PhysicalSizeX"),
            pixels.get("PhysicalSizeY"),
            MICROMETERS.get(pixels.get("PhysicalSizeXUnit", "µm")),
            MICROMETERS.get(pixels.get("PhysicalSizeYUnit", "µm")),
        )
    if not ij.get("unit") or any(axis + "Resolution" not in page.tags for axis in "XY"):
        return None, MISSING_SCALE
    factor = MICROMETERS.get(ij["unit"])
    if factor is None:
        return None, INVALID_SCALE
    try:
        x, y = (page.tags[axis + "Resolution"].value for axis in "XY")
        return pixel_calibration(factor * x[1] / x[0], factor * y[1] / y[0])
    except (ValueError, TypeError, IndexError, ZeroDivisionError):
        return None, INVALID_SCALE


def imagej_size(page, metadata):
    return _tiff_calibration(page, None, metadata)[0]


def _common_calibration(scales, *, scenes=False):
    """Allow rounding in metadata, but never extrapolate across missing or different fields."""
    valid = [scale for scale, _ in scales if scale is not None]
    if valid and max(valid) - min(valid) > 1e-6 * min(valid):
        return None, "各视野像素大小不一致" if scenes else "各帧像素大小不一致"
    if len(valid) != len(scales):
        for scale, note in scales:
            if scale is None and note != MISSING_SCALE:
                return None, note
        if valid:
            return None, "部分视野缺少标定" if scenes else "部分图片缺少标定"
        return None, MISSING_SCALE
    return valid[0], ""


def tiff_times(pixels, ij, count):
    if pixels is not None:
        # Prefer recorded plane times when each frame has a first plane timestamp.
        starts = {}
        for plane in xml_children(pixels, "Plane"):
            factor = SECONDS.get(plane.get("DeltaTUnit", "s"))
            if factor is None or "DeltaT" not in plane.attrib:
                continue
            index = int(plane.attrib["TheT"])
            stamp = float(plane.attrib["DeltaT"]) * factor
            starts[index] = min(starts.get(index, stamp), stamp)
        if all(t in starts for t in range(count)):
            return [starts[t] for t in range(count)]
        if pixels.get("TimeIncrement"):
            factor = SECONDS.get(pixels.get("TimeIncrementUnit", "s"))
            if factor:
                return np.arange(count) * float(pixels.get("TimeIncrement")) * factor
    if ij.get("finterval") and (factor := SECONDS.get(ij.get("tunit", "s"))):
        return np.arange(count) * float(ij["finterval"]) * factor
    return ()


class TiffStack(Media):
    kind = "TIFF / OME-TIFF"
    time_label = "OME-TIFF / ImageJ 时间"

    def __init__(self, path):
        self.path = path
        self.reader = tifffile.TiffFile(path)
        self.entries = {}
        self.locations = {}
        self.labels = {}
        layouts = []
        spacings = []
        self.seconds_by_scene = {}
        ome = ET.fromstring(self.reader.ome_metadata) if self.reader.ome_metadata else None
        metadata = xml_children(ome, "Image") if ome is not None else []
        ij = self.reader.imagej_metadata or {}
        for s, series in enumerate(self.reader.series):
            first = series.keyframe
            axes = series.axes
            if first.is_reduced:
                continue
            if first.compression.name in LOSSY_TIFF_COMPRESSIONS:
                self.relative = False
                self.signal_unit = "解码像素值"
                self.signal_note = "TIFF 使用可能有损的压缩格式，记录解码像素值。"
            if len(set(axes)) != len(axes) or not {"X", "Y"} <= set(axes):
                raise CziError(f"不支持 TIFF 的 {axes} 轴布局")
            if np.dtype(series.dtype).kind != "u" or np.dtype(series.dtype).itemsize not in (1, 2):
                raise CziError("TIFF 需要 8 位或 16 位无符号像素")
            dims = dict(zip(axes, series.shape))
            unmapped = [a for a in axes if a not in "TCZYXS" and dims[a] > 1]
            time_axis = "T"
            if unmapped:
                if len(unmapped) != 1 or unmapped[0] not in "IQ" or "T" in axes:
                    raise CziError(f"无法解释 TIFF 的 {axes} 轴。请导出明确标注 T/C/Z 的 OME-TIFF。")
                time_axis = unmapped[0]
            inner = first.axes
            if inner not in ("YX", "YXS", "SYX") or not set(inner) <= set(axes):
                raise CziError(f"不支持 TIFF 的 {inner} 单页轴布局")
            outer = [a for a in axes if a not in inner]
            if int(np.prod([dims[a] for a in outer], dtype=np.int64)) != len(series.pages):
                raise CziError("TIFF 页数与轴信息不一致")
            nt, nz, nc, ns = (dims.get(a, 1) for a in (time_axis, "Z", "C", "S"))
            if ns not in (1, 3, 4) or ("S" in dims and "S" not in inner):
                raise CziError("TIFF 每像素样本布局不受支持")
            meta = metadata[s] if s < len(metadata) else None
            pixels = xml_children(meta, "Pixels")[0] if meta is not None else None
            self.labels[s] = meta.get("Name") if meta is not None else series.name
            raw_names = xml_children(pixels, "Channel") if pixels is not None else []
            names = [
                (raw_names[c].get("Name") or f"C{c + 1}") if c < len(raw_names) else f"C{c + 1}"
                for c in range(nc)
            ]
            if ns != 1:
                names = [f"{n} · {rgb}" if nc > 1 else rgb for n in names for rgb in ("R", "G", "B")]
            layouts.append(names)
            spacings.append(_tiff_calibration(first, pixels, ij))
            self.seconds_by_scene[s] = tiff_times(pixels, ij, nt)
            info = Plane(0, 0, dims["X"], dims["Y"], int(np.dtype(series.dtype).itemsize == 2), 0)
            if min(info.width, info.height) < 32 or max(info.width, info.height) > 8192:
                raise CziError("支持的原始图像边长为 32–8192 像素")
            for t in range(nt):
                for z in range(nz):
                    for c in range(nc):
                        location = {time_axis: t, "Z": z, "C": c}
                        page = (
                            int(
                                np.ravel_multi_index(
                                    tuple(location.get(a, 0) for a in outer), tuple(dims[a] for a in outer)
                                )
                            )
                            if outer
                            else 0
                        )
                        if series.pages[page] is None:
                            continue
                        for sample in range(1 if ns == 1 else 3):
                            key = s, z, t, c * (1 if ns == 1 else 3) + sample
                            self.entries[key] = info
                            self.locations[key] = page, sample, inner
        if not self.entries:
            raise CziError("TIFF 中找不到可分析的完整分辨率图像")
        if any(names != layouts[0] for names in layouts[1:]):
            raise CziError("同一 TIFF 的多个视野通道布局不同。请拆分后导入。")
        self.channel_names = dict(enumerate(layouts[0]))
        self.channels = list(self.channel_names)
        self.scenes = sorted({s for s, _, _, _ in self.entries})
        self.z = sorted({z for _, z, _, _ in self.entries})
        self.pixel_um, self.calibration_note = _common_calibration(spacings, scenes=True)

    def scene_name(self, scene):
        return self.labels[scene] or super().scene_name(scene)

    @lru_cache(maxsize=3)
    def page(self, scene, page):
        try:
            return self.reader.series[scene].pages[page].asarray()
        except (ValueError, NotImplementedError) as exc:
            raise CziError(
                f"无法读取 TIFF 页面的压缩格式。可导出无压缩或 Deflate TIFF 后重试。\n{exc}"
            ) from exc

    def plane(self, scene, z, time, channel):
        key = scene, z, time, channel
        info = self.check_plane(key)
        page, sample, axes = self.locations[key]
        raw = self.page(scene, page)
        if axes == "SYX":
            raw = raw[sample]
        elif axes == "YXS":
            raw = raw[:, :, sample]
        if raw.shape != (info.height, info.width):
            raise CziError("解码后的 TIFF 页面尺寸与元数据不符")
        return np.ascontiguousarray(raw)


def load_dataset(path, files=()):
    path = Path(path).resolve()
    ext = path.suffix.lower()
    if files or path.is_dir():
        return ImageSeries(path, files)
    if ext == ".czi":
        return Dataset(path)
    if ext in TIFF_EXTENSIONS:
        if _tiff_info(path, file_revision(path)).merged:
            return ImageSeries(path)
        return TiffStack(path)
    if ext in VIDEO_EXTENSIONS:
        return Video(path)
    if ext in (".gif", ".webp", ".png", ".apng"):
        with Image.open(path) as image:
            if getattr(image, "n_frames", 1) > 1:
                return Animation(path)
    if ext in IMAGE_EXTENSIONS:
        return ImageSeries(path)
    raise CziError(f"不支持 {path.suffix or '此文件'} 格式")
