"""Size excursions and near-neighbour co-variation in selected GUV measurements."""

import csv
import math
from collections import Counter, defaultdict
from dataclasses import dataclass

FILE = "GUV大小事件.csv"
RULE = (
    "仅用连续原始帧中入选、身份明确且尺寸有效的实测。按起点直径计算变化率，"
    "同向变化合并至极值，跳过单帧突变后立即回落的疑点和大幅位置跳跃。"
    "连续邻近时两球均须达直径变化与持续帧数阈值。每球至少要有两个沿其变化方向的帧间变化，"
    "否则仅列为邻近变化待核，重合留空，不计为协同候选。可评估时分别将沿变化方向的各步变化量"
    "除以各自总量，逐步取两球较小的比例后相加为重合度，达到重合阈值才列为协同候选。"
    "间距按二维圆心距减两球半径和估算，允许最多小球直径20%的投影重叠。"
    "邻近和同步变化不能单独证明物质交换或因果关系。"
)
HEADERS = [
    "视野编号",
    "视野",
    "事件类型",
    "起始原始帧",
    "结束原始帧",
    "起始时间(min)",
    "结束时间(min)",
    "连续帧数",
    "长度单位",
]
for side in "AB":
    HEADERS.extend(
        [
            side + label
            for label in (
                "编号",
                "起始直径",
                "结束直径",
                "直径变化(%)",
                "起始截面积",
                "结束截面积",
                "截面积变化(%)",
            )
        ]
    )
HEADERS.extend(
    [
        "最小有符号边缘间距",
        "最大有符号边缘间距",
        "同步变化重合(%)",
        "直径阈值(%)",
        "邻近上限(%小球直径)",
        "最少连续帧数",
        "协同重合阈值(%)",
    ]
)


def settings(value):
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or not {"change", "gap"} <= value.keys()
        or value.keys() - {"change", "gap", "minFrames", "overlap"}
    ):
        raise ValueError("请检查 Event 检测设置")
    value = {"minFrames": 2, "overlap": 25, **value}
    for key, low, high in [("change", 1, 100), ("gap", 0, 100), ("minFrames", 2, 10000), ("overlap", 0, 100)]:
        n = value[key]
        if type(n) is not int or not low <= n <= high:
            raise ValueError(f"Event 参数 {key} 须为 {low}–{high} 的整数")
    return dict(value)


@dataclass(frozen=True)
class Point:
    frame: int
    minute: object
    d: float
    area: float
    x: float
    y: float


def excursions(points, limit):
    """Track successive extrema. A reversal must itself reach the threshold."""
    low = high = points[0]
    start = peak = None
    direction = 0
    for p in points[1:]:
        if not direction:
            if p.d - low.d >= limit * low.d - 1e-10:
                start, peak, direction = low, p, 1
            elif high.d - p.d >= limit * high.d - 1e-10:
                start, peak, direction = high, p, -1
            if p.d <= low.d:
                low = p
            if p.d >= high.d:
                high = p
        elif direction * (p.d - peak.d) > 0:
            peak = p
        elif direction * (peak.d - p.d) >= limit * peak.d - 1e-10:
            yield start.frame, peak.frame, direction
            start, peak, direction = peak, p, -direction
    if direction:
        yield start.frame, peak.frame, direction


def segments(track, limit):
    run = []
    for t, p in track.items():
        before, after = track.get(t - 1), track.get(t + 1)
        spike = (
            before
            and after
            and abs(p.d - before.d) >= limit * before.d - 1e-10
            and abs(after.d - before.d) <= 0.4 * limit * before.d
        )
        if run:
            prev = run[-1]
            if (
                spike
                or t != prev.frame + 1
                or math.hypot(p.x - prev.x, p.y - prev.y) > 0.8 * max(p.d, prev.d)
            ):
                yield from excursions(run, limit)
                run = []
        if not spike:
            run.append(p)
    if run:
        yield from excursions(run, limit)


def pair_event(a, b, start, end, gaps, tracks, limit, min_frames=2, min_overlap=0.25):
    if end - start + 1 < min_frames:
        return None
    progress = []
    for name, direction in (a, b):
        rows = tracks[name]
        delta = rows[end].d - rows[start].d
        if direction * delta < limit * rows[start].d - 1e-10:
            return None
        steps = [max(0, direction * (rows[t].d - rows[t - 1].d)) for t in range(start + 1, end + 1)]
        progress.append(steps)
    # Normalising a single step forces 100% when both tracks change once.
    # Keep the neighbouring pair for review, but never score or count it as synchrony.
    if any(sum(step > 1e-10 for step in steps) < 2 for steps in progress):
        direction = "一大一小" if a[1] != b[1] else "变大" if a[1] > 0 else "变小"
        return (start, end, f"邻近{direction}（待核）", a[0], b[0], min(gaps), max(gaps), None)
    for index, steps in enumerate(progress):
        total = sum(steps)
        progress[index] = [step / total for step in steps]
    overlap = sum(min(x, y) for x, y in zip(*progress))
    if overlap < min_overlap - 1e-10:
        return None
    kind = "一大一小" if a[1] != b[1] else "同步变大" if a[1] > 0 else "同步变小"
    return (start, end, kind, a[0], b[0], min(gaps), max(gaps), 100 * overlap)


def detect(tracks, config, check=lambda: None):
    config = settings(config)
    limit = config["change"] / 100
    gap = config["gap"] / 100
    events = []
    # Only compare tracks that actually changed, using an x-axis sweep per frame.
    active = defaultdict(list)
    for name, track in tracks.items():
        check()
        for start, end, direction in segments(track, limit):
            if end - start + 1 < config["minFrames"]:
                continue
            events.append((start, end, "变大" if direction > 0 else "变小", name, "", None, None, None))
            for t in range(start, end + 1):
                active[t].append((name, direction, start))
    contacts = defaultdict(list)
    for t, entries in active.items():
        check()
        entries.sort(key=lambda e: tracks[e[0]][t].x)
        largest = max(tracks[e[0]][t].d for e in entries)
        for i, a in enumerate(entries):
            p = tracks[a[0]][t]
            for j in range(i + 1, len(entries)):
                b = entries[j]
                q = tracks[b[0]][t]
                if q.x - p.x > (p.d + largest) / 2 + gap * p.d + 1e-10:
                    break
                if a[0] == b[0]:
                    continue
                small = min(p.d, q.d)
                distance = math.hypot(q.x - p.x, q.y - p.y) - (p.d + q.d) / 2
                if -0.2 * small - 1e-10 <= distance <= gap * small + 1e-10:
                    key = (a, b) if a[0] < b[0] else (b, a)
                    contacts[key].append((t, distance))
    for (a, b), samples in contacts.items():
        check()
        runs = []
        for t, distance in sorted(samples):
            if not runs or t != runs[-1][0] + len(runs[-1][1]):
                runs.append((t, []))
            runs[-1][1].append(distance)
        for start, gaps in runs:
            event = pair_event(
                a[:2],
                b[:2],
                start,
                start + len(gaps) - 1,
                gaps,
                tracks,
                limit,
                config["minFrames"],
                config["overlap"] / 100,
            )
            if event:
                events.append(event)
    return sorted(events, key=lambda e: (e[0], e[1], e[3], e[4]))


def row(field, event, tracks, config):
    start, end, kind, a, b, small, large, overlap = event

    def metrics(name):
        if not name:
            return [""] * 7
        p, q = tracks[name][start], tracks[name][end]
        return [name, p.d, q.d, 100 * (q.d / p.d - 1), p.area, q.area, 100 * (q.area / p.area - 1)]

    return [
        field["key"],
        field["label"],
        kind,
        start,
        end,
        tracks[a][start].minute,
        tracks[a][end].minute,
        end - start + 1,
        field["spatialUnit"],
        *metrics(a),
        *metrics(b),
        small,
        large,
        overlap,
        config["change"],
        config["gap"],
        config.get("minFrames", 2),
        config.get("overlap", 25),
    ]


def write_events(stage, fields, config, check):
    """Consume the exact confirmed measurements, keeping one field in memory."""
    from itertools import groupby

    counts = Counter()
    by_key = {f["key"]: f for f in fields}
    with (
        (stage / "入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as src,
        (stage / FILE).open("x", encoding="utf-8-sig", newline="") as out,
    ):
        writer = csv.writer(out)
        writer.writerow(HEADERS)
        for key, rows in groupby(csv.DictReader(src), lambda r: r["视野编号"]):
            field = by_key[key]
            scale = field["pixelScale"]
            tracks = defaultdict(dict)
            for i, r in enumerate(rows):
                if i % 1024 == 0:
                    check()
                if r["身份明确"] != "是" or not r["实测等效直径"] or not r["实测截面积"]:
                    continue
                t = int(r["原始帧"])
                tracks[r["GUV编号"]][t] = Point(
                    t,
                    r["时间(min)"],
                    float(r["实测等效直径"]),
                    float(r["实测截面积"]),
                    float(r["中心X(px)"]) * scale,
                    float(r["中心Y(px)"]) * scale,
                )
            for event in detect(tracks, config, check):
                counts[event[2]] += 1
                writer.writerow(row(field, event, tracks, config))
    return dict(counts)
