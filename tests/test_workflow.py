"""Complete synthetic microscopy projects. No user images or installation required."""

import csv
import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["OPENBLAS_NUM_THREADS"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import tifffile

import analysis
from guvstudio.pipeline.smart import run
from guvstudio.project.originals import _restore_plan
from guvstudio.project.registry import _local_record
from guvstudio.reporting.statistics import FILES, FRAME_COUNTS
from guvstudio.review.apply import apply
from guvstudio.review.plan import plan_update, read_context
from guvstudio.selection.observation_filter import key as observation_key
from guvstudio.selection.postselection import load_project


def sample(path):
    y, x = np.indices((280, 400))
    a = np.full((7, 2, *x.shape), 100, np.uint16)
    for t, (rim, gfp) in enumerate(a):
        for i, (xc, yc, r) in enumerate(
            [(72, 68, 27), (175, 72, 25), (302, 70, 30), (108, 190, 24), (264, 194, 38)]
        ):
            d = np.hypot(x - xc - (t // 3), y - yc)
            rim += np.rint(3900 * np.exp(-0.5 * ((d - r) / 1.45) ** 2)).astype(np.uint16)
            gfp[d < r - 3] = 3700 - 600 * t + i
    tifffile.imwrite(
        path,
        a,
        ome=True,
        photometric="minisblack",
        metadata=dict(
            axes="TCYX", Channel=dict(Name=["At647", "EGFP"]), PhysicalSizeX=0.2, PhysicalSizeY=0.2
        ),
    )
    return analysis.Source(str(path), 1, 0, 0, 0.2, locator_channel=0)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as inp:
        return list(csv.DictReader(inp))


def settings(**changes):
    return dict(
        dict(
            action="full",
            ranges={"µm": [0, 0]},
            clearOnly=False,
            stability="off",
            trackingFit="recommended",
            trialFrames=None,
            workers=2,
        ),
        **changes,
    )


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        cls.root = Path(d.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(cls.root / "registry"))
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.close_reader)
        cls.src = sample(cls.root / "原图.ome.tif")
        cls.trial = run(
            [cls.src],
            {"µm": [0, 0]},
            cls.root,
            workers=2,
            trial_frames=3,
            clear_only=False,
            stability="off",
            strategy=dict(candidate_mode="free_outline", detection_policy="quantity"),
        )
        cls.full = apply(cls.trial, settings())
        cls.project = load_project(cls.full)
        cls.field = cls.project.fields[0]
        cls.key = cls.field["key"]

    @staticmethod
    def close_reader():
        if hasattr(analysis._readers, "load"):
            for reader, _ in analysis._readers.load.items.values():
                if hasattr(reader, "reader") and hasattr(reader.reader, "close"):
                    reader.reader.close()
            analysis._readers.load.cache_clear()
        gc.collect()

    def test_optional_shape_modes_can_reconfirm_without_detection(self):
        source = self.full
        self.assertEqual(self.project.study["simpleAnalysis"]["shapeMode"], "off")
        with self.assertRaises(ValueError):
            apply(source, {"action": "confirm", "shapeMode": "auto"})
        outputs = {}
        for mode in ("off", "basic", "cluster"):
            body = {"action": "confirm", "shapeMode": mode}
            result = apply(source, body)
            outputs[mode] = result
            self.assertEqual(result, apply(source, body))
            folder = result / "正式统计"
            report = json.loads((folder / "统计设置.json").read_text("utf8"))
            self.assertEqual(report["shapeMode"], mode)
            self.assertEqual((folder / "入选逐球形状.csv").exists(), mode != "off")
            self.assertEqual((folder / "形态分类.html").exists(), mode == "cluster")
            self.assertEqual((folder / "形态聚类方法.json").exists(), mode == "cluster")
            self.assertEqual("形态分类.html" in (folder / "index.html").read_text("utf8"), mode == "cluster")
            self.assertTrue((folder / "同号荧光配对.csv").exists())
            subset = rows(folder / "入选逐球观测.csv")
            if mode == "off":
                expected = subset
            self.assertEqual(subset, expected)
        self.assertEqual(len(set(outputs.values())), 3)
        f = outputs["cluster"] / "正式统计"
        s = rows(f / "形态逐球明细.csv")
        self.assertEqual(sum(r["入选"] == "是" for r in s), len(expected))
        self.assertTrue(any(r["最大Feret径"] for r in s))
        self.assertTrue(all(r["分类依据"] for r in s))
        self.assertTrue(all(r["形态簇编号"] or r["形态类型"] == "未分类" for r in s))
        self.assertNotIn("长轴方向均值", rows(f / "形态按编号汇总.csv")[0])
        changed = apply(outputs["cluster"], {"action": "confirm", "shapeMode": "off"})
        self.assertFalse((changed / "正式统计" / "形态分类.html").exists())
        self.assertTrue((f / "形态分类.html").exists())

    def test_preview_to_full_and_fixed_measurements(self):
        self.assertTrue(load_project(self.trial).study["previewOnly"])
        self.assertEqual(len(self.field["frames"]), 7)
        self.assertFalse((self.full / "正式统计").exists())
        self.assertRaises(ValueError, apply, self.trial, {"action": "confirm"})
        self.assertEqual(self.field["locator"], 0)
        self.assertTrue(self.field.get("referenceAll"))
        original = rows(self.full / self.field["referenceCsv"])
        self.assertEqual(len(original), sum(len(f["objects"]) for f in self.field["frames"]))
        self.assertEqual(tuple(original[0]), analysis.REFERENCE_HEADERS)
        ids = [set(o[0] for o in f["objects"]) for f in self.field["frames"]]
        self.assertGreaterEqual(len(set.intersection(*ids)), 5)
        timer = json.loads((self.full / "计算记录.json").read_text("utf8"))
        self.assertEqual(timer["updatePlan"]["kind"], "extend")
        self.assertEqual(timer["fields"][self.key]["replayed"], 3)
        self.assertEqual(plan_update(read_context(self.full), settings()).kind, "filter")

    def test_noop_reuses_only_identical_draft(self):
        before = set(self.root.iterdir())
        with patch(
            "guvstudio.review.apply.copy_for_review", side_effect=AssertionError("同样设置又复制项目")
        ):
            self.assertEqual(apply(self.full, settings()), self.full)
        self.assertEqual(set(self.root.iterdir()), before)
        first = self.field["frames"][0]["objects"][0][0]
        version = apply(self.full, settings(excludedIds={self.key: [first]}))
        self.assertNotEqual(version, self.full)
        self.assertEqual(apply(version, settings(excludedIds={self.key: [first]})), version)
        self.assertNotEqual(apply(version, settings(excludedIds={})), version)

    def test_forward_window_keeps_unassigned_candidates_and_restores_all(self):
        early = [1, 2, 3]
        forward = apply(self.full, settings(cohort=dict(mode="forward", frames={self.key: 4})))
        version = load_project(forward)
        self.assertEqual([f["sourceFrame"] for f in version.fields[0]["frames"]], [4, 5, 6, 7])
        db = sqlite3.connect((forward / "data/GUV候选库.sqlite").as_uri() + "?mode=ro", uri=True)
        try:
            active = db.execute("SELECT version FROM revisions ORDER BY rowid DESC LIMIT 1").fetchone()[0]
            self.assertEqual(
                [
                    r[0]
                    for r in db.execute(
                        "SELECT frame FROM frames WHERE version=? AND in_scope=0 ORDER BY frame", (active,)
                    )
                ],
                early,
            )
            count, ids = db.execute(
                "SELECT COUNT(*), COUNT(track) FROM membership WHERE version=? AND frame<4 AND state=?",
                (active, "早于追踪起始帧"),
            ).fetchone()
            expected = sum(len(row["objects"]) for row in self.field["frames"][:3])
            self.assertEqual((count, ids), (expected, 0))
            self.assertGreater(expected, 0)
        finally:
            db.close()
        restored = apply(forward, settings(cohort=dict(mode="all", frames={})))
        final = load_project(restored).fields[0]
        self.assertEqual([r["sourceFrame"] for r in final["frames"]], list(range(1, 8)))
        self.assertEqual(
            [r["candidateKeys"] for r in final["frames"]], [r["candidateKeys"] for r in self.field["frames"]]
        )

    def test_optional_outline_search(self):
        self.assertNotIn("localRecovery", self.field)
        new = apply(self.full, settings(searchMissing=True))
        self.assertNotEqual(new, self.full)
        f = load_project(new).fields[0]
        self.assertEqual(f["localRecovery"]["outlineSearch"], 1)
        self.assertNotIn("localRecovery", load_project(self.full).fields[0])
        self.assertEqual(
            [fr["candidateKeys"] for fr in self.field["frames"]], [fr["candidateKeys"] for fr in f["frames"]]
        )

    def test_offline_filter_masks_anchor_and_final_reference_subset(self):
        f = self.field
        first = f["frames"][0]["objects"][0][0]
        second = f["frames"][4]["objects"][1][0]
        m = observation_key(f["frames"][4], 1)
        params = settings(
            cohort=dict(mode="anchor", frames={self.key: 4}),
            excludedIds={self.key: [first]},
            excludedObservations={self.key: [m]},
        )
        with patch("guvstudio.imaging.sources.source_data", side_effect=AssertionError("重读了原图")):
            new = apply(self.full, params)
            version = load_project(new)
            self.assertEqual(version.fields[0]["frames"], f["frames"])
            self.assertFalse((new / "正式统计").exists())
            cfg = dict(action="confirm", eventDetection=dict(change=10, gap=30))
            out = apply(new, cfg)
            self.assertEqual(out, apply(new, cfg))
        folder = out / "正式统计"
        self.assertTrue((folder / "GUV大小事件.csv").is_file())
        self.assertTrue((folder / "入选组逐帧汇总.csv").is_file())
        obj = rows(folder / FILES["observations"])
        expected = {
            (fr["sourceFrame"], o[0])
            for fr in f["frames"][3:]
            for o in fr["objects"]
            if o[0] != first and (fr["sourceFrame"], o[0]) != (5, second)
        }
        got = {(int(row["原始帧"]), row["GUV编号"]) for row in obj}
        self.assertTrue(expected)
        self.assertEqual(expected, got)
        self.assertEqual(len(rows(folder / FILES["signals"])), 2 * len(expected))
        frozen = load_project(out).study["confirmedRoster"]
        self.assertEqual(frozen["version"], 1)
        selected = frozen["fields"][self.key]
        self.assertEqual(selected[:3], [None] * 3)
        used = set()
        for frame, row in zip(f["frames"], selected, strict=True):
            if row is None:
                continue
            self.assertEqual(row[:2], [frame["sourceFrame"], len(frame["objects"])])
            used.update((row[0], frame["objects"][i][0]) for i in row[3])
        self.assertEqual(used, got)
        for name in (FRAME_COUNTS, FILES["counts"]):
            self.assertEqual([int(r["原始帧"]) for r in rows(folder / name)], [4, 5, 6, 7])
        refs = rows(folder / "入选组参考格式" / (self.key + ".csv"))
        self.assertEqual({(int(r["Time"]), r["Name"]) for r in refs}, expected)
        self.assertEqual(len(refs), len(obj))
        all_refs = rows(self.full / f["referenceCsv"])
        self.assertEqual(refs, [r for r in all_refs if (int(r["Time"]), r["Name"]) in expected])
        self.assertFalse((self.full / "正式统计").exists())

    def test_region_measure_and_offline_restore(self):
        cfg = self.project.study["simpleAnalysis"]
        new = apply(self.full, settings(regionWidths=[2, 4, 2]))
        self.assertEqual(load_project(new).study["simpleAnalysis"]["updatePlan"]["kind"], "regions")
        with patch("guvstudio.imaging.sources.source_data", side_effect=AssertionError("还原时读了原图")):
            restored = apply(new, settings(regionWidths=cfg["regionWidths"]))
        for fr, old in zip(load_project(restored).fields[0]["frames"], self.field["frames"], strict=True):
            self.assertEqual(fr["objects"], old["objects"])

    def test_field_policy_frozen_across_filter_rebuild_and_offline_switch(self):
        from guvstudio.reporting.region_audit import FILE
        from guvstudio.review.region_preview import RegionPreview

        policy = dict(channelName="At647", adaptive=True)
        cfg = self.project.study["simpleAnalysis"]
        w = cfg["regionWidths"]
        viewer = RegionPreview()
        preview = viewer.profile(
            self.full, dict(scope="fields", field=self.key, channel=0, fallback=w, adaptive=True)
        )
        suggested = preview["fields"][self.key]
        # These five Free Outline contours are outside the optical band.
        # The per-field policy must record the fallback, not force a fit.
        self.assertFalse(preview["ok"], preview)
        self.assertEqual(suggested["scope"], "fixed")
        self.assertEqual(suggested["widths"], w)
        changed = apply(self.full, settings(regionPolicy=policy))
        result = load_project(changed)
        self.assertEqual(result.study["simpleAnalysis"]["updatePlan"]["kind"], "regions")
        self.assertEqual(result.study["simpleAnalysis"]["regionPolicy"], policy)
        info = result.fields[0]["regionFluorescence"]
        self.assertEqual(info["calibration"], {k: v for k, v in suggested.items() if k != "coverage"})
        self.assertTrue(info["adaptive"])
        self.assertTrue((changed / "results" / FILE).is_file())
        frame = result.fields[0]["frames"][0]
        o = frame["objects"][0]
        sample = viewer.read(
            self.full,
            dict(field=self.key, frame=1, id=o[0], channel=1, widths=suggested["widths"], adaptive=True),
        )
        self.assertEqual(sample["values"], o[25]["1"])
        off = dict(channelName="", adaptive=False)
        with patch("guvstudio.imaging.sources.source_data", side_effect=AssertionError("不应访问原图")):
            rerank = apply(changed, settings(topN=2))
            self.assertEqual(load_project(rerank).fields[0]["regionFluorescence"], info)
            reset = apply(changed, settings(regionPolicy=off))
            self.assertFalse((reset / "results" / FILE).exists())
            self.assertNotIn("regionPolicy", load_project(reset).study["simpleAnalysis"])
            restored = load_project(apply(reset, settings(regionPolicy=policy)))
        self.assertEqual(restored.fields[0]["regionFluorescence"], info)
        self.assertEqual(restored.fields[0]["frames"], result.fields[0]["frames"])
        # Recalculating detection must re-anchor the band on the new saved contours.
        rebuilt = load_project(apply(changed, settings(searchMissing=True)))
        self.assertEqual(rebuilt.study["simpleAnalysis"]["regionPolicy"], policy)
        self.assertEqual(rebuilt.fields[0]["regionFluorescence"]["calibration"]["channelName"], "At647")
        self.assertTrue((rebuilt.root / "results" / FILE).is_file())
        self.assertTrue(
            all(len(o[25]["0"]) == 15 for fr in rebuilt.fields[0]["frames"] for o in fr["objects"])
        )
        self.assertNotIn("regionPolicy", load_project(self.full).study["simpleAnalysis"])

    def test_quality_settings_go_through_live_confirmation_and_reuse(self):
        from guvstudio.selection.best_tracks import AUDIT_NAME

        profile = dict(tracking=25, edge=65, measurement=10, minimumCoverage=50, minimumMeasured=0)
        filters = dict(
            quality=profile, topN=2, clearOnly=False, clearStrictness="standard", stability="off",
            cohort=dict(mode="anchor", frames={self.key: 3}), ranges={"µm": [0, 0]},
        )
        before = (self.full / "data/study.js").read_bytes()
        with patch("guvstudio.imaging.sources.source_data", side_effect=AssertionError("重读了原图")):
            plan = plan_update(read_context(self.full), settings(**filters))
            self.assertEqual(plan.kind, "filter")
            self.assertIn("质量标准", plan.changed)
            via_apply = apply(self.full, settings(**filters))
            out = apply(self.full, dict(action="confirm", selection=filters))
            again = apply(via_apply, dict(action="confirm"))
        self.assertEqual(before, (self.full / "data/study.js").read_bytes())
        for root in (via_apply, out, again):
            self.assertEqual(load_project(root).study["simpleAnalysis"]["quality"], profile)
            ranking = rows(root / "results" / AUDIT_NAME)
            self.assertTrue(ranking)
            self.assertEqual(ranking[0]["边缘权重"], "65")
            self.assertEqual(ranking[0]["最低合格帧数"], "3")
        for root in (out, again):
            folder = root / "正式统计"
            exported = rows(folder / AUDIT_NAME)
            self.assertEqual(exported, ranking)
            report = json.loads((folder / "统计设置.json").read_text("utf8"))
            self.assertEqual(report["quality"], profile)
            self.assertEqual(report["trackRanking"]["compositeWeights"], {"identity": 25, "boundary": 75})
            self.assertIn("25 ∶ 65 ∶ 10", (folder / "index.html").read_text("utf8"))
            self.assertEqual(load_project(root).study["confirmedRoster"], load_project(out).study["confirmedRoster"])

    def test_live_ranking_rules_reach_exports_without_rereading_images(self):
        from guvstudio.selection.best_tracks import AUDIT_NAME
        from guvstudio.selection.ranking_rule import label

        before = (self.full / "data/study.js").read_bytes()
        previous = None
        for rule in [dict(mode="percent", value=33.3), dict(mode="score", value=0),
                     dict(mode="score", value=1000)]:
            with self.subTest(rule=rule), patch(
                "guvstudio.imaging.sources.source_data", side_effect=AssertionError("reread original")
            ):
                filters = dict(
                    topN=rule, clearOnly=False, clearStrictness="standard", stability="off",
                    cohort=dict(mode="all"), ranges={"µm": [0, 0]},
                )
                self.assertEqual(plan_update(read_context(self.full), settings(**filters)).kind, "filter")
                result = apply(self.full, dict(action="confirm", selection=filters))
                folder = result / "正式统计"
                report = json.loads((folder / "统计设置.json").read_text("utf8"))
                self.assertEqual(report["selectionRule"], rule)
                self.assertEqual(load_project(result).study["simpleAnalysis"]["topN"], rule)
                decision = report["fields"][0]["selection"]["selectionRule"]
                audit = rows(folder / AUDIT_NAME)
                scores = [(item["GUV编号"], item["名次"], item["综合分(千分)"]) for item in audit]
                if previous is not None:
                    self.assertEqual(scores, previous)
                previous = scores
                eligible = [int(score) for _, rank, score in scores if rank]
                wanted = ((len(eligible) * 333 + 999) // 1000 if rule["mode"] == "percent"
                          else sum(v >= rule["value"] for v in eligible))
                self.assertEqual(decision["eligible"], len(eligible))
                self.assertEqual(decision["automatic"], wanted)
                self.assertEqual(sum(item["自动入选"] == "是" for item in audit), wanted)
                self.assertEqual(rows(result / "results" / AUDIT_NAME), audit)
                counts = rows(folder / FILES["counts"])
                self.assertTrue(counts)
                for row in counts:
                    self.assertEqual(row["优选规则"], label(rule))
                    self.assertEqual(int(row["本视野可排名编号数"]), len(eligible))
                    self.assertEqual(int(row["自动入选编号数"]), wanted)
                self.assertNotIn("None 条", (folder / "index.html").read_text("utf8"))
        self.assertEqual(before, (self.full / "data/study.js").read_bytes())

    def test_top_n_and_manual_reintroduction(self):
        limited = apply(self.full, settings(topN=2))
        version = apply(limited, dict(action="confirm"))
        counts = rows(version / "正式统计" / FILES["counts"])
        self.assertEqual([int(x["入选数"]) for x in counts], [2] * 7)
        all_ids = set(o[0] for o in self.field["frames"][0]["objects"])
        chosen = {x["GUV编号"] for x in rows(version / "正式统计" / FILES["observations"])}
        self.assertEqual(len(chosen), 2)
        add = min(all_ids - chosen)
        more = apply(limited, dict(action="confirm", includedIds={self.key: [add]}))
        self.assertNotEqual(more, version)
        self.assertIn(add, {x["GUV编号"] for x in rows(more / "正式统计" / FILES["observations"])})

    def test_changed_raw_fingerprint_blocks_replay(self):
        data = analysis.source_data(self.src)
        plane = data.plane

        def changed(*args):
            buf = plane(*args).copy()
            buf[0, 0] += 1
            return buf

        with patch.object(data, "plane", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "定位像素"):
                _restore_plan(self.project, self.field, self.src, lambda: None)
        self.assertTrue(_local_record(self.full.name).is_file())

    def test_cancelled_filter_leaves_parent_unchanged(self):
        files = set(self.root.iterdir())

        def stop():
            return any(p.name.endswith(".running") for p in self.root.iterdir())

        with self.assertRaises(analysis.Cancelled):
            apply(self.full, settings(topN=2), stopped=stop)
        self.assertEqual(files, set(self.root.iterdir()))
        self.assertEqual(self.project.study, load_project(self.full).study)


if __name__ == "__main__":
    unittest.main()
