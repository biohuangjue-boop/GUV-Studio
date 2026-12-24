"""Shape tables share the same indexed observations as the review and confirmation."""

import csv
from collections import defaultdict
from contextlib import ExitStack
from statistics import fmean, median, stdev

from guvstudio.imaging.acquisition import _csv_cell
from guvstudio.measurement.morphology import NAMES, values

BASE = ("视野编号", "视野")
METRICS = ("实测轮廓面积", *NAMES)
STAT = ("有效数", "均值", "中位数", "样本标准差")


def table(stack, folder, filename, header):
    writer = csv.writer(stack.enter_context((folder / filename).open("w", encoding="utf-8-sig", newline="")))
    writer.writerow(header)

    def write(row):
        writer.writerow([_csv_cell(x) for x in row])

    return write


def stats(data):
    return (
        len(data),
        round(fmean(data), 6) if data else None,
        median(data) if data else None,
        round(stdev(data), 6) if len(data) > 1 else None,
    )


def metrics(o):
    shape = values(o)
    return [o[19], *shape] if shape else [None] * 7


def ambiguous(field):
    return {v["id"] for v in field.get("openIdentity", []) if v.get("provisional")}


def write_shapes(folder, fields, check, selected=None):
    folder.mkdir(exist_ok=True, parents=True)
    with ExitStack() as stack:
        prefix = "入选" if selected is not None else "全部"
        detail = table(
            stack,
            folder,
            prefix + "逐球形状.csv",
            [*BASE, "原始帧", "时间(min)", "GUV编号", "身份明确", "长度单位", "轮廓依据", *METRICS],
        )
        summary = [a + b for a in METRICS for b in STAT]
        group = table(
            stack,
            folder,
            prefix + "逐帧形状汇总.csv",
            [*BASE, "原始帧", "时间(min)", "长度单位", "观测数", "形状有效数", "其中身份明确数", *summary],
        )
        track = table(
            stack,
            folder,
            prefix + "按编号形状.csv",
            [
                *BASE,
                "GUV编号",
                "长度单位",
                "身份明确观测数",
                "形状有效数",
                "首次有效帧",
                "末次有效帧",
                *summary,
            ],
        )

        def summarize(rows):
            return (
                [v for col in zip(*rows, strict=True) for v in stats(col)]
                if rows
                else list((0, None, None, None) * len(METRICS))
            )

        for f in fields:
            unit = f.get("spatialUnit", "px")
            head = [f["key"], f.get("label", "")]
            uncertain = ambiguous(f)
            counts = defaultdict(int)
            by_id = defaultdict(list)
            for fr in f["frames"]:
                check()
                t = fr["sourceFrame"]
                base = [*head, t, fr.get("minute")]
                current = []
                certain = n = 0
                keep = None if selected is None else selected.get(f["key"], {}).get(t, set())
                for i, o in enumerate(fr["objects"]):
                    if not o or (keep is not None and i not in keep):
                        continue
                    n += 1
                    ok = o[0] not in uncertain and o[8] != "身份待定"
                    row = metrics(o)
                    detail(
                        [
                            *base,
                            o[0],
                            "是" if ok else "否",
                            unit,
                            (o[22] if len(o) > 22 else None) or "无实测轮廓",
                            *row,
                        ]
                    )
                    if ok:
                        counts[o[0]] += 1
                    if row[0] is not None:
                        current.append(row)
                        if ok:
                            certain += 1
                            by_id[o[0]].append((t, row))
                group([*base, unit, n, len(current), certain, *summarize(current)])
            for id_, count in sorted(counts.items()):
                rows = by_id[id_]
                track(
                    [
                        *head,
                        id_,
                        unit,
                        count,
                        len(rows),
                        rows[0][0] if rows else None,
                        rows[-1][0] if rows else None,
                        *summarize([r for t, r in rows]),
                    ]
                )


def refresh_shapes(stage, fields, check):
    """Re-key tables after a replay. Backfill only in a new project copy."""
    from guvstudio.measurement.morphology import attach

    for f in fields:
        for fr in f["frames"]:
            check()
            for o in fr["objects"]:
                if o and len(o) == 26 and (f.get("regionFluorescence") or {}).get("version", 0) >= 3:
                    attach(o)
    write_shapes(stage / "results", fields, check)
