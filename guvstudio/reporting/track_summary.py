"""Across-time statistics for confirmed identities, without re-selecting any frame."""

import csv
import json
from dataclasses import dataclass
from math import isfinite, sqrt

from guvstudio.imaging.acquisition import _csv_cell
from guvstudio.measurement import region_signal
from guvstudio.reporting import fluorescence as fluor
from guvstudio.reporting.shape_report import METRICS, metrics

VERSION = 1
PAGE = "单球统计.html"
CHANNELS = "单球通道统计.csv"
SIZE_KEYS = ("实测等效直径", "实测截面积")
SIZE_COLUMNS = [name + suffix for name in SIZE_KEYS for suffix in ("均值", "样本标准差")]
REGION_COLUMNS = (10, 11, 0, 1, 5, 6)
CORE = (fluor.CORE_RAW, fluor.CORE_NET)
ZONES = tuple(region_signal.HEADERS[i] for i in REGION_COLUMNS) + (region_signal.DELTA,)
RULE = (
    "同一视野、同一 GUV 编号的入选且身份明确的观测，每帧等权。各指标分别计算有效帧数、"
    "算术均值、样本标准差（分母 n−1）。无有效值时均值留空，少于两帧时 SD 留空。"
    "各通道和取样区域独立统计，不合并断号，不填补缺测。"
)


@dataclass(slots=True)
class Moments:
    """Numerically stable sample moments for measured numbers or exported cells."""

    n: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, value):
        if value is None or value == "" or isinstance(value, bool):
            return
        value = float(value)
        if not isfinite(value):
            return
        self.n += 1
        delta = value - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (value - self.mean)

    def results(self):
        sd = sqrt(max(0.0, self.m2) / (self.n - 1)) if self.n > 1 else None
        return [self.n, self.mean if self.n else None, sd]


def _update(series, values):
    for stat, value in zip(series, values, strict=True):
        stat.add(value)


def _stats(series):
    return [v.results() for v in series]


class Track:
    __slots__ = "first", "last", "count", "size", "shape", "signals"

    def __init__(self, frame, shapes):
        self.first = frame
        self.last = None
        self.count = 0
        self.size = [Moments(), Moments()]
        self.shape = [Moments() for _ in METRICS] if shapes else []
        self.signals = {}

    def observe(self, frame, diameter, area, raw):
        if self.last is not None and frame <= self.last:
            raise ValueError("同一编号在同一帧只能统计一次，且须按原始帧排序。")
        self.last = frame
        self.count += 1
        if diameter is not None and area is not None:
            _update(self.size, (diameter, area))
        if self.shape:
            _update(self.shape, metrics(raw))

    def signal(self, channel, core, zones):
        # Read the already validated cells used for the detail CSV. Neither
        # saturation nor an absent background should turn into a zero.
        values = [core[0], core[3]]
        if zones:
            values.extend(zones[i] for i in REGION_COLUMNS)
            values.append(region_signal.paired_difference(zones))
        if channel not in self.signals:
            self.signals[channel] = [Moments() for _ in values]
        _update(self.signals[channel], values)


def _acquisition(field, channel):
    """Flag changes across the entire recorded field, not just one selected GUV."""
    from guvstudio.reporting.longitudinal import CONDITIONS, metadata

    first, changed, exposures = {}, set(), 0
    for frame in field["frames"]:
        record = metadata(frame, channel) or {}
        exposures += int(record.get("exposure_ms") is not None)
        for key in CONDITIONS:
            value = record.get(key)
            if value is not None and first.setdefault(key, value) != value:
                changed.add(key)
    return dict(changes=[key for key in CONDITIONS if key in changed], exposures=exposures)


class TrackReport:
    """One field at a time. No per-frame raw observations retained."""

    def __init__(self, stage, stack, *, regions, shapes=False, legacy=False, fixed=True):
        self.shapes = shapes
        self.legacy = legacy
        self.archives = []
        self.current = None
        self.light = [*CORE, *(ZONES if regions else ())]
        if not fixed:
            self.light = [k.replace("固定核心", "核心") for k in self.light]
        self.writer = csv.writer(
            stack.enter_context((stage / CHANNELS).open("x", encoding="utf-8-sig", newline=""))
        )
        self.writer.writerow([
            "视野编号", "源文件", "视野", "GUV编号", "首次入选原始帧", "末次入选原始帧",
            "入选身份明确帧数", "通道编号", "通道名", "信号类型", "强度单位",
            *(name + suffix for name in self.light for suffix in ("有效帧数", "均值", "样本标准差")),
        ])

    def start(self, field):
        self.current = field
        self.tracks = {}
        self.uncertain = 0

    def record(self, obj, frame, raw=None):
        if obj.provisional:
            self.uncertain += 1
            return None
        if obj.id not in self.tracks:
            self.tracks[obj.id] = Track(frame, self.shapes)
        current = self.tracks[obj.id]
        current.observe(frame, obj.diameter, obj.area, raw)
        return current

    def sizes(self, identity):
        if identity not in self.tracks:
            return [None] * len(SIZE_COLUMNS)
        return [v for item in _stats(self.tracks[identity].size) for v in item[1:]]

    def finish(self, check):
        f = self.current
        head = [f["key"], f.get("source", ""), f.get("label", "")]
        channels = f.get("channels") or []
        data = dict(
            key=head[0], source=head[1], name=head[2], unit=f["spatialUnit"],
            signalUnit=f.get("signalUnit", ""), primary=f.get("primary"),
            channels=[[c["id"] + 1, c["name"], c["id"] == f.get("brightfield")] for c in channels],
            acquisition=[_acquisition(f, c["id"]) for c in channels],
            uncertain=self.uncertain, frames=len(f["frames"]), rows=[],
        )
        for i, (key, t) in enumerate(self.tracks.items()):
            if i % 512 == 0:
                check()
            info = [key, t.first, t.last, t.count]
            readings = []
            for channel in channels:
                cid = channel["id"]
                values = _stats(t.signals[cid])
                if len(values) != len(self.light):
                    raise ValueError("单球统计与正式通道列不一致。")
                readings.append(values)
                row = [
                    *head, *info, cid + 1, channel["name"],
                    "明场灰度" if cid == f.get("brightfield") else "荧光",
                    data["signalUnit"], *(v for cells in values for v in cells),
                ]
                self.writer.writerow(_csv_cell(v) for v in row)
            data["rows"].append([*info, _stats(t.size + t.shape), readings])
        self.archives.append(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        self.tracks.clear()
        self.current = None

    def publish(self, stage):
        from guvstudio.reporting.track_page import TEMPLATE

        from guvstudio.reporting.longitudinal import CONDITIONS

        spec = dict(
            conditions=CONDITIONS,
            version=VERSION, light=self.light, legacy=self.legacy,
            sizes=[*SIZE_KEYS, *(METRICS if self.shapes else ())],
            sizeFile="逐球轨迹简表.csv" if self.legacy else "按编号轨迹.csv",
            lightFile=CHANNELS,
        )
        start, end = TEMPLATE.split("__TRACK_PAYLOAD__")
        with (stage / PAGE).open("x", encoding="utf8") as f:
            f.write(start)
            f.write(json.dumps(spec, ensure_ascii=False).replace("<", r"\u003c"))
            f.write(",fields=[")
            for i, field in enumerate(self.archives):
                if i:
                    f.write(",")
                f.write(field.replace("<", r"\u003c"))
            f.write("]")
            f.write(end)
        self.archives.clear()
