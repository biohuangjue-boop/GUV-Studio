"""Reader for planar, non-mosaic Zeiss CZI subblocks."""

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import zstandard


class CziError(ValueError):
    pass


MISSING_SCALE = "文件未记录完整标定"
INVALID_SCALE = "像素大小或单位无效"


def pixel_calibration(x, y, x_factor=1.0, y_factor=1.0):
    """Convert both recorded axes to µm/px, preserving the 1% square-pixel tolerance."""
    if x is None or y is None:
        return None, MISSING_SCALE
    try:
        sx, sy = float(x) * x_factor, float(y) * y_factor
    except (TypeError, ValueError, OverflowError):
        return None, INVALID_SCALE
    if not (np.isfinite(sx) and np.isfinite(sy) and sx > 0 and sy > 0):
        return None, INVALID_SCALE
    if not np.isclose(sx, sy, rtol=0.01, atol=0):
        return None, "X/Y 像素大小不同"
    return sx, ""


@dataclass(frozen=True)
class Plane:
    offset: int
    dimensions: int
    width: int
    height: int
    pixel_type: int
    compression: int
    x: int = 0
    y: int = 0

    @property
    def geometry(self):
        return self.width, self.height, self.x, self.y


def unpack(file, schema):
    data = file.read(struct.calcsize(schema))
    if len(data) != struct.calcsize(schema):
        raise CziError("CZI 文件意外结束")
    return struct.unpack(schema, data)


def xml_metadata(file, position):
    if not position:
        raise CziError("CZI 缺少图像元数据")
    file.seek(position + 32)
    (length,) = unpack(file, "<i")
    if not 0 < length < 64 * 1024 * 1024:
        raise CziError("CZI 元数据长度异常")
    file.seek(position + 288)
    return ET.fromstring(file.read(length))


class Dataset:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.entries = {}
        self.duplicates = set()
        with self.path.open("rb") as file:
            if not file.read(16).startswith(b"ZISRAWFILE"):
                raise CziError("文件头不是 Zeiss CZI")
            file.seek(80)
            part, directory, metadata, updating, attachments = unpack(file, "<iqqiq")
            if part or not directory or updating:
                raise CziError("请使用采集完成的独立 CZI 文件")
            xml = xml_metadata(file, metadata)
            sx = xml.findtext(".//Scaling/Items/Distance[@Id='X']/Value")
            sy = xml.findtext(".//Scaling/Items/Distance[@Id='Y']/Value")
            self.pixel_um, self.calibration_note = pixel_calibration(sx, sy, 1e6, 1e6)
            self.names = {
                int(node.attrib["Index"]): node.attrib.get("Name")
                for node in xml.findall(".//Information/Image/Dimensions/S/Scenes/Scene")
                if "Index" in node.attrib
            }
            channels = xml.findall(".//Information/Image/Dimensions/Channels/Channel")
            self.channel_names = {}
            for i, node in enumerate(channels):
                label = node.attrib.get("Name") or node.findtext("Fluor") or f"通道 {i + 1}"
                self.channel_names[i] = label
            file.seek(directory + 32)
            (n,) = unpack(file, "<i")
            if not 0 < n <= 2_000_000:
                raise CziError("CZI 子块目录长度异常")
            file.seek(directory + 160)
            for _ in range(n):
                header = file.read(32)
                if len(header) != 32 or header[:2] != b"DV":
                    raise CziError("不支持此 CZI 子块目录格式")
                pixel, offset, file_part, compression = struct.unpack_from("<iqii", header, 2)
                (ndim,) = struct.unpack_from("<i", header, 28)
                if not 2 <= ndim <= 32:
                    raise CziError("CZI 维度条目异常")
                dimensions = {}
                for _ in range(ndim):
                    code, start, count, _, stored = unpack(file, "<4siifi")
                    dimensions[code.rstrip(b"\0").decode("ascii")] = start, count, stored or count
                x, y = dimensions["X"], dimensions["Y"]
                if x[1] != x[2] or y[1] != y[2]:
                    continue
                if file_part:
                    raise CziError("此文件引用了分卷 CZI 子块")
                key = tuple(dimensions.get(d, (0, 1, 1))[0] for d in "SZTC")
                if key in self.entries:
                    self.duplicates.add(key)
                self.entries[key] = Plane(offset, ndim, x[2], y[2], pixel, compression, x[0], y[0])
            self.seconds = self.read_timestamps(file, attachments)
        if not self.entries:
            raise CziError("找不到全分辨率图像")
        self.scenes = sorted({s for s, _, _, _ in self.entries})
        self.z = sorted({z for _, z, _, _ in self.entries})
        self.channels = sorted({c for _, _, _, c in self.entries})
        for c in self.channels:
            self.channel_names.setdefault(c, f"通道 {c + 1}")

    @staticmethod
    def read_timestamps(file, offset):
        if not offset:
            return ()
        file.seek(offset + 32)
        (count,) = unpack(file, "<i")
        if not 0 <= count <= 10000:
            return ()
        file.seek(offset + 288)
        target = next(
            (e for e in (file.read(128) for _ in range(count)) if e[48:].rstrip(b"\0") == b"TimeStamps"), None
        )
        if not target:
            return ()
        (position,) = struct.unpack_from("<q", target, 12)
        file.seek(position + 292)
        (n,) = unpack(file, "<i")
        if not 0 < n <= 2_000_000:
            return ()
        return np.frombuffer(file.read(n * 8), "<f8").tolist()

    def scene_name(self, scene):
        return self.names.get(scene) or f"视野 {scene + 1}"

    def times(self, scene, z, channel):
        return sorted({t for s, level, t, c in self.entries if (s, level, c) == (scene, z, channel)})

    def check_plane(self, key):
        if key in self.duplicates:
            raise CziError("检测到拼图或同一 S/Z/T/C 的多个全分辨率区块。请先导出单视野 CZI。")
        if key not in self.entries:
            s, z, t, c = key
            raise CziError(f"{self.scene_name(s)}、Z={z}、T={t} 缺少 {self.channel_names.get(c, c)}")
        plane = self.entries[key]
        if plane.pixel_type not in (0, 1) or plane.compression not in (0, 5, 6):
            raise CziError(f"此文件的像素类型或压缩组合不受支持（{plane.pixel_type}/{plane.compression}）")
        if min(plane.width, plane.height) < 32 or max(plane.width, plane.height) > 8192:
            raise CziError("支持的原始图像边长为 32–8192 像素")
        return plane

    def plane(self, scene, z, time, channel):
        data = self.check_plane((scene, z, time, channel))
        with self.path.open("rb") as f:
            f.seek(data.offset)
            if not f.read(16).startswith(b"ZISRAWSUBBLOCK"):
                raise CziError("CZI 像素子块标记无效")
            f.seek(data.offset + 32)
            meta_len, _, n = unpack(f, "<iiq")
            f.seek(data.offset + 32 + max(256, 48 + 20 * data.dimensions) + meta_len)
            pixels = data.width * data.height
            size = pixels * (2 if data.pixel_type == 1 else 1)
            if not 0 < n <= size * 2 + 1024**2:
                raise CziError("CZI 像素子块长度异常")
            packet = f.read(n)
        unpacked = False
        if data.compression == 6:
            if packet[:2] != b"\x03\x01" or packet[2] not in (0, 1):
                raise CziError("此 CZI 使用当前未支持的 Zstd1 扩展头")
            unpacked = packet[2] == 1
            packet = packet[3:]
        if data.compression:
            packet = zstandard.ZstdDecompressor().decompress(packet, max_output_size=size)
        if len(packet) != size:
            raise CziError("解压后的像素字节数与元数据不一致")
        if unpacked and data.pixel_type == 1:
            vals = np.frombuffer(packet, "u1")
            image = vals[:pixels].astype("uint16") + (vals[pixels:].astype("uint16") << 8)
        else:
            image = np.frombuffer(packet, "<u2" if data.pixel_type == 1 else "u1")
        return image.reshape(data.height, data.width)
