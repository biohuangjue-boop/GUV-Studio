"""Reuse measured fields only when saved association evidence gives identical decisions."""

import csv
import shutil
from contextlib import ExitStack
from itertools import groupby

from guvstudio.tracking.auto_review import HEADERS
from guvstudio.tracking.track_relink import passes


def same_links(field, previous, requested):
    if requested == previous:
        return True
    if "motionAudit" in field:
        # Motion evidence depends on the surviving track ends. A legacy replay
        # cannot reconstruct that independent assignment.
        return False
    audit = field.get("relinkAudit")
    if not audit or audit.get("settings") != previous or audit.get("version") not in (1, 2):
        return False
    return all(passes(p, requested) == p["accepted"] for p in audit["proposals"])


def update_links(field, settings):
    field["relinkAudit"]["settings"] = dict(settings)
    # Alternate fits have their own saved rows and anchor evidence. Keep them
    # paired if the new thresholds change any of their saved decisions.
    from guvstudio.tracking.track_relink import resolve

    fits = field.get("simpleFits") or {}
    for name, audit in fits.get("relinkAudits", {}).items():
        if audit["settings"] == settings:
            continue
        mapped = fits["profiles"][name]
        times = {fr["sourceFrame"]: i for i, fr in enumerate(field["frames"])}
        targets = resolve(audit, settings)
        for p in audit["proposals"]:
            accepted = passes(p, settings)
            if audit["version"] == 2 or accepted != p["accepted"]:
                for t, i, source in zip(p["frames"], p["observationIndices"], p["sourceIds"], strict=True):
                    mapped[times[t]][i] = targets.get(p["fragment"], source)
            p["accepted"] = accepted
            if audit["version"] == 2:
                p["savedTarget"] = targets.get(p["fragment"], p["sourceIds"][0])
        audit.update(settings=dict(settings), accepted=sum(p["accepted"] for p in audit["proposals"]))


def _review_value(col, text):
    if not text:
        return None
    if col in (0, 1, 5, 6, 10):
        return text
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


class SavedMeasurements:
    def __init__(self, project, fields):
        self.project = project
        self.root = project.root
        self.fields = {f["key"]: f for f in project.fields if f["key"] in fields}
        self.order = {f["key"]: i for i, f in enumerate(project.fields)}
        self.lists = {k: project.study["simpleAnalysis"].get(k, {}) for k in ("includedIds", "excludedIds")}
        self.stack = ExitStack()
        self.streams = []

    def check_plan(self, plans):
        if [p["key"] for p in plans] != list(self.order):
            raise ValueError("原图的视野清单已改变。请重新载入原图分析新采集的数据。")
        for p, f in zip(plans, self.project.fields, strict=True):
            if (
                p["times"] != [fr["sourceFrame"] - 1 for fr in f["frames"]]
                or (p["width"], p["height"], p["label"]) != (f["width"], f["height"], f["label"])
                or p["channels"] != [ch["id"] for ch in f["channels"]]
            ):
                raise ValueError(f"{f['label']} 的帧、尺寸或通道已改变。请重新载入原图分析新采集的数据。")

    def tables_available(self, headers):
        for name, expected in zip(("逐帧GUV实测明细.csv", "多通道荧光实测.csv", "自动复核.csv"), headers):
            try:
                with (self.root / "results" / name).open(encoding="utf-8-sig", newline="") as stream:
                    header = next(csv.reader(stream), [])
                comparable = header[: len(expected)] if name == "自动复核.csv" else header
                if comparable != expected:
                    return False
            except OSError:
                return False
        return True

    def __enter__(self):
        try:
            for name, index in [("逐帧GUV实测明细.csv", 6), ("多通道荧光实测.csv", 6), ("自动复核.csv", 1)]:
                stream = self.stack.enter_context(
                    (self.root / "results" / name).open(encoding="utf-8-sig", newline="")
                )
                rows = csv.reader(stream)
                next(rows)
                groups = groupby(rows, lambda row, ix=index: row[ix].rsplit("_G", 1)[0])
                self.streams.append([groups, next(groups, None)])
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *args):
        self.stack.close()

    def _rows(self, table, key, check):
        groups, current = self.streams[table]
        while current and self.order[current[0]] <= self.order[key]:
            for i, row in enumerate(current[1]):
                if i % 512 == 0:
                    check()
                if current[0] == key:
                    yield row
            current = next(groups, None)
        self.streams[table][1] = current

    def copy_field(self, key, stage, writer, multi_writer, review_rows, check):
        field = self.fields[key]
        writer.writerows(self._rows(0, key, check))
        multi_writer.writerows(self._rows(1, key, check))
        for row in self._rows(2, key, check):
            review_rows.append([_review_value(i, v) for i, v in enumerate(row[: len(HEADERS)])])
        shutil.copytree(self.root / "frames" / key, stage / "frames" / key)
        if field.get("referenceCsv"):
            source = (self.root / field["referenceCsv"]).resolve()
            if not source.is_relative_to((self.root / "results").resolve()):
                raise ValueError("参考格式表路径无效")
            target = stage / source.relative_to(self.root.resolve())
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        return field
