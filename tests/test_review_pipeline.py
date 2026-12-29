"""Small, self-contained regression projects for planning, review and publication.

Run with OPENBLAS_NUM_THREADS=1 and python tests/test_review_pipeline.py -v.
Only temporary projects, synthetic arrays and an ephemeral loopback port are used.
"""

import csv
import json
import os
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analysis
from guvstudio.project import candidate_catalog as catalog
from guvstudio.project import manual_transfer
from guvstudio.project.originals import _restore_plan
from guvstudio.project.study import write_study
from guvstudio.review import apply as simple_review_apply
from guvstudio.review import plan as review_plan
from guvstudio.review import settings as review_settings
from guvstudio.review.session import DesktopReviewServer
from guvstudio.selection.postselection import load_project
from guvstudio.selection.track_control import relink_settings

KEY = "01_00"
A, B, C = (f"{KEY}_G{i:02d}" for i in (1, 2, 3))


def no_op():
    pass


def settings(**changes):
    return dict(
        dict(
            action="full", trialFrames=None, clearOnly=False, trackingFit="recommended", ranges={"px": [0, 0]}
        ),
        **changes,
    )


def selection(**changes):
    return dict(
        dict(
            clearOnly=False,
            clearStrictness="standard",
            stability="off",
            topN=None,
            ranges={"px": [0, 0]},
            cohort={"mode": "all", "frames": {}},
        ),
        **changes,
    )


def field(key=KEY, *, free=True):
    """A always present, B leaves after frame one, C first appears in frame three."""

    def frame(time, ids):
        objects = []
        for i in ids:
            d = 10 * i + time
            area = d * d * np.pi / 4
            signals = {"0": [100 + time, 99, 12, 88 + time, 0, 50, "实测"]}
            quality = dict(keep=True, reasons=[], edgeCoverage=0.9, gapFraction=0.04, radialSpread=0.05)
            objects.append(
                [
                    f"{key}_G{i:02d}",
                    i * 25,
                    36,
                    4,
                    d,
                    100 + time,
                    88 + time,
                    0,
                    "逐帧全场",
                    "逐帧实测",
                    None,
                    area,
                    None,
                    signals,
                    "原图实测",
                    0.96,
                    None,
                    None,
                    None,
                    area,
                    d,
                    None,
                    None,
                    d,
                    quality,
                    {},
                ]
            )
        return dict(
            sourceFrame=time,
            minute=time - 1,
            images=[0],
            objects=objects,
            bg=12,
            candidateKeys=[f"pixel{i}-{time}" for i in ids],
        )

    frames = [frame(1, (1, 2)), frame(2, (1,)), frame(3, (1, 3))]
    return dict(
        key=key,
        file="01",
        label=key,
        source="sample.tif",
        width=120,
        height=90,
        native=120,
        cohortMode="all_frames",
        spatialUnit="px",
        pixelScale=1.0,
        signalUnit="ADU",
        channels=[dict(id=0, name="GFP")],
        primary=0,
        locator=0,
        egfpLabel="GFP",
        frames=frames,
        openIdentity=[],
        openEvents=[],
        smartSizeRange=[0, 0],
        smartTracking={},
        shapeQuality={"version": 1},
        circleSize=False,
        frameMethods=[dict(candidate="free_outline", outline="free_outline") for _ in frames],
        openFrameCounts=[
            dict(
                sourceFrame=f["sourceFrame"],
                candidates=len(f["objects"]),
                observed=len(f["objects"]),
                new=0,
                reappeared=0,
                provisional=0,
                duplicates=0,
            )
            for f in frames
        ],
        candidateMode="free_outline" if free else "multiscale",
        relinkAudit=dict(version=2, settings=relink_settings(5), proposals=[]),
        trackingProfile=dict(selected="adaptive", recommended="adaptive"),
    )


def study(*fields, trial=False):
    return dict(
        study="synthetic",
        previewOnly=trial,
        fields=list(fields) or [field()],
        fullProject=dict(allFrames=not trial, allScenes=not trial),
        smartAnalysis=dict(ranges={"px": [0, 0]}, clearOnly=False, clearStrictness="standard"),
        simpleAnalysis=dict(
            stage="trial" if trial else "review",
            workers=2,
            trialFrames=3 if trial else None,
            stability="off",
            relink=relink_settings(5),
            cohort=dict(mode="all", frames={}),
        ),
    )


def project_view(data):
    return SimpleNamespace(study=data, fields=data["fields"])


def save_project(path, data):
    (path / "data").mkdir(parents=True, exist_ok=True)
    (path / "results").mkdir(exist_ok=True)
    write_study(path / "data/study.js", data, no_op)
    metadata = dict(
        parameters={},
        simple_analysis=data["simpleAnalysis"],
        smart_analysis=data["smartAnalysis"],
        cohorts=[{} for _ in data["fields"]],
    )
    (path / "分析参数.json").write_text(json.dumps(metadata), encoding="utf8")
    (path / "智能分析记录.json").write_text(json.dumps({"fields": metadata["cohorts"]}), encoding="utf8")
    return load_project(path)


class TemporaryProject(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="guv_review_")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        # Keep project bookmarks, source registry and results away from the user's files.
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "local")})
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "原始项目"


class ReviewPlanTests(TemporaryProject):
    def test_optional_variant_circle_uses_fit_and_never_substitutes_contour(self):
        from guvstudio.review.variants import _variant_size

        poly = [(0, 0), (4, 0), (4, 4), (0, 4)]
        obj = dict(edge_status="原图拟合圆", d=3, area=7.06858)
        self.assertEqual(_variant_size(obj, "best_circle", poly, 0.5), (3, 7.06858))
        self.assertEqual(_variant_size(obj, "rim", poly, 0.5), (2.25676, 4))
        obj["edge_status"] = "拟合证据不足"
        self.assertEqual(_variant_size(obj, "best_circle", poly, 0.5), (None, None))

    def test_route_changes_by_earliest_dependency_without_mutating_source(self):
        data = study()
        initial = deepcopy(data)
        project = project_view(data)
        cases = (
            (
                "filter",
                dict(
                    ranges={"px": [10, 35]},
                    workers=4,
                    clearOnly=True,
                    clearStrictness="strict",
                    stability="cautious",
                    topN=1,
                ),
            ),
            ("filter", dict(cohort={"mode": "since", "frames": {KEY: 2}})),
            ("filter", dict(cohort={"mode": "reference", "frames": {KEY: 2}})),
            ("filter", dict(excludedIds={KEY: [B]}, includedIds={KEY: [C]})),
            ("regions", dict(regionWidths=[2, 1.5, 0.5])),
            ("regions", dict(measureRegions=True)),
            ("measure", dict(strategy={"area_boundary": "rim"})),
            ("measure", dict(strategy={"core": 0.6})),
            ("track", dict(strategy={"smart_bridge": False})),
            ("track", dict(trackingFit="conservative")),
            ("track", dict(cohort={"mode": "forward", "frames": {KEY: 2}})),
            ("detect", dict(strategy={"candidate_mode": "free_outline", "sensitivity": 1.2})),
            ("detect", dict(strategy={"detection_policy": "quantity", "area_boundary": "rim"})),
            ("extend", dict(action="trial", trialFrames=5)),
            ("search", dict(searchMissing=True)),
        )
        for expected, changes in cases:
            with self.subTest(changes=changes):
                raw = settings(**changes)
                original = deepcopy(raw)
                result = review_plan.plan_update(project, raw)
                info = result.describe()
                self.assertEqual(info["kind"], expected)
                self.assertEqual(info["rawRequired"], expected != "filter")
                self.assertEqual(info["reusableFields"], int(expected in ("filter", "regions")))
                self.assertTrue(info["changed"])
                self.assertEqual(data, initial)
                self.assertEqual(raw, original)
        data["simpleAnalysis"]["cohort"] = dict(mode="forward", frames={KEY: 2})
        plan = review_plan.plan_update(project, settings(cohort=dict(mode="all")))
        self.assertTrue(plan.rebuild_scope)
        self.assertEqual(plan.kind, "track")

    def test_only_reassociate_affected_fields_and_exclude_free_outline_from_bracket_search(self):
        f, g = field(), field("01_01", free=False)
        project = project_view(study(f, g))
        self.assertEqual(review_plan.plan_update(project, settings(relink=relink_settings(6))).kind, "filter")
        result = review_plan.plan_update(project, settings(relink=relink_settings(10)))
        self.assertEqual(result.kind, "track")
        self.assertEqual(result.reusable, {KEY})
        f["relinkAudit"]["proposals"].append(
            dict(
                gap=1,
                shift=0.61,
                sizeChange=0.1,
                similarity=0.94,
                accepted=False,
                observationIndices=[0],
                frames=[2],
            )
        )
        result = review_plan.plan_update(project, settings(relink=relink_settings(6)))
        self.assertEqual(result.reusable, {g["key"]})
        self.assertEqual(result.kind, "track")
        combined = review_plan.plan_update(
            project, settings(relink=relink_settings(6), regionWidths=[1, 3, 0])
        )
        self.assertFalse(combined.reusable)
        compact = review_plan.compact_project(project)
        self.assertNotIn("objects", compact.fields[0]["frames"][0])
        self.assertNotIn("frames", compact.fields[0]["relinkAudit"]["proposals"][0])
        self.assertEqual(review_plan.plan_update(compact, settings(relink=relink_settings(6))), result)
        del g["relinkAudit"]
        self.assertFalse(review_plan.plan_update(project, settings(relink=relink_settings(6))).reusable)

    def test_trial_window_reuse_and_preserving_other_fields_reference_frames(self):
        data = study(trial=True)
        cohort = dict(mode="reference", frames={KEY: 2, "02_00": 8})
        data["simpleAnalysis"]["cohort"] = cohort
        project = project_view(data)
        same = settings(action="trial", trialFrames=3, cohort=dict(mode="reference", frames={KEY: 2}))
        self.assertEqual(review_plan.plan_update(project, same).kind, "filter")
        self.assertEqual(review_plan.plan_update(project, dict(same, trialFrames=4)).kind, "extend")
        change = settings(cohort=dict(mode="reference", frames={KEY: 3}))
        result = review_plan.plan_update(project, change)
        self.assertEqual(result.kind, "extend")
        self.assertEqual(result.settings["cohort"]["frames"], {KEY: 3, "02_00": 8})
        with self.assertRaises(ValueError):
            review_plan.plan_update(project, settings(searchMissing=True))

    def test_plan_index_is_optional_and_does_not_override_a_new_study(self):
        data = study()
        save_project(self.root, data)
        index = self.root / "data/review_context.json"
        self.assertNotIn("objects", index.read_text(encoding="utf8"))
        with patch(
            "guvstudio.selection.postselection.load_project",
            side_effect=AssertionError("unexpected full study read"),
        ):
            self.assertEqual(review_plan.read_context(self.root).fields[0]["key"], KEY)
        for content in ("{", index.read_text(encoding="utf8")):
            with self.subTest(state=content[:10]):
                updated = study(field("03_00"), field("03_01"))
                save_project(self.root, updated)
                index.write_text(content, encoding="utf8")
                self.assertEqual(len(review_plan.read_context(self.root).fields), 2)

    def test_invalid_data_is_not_a_live_filter(self):
        project = project_view(study())
        for changes in (
            dict(workers=True),
            dict(workers=33),
            dict(clearOnly=1),
            dict(action="trial", trialFrames=2),
            dict(action="trial", trialFrames=11),
            dict(trialFrames=4),
            dict(ranges={"px": [12, 2]}),
            dict(ranges={"µm": [1, 7]}),
            dict(ranges={"px": [0, float("nan")]}),
            dict(regionWidths=[0, 0, 2]),
            dict(regionWidths=[1.2, 1, 1]),
            dict(cohort={"mode": "reference", "frames": {KEY: 9}}),
            dict(strategy={"sensitivity": 0}),
            dict(action="trial", trialFrames=3, includedIds={}),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                review_plan.plan_update(project, settings(**changes))
        for body in (
            {"action": "confirm", "selection": selection(regionWidths=[1, 1, 1])},
            {"action": "confirm", "eventDetection": {"change": 0, "gap": 2}},
            {"action": "confirm", "selection": selection(strategy={})},
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review_settings.validate_update(body)


class ManualTransferTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        self.old = project_view(study())
        self.old.study["simpleAnalysis"].update(
            excludedIds={KEY: [A]},
            includedIds={KEY: [B, C]},
            excludedObservations={KEY: ["1:pixel1-1", "3:pixel3-3"]},
        )
        self.new = deepcopy(self.old.fields)
        self.config = dict(stage="review", cohort={"mode": "all", "frames": {}})
        (self.root / "results").mkdir(parents=True)

    def migrate(self):
        manual_transfer.transfer(self.old, self.new, self.config, self.root, no_op)

    def test_swapped_numbers_migrate_by_all_measurements_and_report_exact_decisions(self):
        for fr in self.new[0]["frames"]:
            for obj in fr["objects"]:
                obj[0] = {A: B, B: C, C: A}[obj[0]]
            fr["objects"].reverse()
            fr["candidateKeys"].reverse()
        self.migrate()
        self.assertEqual(self.config["excludedIds"], {KEY: [B]})
        self.assertEqual(self.config["includedIds"], {KEY: [A, C]})
        self.assertEqual(self.config["excludedObservations"], {KEY: ["1:pixel1-1", "3:pixel3-3"]})
        report = self.config["manualTransfer"]
        self.assertEqual((report["retained"], report["unresolved"]), (5, 0))
        with (self.root / report["file"]).open(encoding="utf-8-sig", newline="") as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(len(rows), 5)
        self.assertEqual({row["状态"] for row in rows}, {"已沿用"})

    def test_partial_signature_same_number_and_provisional_ids_do_not_transfer(self):
        new = self.new[0]
        new["frames"][0]["candidateKeys"][0] = "other-pixel"
        new["frames"][0]["objects"][1][8] = "身份待定"
        new["openIdentity"] = [{"id": C, "provisional": True}]
        self.migrate()
        self.assertFalse(self.config["excludedIds"])
        self.assertFalse(self.config["includedIds"])
        self.assertEqual(self.config["excludedObservations"], {KEY: ["3:pixel3-3"]})
        self.assertEqual(self.config["unmatchedObservationExclusions"], {KEY: ["1:pixel1-1"]})
        self.assertEqual(self.config["manualTransfer"]["unresolved"], 4)

    def test_unavailable_keys_track_split_and_missing_field_are_flagged(self):
        for case in ("legacy", "split", "missing", "ambiguous"):
            with self.subTest(case=case):
                self.new = deepcopy(self.old.fields)
                frames = self.new[0]["frames"]
                if case == "legacy":
                    for fr in frames:
                        del fr["candidateKeys"]
                elif case == "split":
                    frames[-1]["objects"][0][0] = f"{KEY}_G99"
                elif case == "missing":
                    self.new = []
                else:
                    for fr in frames:
                        duplicate = deepcopy(fr["objects"][0])
                        duplicate[0] = f"{KEY}_G99"
                        fr["objects"].append(duplicate)
                        fr["candidateKeys"].append(fr["candidateKeys"][0])
                self.migrate()
                self.assertFalse(self.config["excludedIds"])
                self.assertEqual(
                    self.config["manualTransfer"]["unresolved"], 5 if case in ("legacy", "missing") else 1
                )

    def test_reference_cohort_and_start_window_have_distinct_eligibility(self):
        for mode, admitted in (("reference", {}), ("since", {KEY: [C]})):
            with self.subTest(mode=mode):
                self.config["cohort"] = dict(mode=mode, frames={KEY: 2})
                self.migrate()
                self.assertEqual(self.config["includedIds"], admitted)
                self.assertEqual(self.config["excludedIds"], {KEY: [A]})

    def test_trial_does_not_migrate_full_manual_decisions(self):
        self.config["stage"] = "trial"
        self.migrate()
        self.assertNotIn("manualTransfer", self.config)
        self.assertEqual(list((self.root / "results").iterdir()), [])


class CandidateInvalidationTests(TemporaryProject):
    """Exercise the real SQLite catalog and pixel hashes without any input file."""

    def setUp(self):
        super().setUp()
        (self.root / "data").mkdir(parents=True)
        self.db = catalog.Catalog(self.root)
        self.addCleanup(self.db.close)
        self.source = analysis.Source("sample.tif", 0, None, 0, None)
        self.options = analysis.Options(
            candidate_mode="free_outline", detection_policy="quantity", cohort_mode="all_frames"
        )
        self.item = dict(
            source=self.source,
            key=KEY,
            scene=0,
            label=KEY,
            size=120,
            locator=0,
            width=120,
            height=90,
            times=[0],
        )
        self.raw = np.arange(120 * 90, dtype=np.uint16).reshape(90, 120)
        self.candidate = dict(
            x=30.0,
            y=30.0,
            r=7.0,
            d=14.0,
            poly=np.array([[23, 30], [30, 23], [37, 30], [30, 37]], dtype=np.float32),
        )
        self.version, _ = self.db.start("first", self.item, self.options)
        self.record = dict(rawDigest=catalog.raw_digest(self.raw), objects=[deepcopy(self.candidate)])
        self.db.snapshot(self.version, self.item, [self.record], no_op)

    def test_recipe_changes_invalidate_detection_but_not_measurement_controls(self):
        for i, (params, options, reusable) in enumerate(
            (
                (dict(locator=1), {}, False),
                (dict(scene=1), {}, False),
                (dict(source=replace(self.source, z=1)), {}, False),
                (dict(source=replace(self.source, pixel_um=0.5)), {}, False),
                ({}, dict(sensitivity=1.2), False),
                ({}, dict(detection_policy="quality"), False),
                ({}, dict(candidate_mode="multiscale"), False),
                ({}, dict(core=0.45, area_boundary="rim", workers=1), True),
            )
        ):
            with self.subTest(params=params, options=options):
                _, parent = self.db.start(
                    f"revision-{i}", dict(self.item, **params), replace(self.options, **options)
                )
                self.assertEqual(parent, self.version if reusable else None)

    def test_pixels_drive_frame_reuse_and_observation_identity(self):
        prior = self.db.load_frame(self.version, 1)
        self.assertEqual(prior[0], catalog.raw_digest(self.raw.copy()))
        self.assertNotEqual(prior[0], catalog.raw_digest(self.raw.astype(np.float32)))
        self.assertNotEqual(prior[0], catalog.raw_digest(self.raw.reshape(120, 90)))
        np.testing.assert_array_equal(prior[1][0]["poly"], self.candidate["poly"])
        changed = self.raw.copy()
        changed[0, 0] += 1
        for i, raw in enumerate((self.raw, changed)):
            with self.subTest(frame=i), patch("guvstudio.imaging.sources.source_data") as reader:
                reader.return_value.plane.return_value = raw
                # Empty seeds make accidental reuse observable without running a detector.
                _, current = analysis.extract_frame(
                    self.source,
                    0,
                    0,
                    0,
                    None,
                    {0: (0, 1)},
                    self.options,
                    seed_objects=[],
                    archive=True,
                    prior_frame=self.db.load_frame(self.version, 1),
                )
                self.assertEqual(current["fromCatalog"], i == 0)
                self.assertEqual(len(current["objects"]), 1 if i == 0 else 0)
                version, _ = self.db.start(f"observations-{i}", self.item, self.options)
                other = dict(rawDigest=catalog.raw_digest(raw), objects=[deepcopy(self.candidate)])
                self.db.snapshot(version, self.item, [other], no_op)
                old_key = self.record["objects"][0]["_catalog_key"]
                self.assertEqual(other["objects"][0]["_catalog_key"] == old_key, i == 0)

    def test_restore_plan_checks_real_fingerprint_before_falling_back_to_preview_image(self):
        f = field()
        f["frames"] = f["frames"][:1]
        f["candidateVersion"] = self.version
        project = project_view(study(f))
        project.root = self.root
        self.assertEqual(catalog.saved_digests(project, f), {1: self.record["rawDigest"]})
        with patch("guvstudio.imaging.sources.source_data") as reader:
            data = reader.return_value
            data.scenes, data.entries = [0], {(0, 0, 0, 0)}
            data.check_plane.return_value = SimpleNamespace(width=120, height=90, geometry="aligned")
            data.scene_name.return_value = KEY
            data.plane.return_value = self.raw.copy()
            self.assertEqual(_restore_plan(project, f, self.source, no_op)["times"], [0])
            data.plane.return_value[25, 50] += 1
            with self.assertRaisesRegex(ValueError, "第 1 帧"):
                _restore_plan(project, f, self.source, no_op)

    def test_recovery_requires_identical_window_and_current_position_search_version(self):
        from guvstudio.tracking.position_search import VERSION

        self.item["localRecovery"] = dict(positionSearch={"version": VERSION})
        version, _ = self.db.start("recovery", self.item, self.options)
        candidate = dict(self.candidate, recovery_evidence=dict(positionSearch=True))
        recovered = dict(rawDigest=catalog.raw_digest(self.raw), objects=[candidate])
        self.db.snapshot(version, self.item, [recovered], no_op)
        target = [dict(objects=[])]
        self.assertIsNone(self.db.restore_local(version, target, [1], require_position=True))
        self.assertIsNone(self.db.restore_local(self.version, target, [0], require_position=True))
        self.assertEqual(target[0]["objects"], [])
        self.assertEqual(
            self.db.restore_local(version, target, [0], require_position=True), self.item["localRecovery"]
        )
        self.assertEqual(len(target[0]["objects"]), 1)


class ApplyIntegrationTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        save_project(self.root, study())
        self.source = self.root / "data/study.js"
        self.original = self.source.read_bytes()

    def test_measured_filter_saved_roster_and_old_confirmed_copy_remain_reproducible(self):
        data = study()
        data["smartAnalysis"]["selection"] = "per_frame_detection_diameter"
        f = data["fields"][0]
        for fr in f["frames"]:
            for o in fr["objects"]:
                o[23] = 59.02 if o[0] == A else 46.97
                o[20] = 55.97 if o[0] == A else 69.74
                o[19] = o[20] ** 2 * np.pi / 4
        save_project(self.root, data)
        before = self.source.read_bytes()
        with patch.object(simple_review_apply, "_attach", side_effect=AssertionError("unexpected raw loading")):
            draft = simple_review_apply.apply(self.root, settings(ranges={"px": [57, 0]}))
            mode = "per_frame_equivalent_diameter"
            self.assertEqual(load_project(draft).study["smartAnalysis"]["selection"], mode)
            final = simple_review_apply.apply(draft, {"action": "confirm"})
            self.assertEqual(self.source.read_bytes(), before)
            outcome = load_project(final).study
            self.assertEqual(outcome["confirmedRoster"]["fields"][KEY][0], [1, 2, 1, [1]])
            with (final / "正式统计/入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as fp:
                rows = list(csv.DictReader(fp))
                self.assertEqual([r["GUV编号"] for r in rows], [B, C])
                self.assertTrue(all(float(r["实测等效直径"]) == 69.74 for r in rows))
                self.assertTrue(all(float(r["检测直径"]) == 46.97 for r in rows))
            # Simulate an already confirmed legacy project with a different historical size rule.
            outcome["smartAnalysis"]["selection"] = "per_frame_detection_diameter"
            save_project(final, outcome)
            saved = (final / "data/study.js").read_bytes()
            migrated = simple_review_apply.apply(final, {"action": "confirm"})
            self.assertNotEqual(migrated, final)
            self.assertEqual((final / "data/study.js").read_bytes(), saved)
            self.assertEqual(load_project(migrated).study["smartAnalysis"]["selection"], mode)
            self.assertEqual(simple_review_apply.apply(migrated, {"action": "confirm"}), migrated)

    def test_older_statistical_report_is_completed_in_a_new_copy_from_existing_observations(self):
        with patch.object(simple_review_apply, "_attach", side_effect=AssertionError("unexpected raw loading")):
            draft = simple_review_apply.apply(self.root, settings())
            original = simple_review_apply.apply(draft, {"action": "confirm"})
            old = load_project(original).study
            old["simpleAnalysis"].pop("trackSummaryVersion")
            save_project(original, old)
            reports = original / "正式统计"
            for filename in ("单球统计.html", "单球通道统计.csv"):
                (reports / filename).unlink()
            settings_file = reports / "统计设置.json"
            cfg = json.loads(settings_file.read_text("utf8"))
            cfg.pop("trackSummaryVersion")
            cfg.pop("trackSummary")
            settings_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf8")
            before = {p: p.read_bytes() for p in original.rglob("*") if p.is_file()}
            upgraded = simple_review_apply.apply(original, {"action": "confirm"})
            self.assertNotEqual(upgraded, original)
            self.assertTrue((upgraded / "正式统计/单球统计.html").is_file())
            self.assertTrue((upgraded / "正式统计/单球通道统计.csv").is_file())
            self.assertEqual(load_project(upgraded).study["confirmedRoster"], old["confirmedRoster"])
            self.assertEqual((upgraded / "正式统计/入选逐球观测.csv").read_bytes(), before[reports / "入选逐球观测.csv"])
            self.assertEqual(simple_review_apply.apply(upgraded, {"action": "confirm"}), upgraded)
            self.assertEqual({p: p.read_bytes() for p in original.rglob("*") if p.is_file()}, before)

    def test_filter_and_confirm_keep_database_and_exact_manual_observations(self):
        with patch.object(
            simple_review_apply, "_attach", side_effect=AssertionError("unexpected raw loading")
        ):
            draft = simple_review_apply.apply(
                self.root,
                settings(
                    includedIds={KEY: [A]},
                    excludedIds={KEY: [B]},
                    excludedObservations={KEY: ["2:pixel1-2"]},
                    ranges={"px": [12, 22]},
                    workers=1,
                ),
            )
            updated = load_project(draft)
            cfg = updated.study["simpleAnalysis"]
            self.assertEqual(cfg["updatePlan"]["kind"], "filter")
            self.assertEqual(cfg["detectorRanges"], {"px": [0, 0]})
            self.assertEqual(updated.fields[0]["frames"], load_project(self.root).fields[0]["frames"])
            self.assertFalse((draft / "正式统计").exists())
            # A is in range only on some frames. A manual inclusion remains track-wide.
            body = dict(
                action="confirm",
                selection=selection(ranges={"px": [13, 22]}),
                includedIds={KEY: [A]},
                excludedIds={KEY: [B]},
                excludedObservations={KEY: ["2:pixel1-2"]},
            )
            final = simple_review_apply.apply(draft, body)
            self.assertEqual(simple_review_apply.apply(draft, body), final)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertTrue((final / "正式统计/入选组逐帧汇总.csv").is_file())
        self.assertTrue((final / "正式统计/单球统计.html").is_file())
        from guvstudio.agent.track_stats import read

        self.assertIsNone(read(final, KEY, B))
        stats = read(final, KEY, A)
        self.assertEqual(stats["frames"], 2)
        self.assertEqual(stats["diameter"]["n"], 2)
        self.assertAlmostEqual(stats["diameter"]["mean"], 12)
        self.assertAlmostEqual(stats["diameter"]["sd"], 2 ** 0.5)
        self.assertEqual(stats["sd_method"], "sample_n_minus_1")
        with (final / "正式统计/入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as fp:
            self.assertEqual(
                [(row["原始帧"], row["GUV编号"]) for row in csv.DictReader(fp)], [("1", A), ("3", A)]
            )
        with (final / "正式统计/逐帧计数与尺寸.csv").open(encoding="utf-8-sig", newline="") as fp:
            self.assertEqual([int(row["入选数"]) for row in csv.DictReader(fp)], [1, 0, 1])

    def test_manual_add_extends_partly_selected_track_with_or_without_filter_draft(self):
        from guvstudio.reporting.statistics import validate_rescreen_inclusions
        from guvstudio.selection.best_tracks import AUDIT_NAME

        # G01 measures 11, 12, 13 px. Only frames 2 and 3 pass automatically.
        filters = dict(ranges={"px": [12, 13]}, topN=1)
        draft = simple_review_apply.apply(self.root, settings(**filters))

        def rows(path, name):
            with (path / "正式统计" / name).open(encoding="utf-8-sig", newline="") as fp:
                return list(csv.DictReader(fp))

        def observations(path):
            return [(r["原始帧"], r["GUV编号"]) for r in rows(path, "入选逐球观测.csv")]

        def ranking(path):
            return [(r["GUV编号"], r["名次"], r["综合分(千分)"]) for r in rows(path, AUDIT_NAME)]

        automatic = simple_review_apply.apply(draft, dict(action="confirm"))
        self.assertEqual(observations(automatic), [("2", A), ("3", A)])
        wanted = {KEY: [A]}
        self.assertEqual(validate_rescreen_inclusions(load_project(draft).study, wanted, no_op), wanted)
        for extra in ({}, dict(selection=selection(**filters))):
            with self.subTest(extra=extra):
                request = dict(
                    action="confirm",
                    includedIds=wanted,
                    excludedObservations={KEY: ["2:pixel1-2"]},
                    **extra,
                )
                final = simple_review_apply.apply(draft, request)
                self.assertEqual(observations(final), [("1", A), ("3", A)])
                self.assertEqual(ranking(final), ranking(automatic))
                self.assertEqual(load_project(final).study["simpleAnalysis"]["includedIds"], {KEY: [A]})
                report = json.loads((final / "正式统计/统计设置.json").read_text("utf8"))["fields"][0]
                self.assertEqual(report["totals"]["addedObservations"], 1)
                self.assertEqual(report["selection"]["fixedTrackIds"], [A])
                self.assertEqual(simple_review_apply.apply(draft, request), final)
        self.assertEqual(observations(automatic), [("2", A), ("3", A)])

    def test_manual_add_keeps_identity_and_cohort_guards(self):
        for mode, forbidden in (("since", B), ("anchor", C), ("reference", B)):
            with self.subTest(mode=mode):
                data = study()
                data["simpleAnalysis"]["cohort"] = dict(mode=mode, frames={KEY: 2})
                save_project(self.root, data)
                request = dict(action="confirm", includedIds={KEY: [forbidden]})
                with self.assertRaisesRegex(ValueError, "不能手动加入"):
                    simple_review_apply.apply(self.root, request)
        data = study()
        data["fields"][0]["openIdentity"] = [dict(id=A, provisional=True)]
        save_project(self.root, data)
        for ids in ([A], [KEY + "_G99"], [B, B]):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "身份明确|重复编号"):
                simple_review_apply.apply(self.root, dict(action="confirm", includedIds={KEY: ids}))

    def test_changed_scope_updates_manual_eligibility_and_excludes_earlier_frames(self):
        edited = dict(
            action="confirm",
            selection=selection(cohort=dict(mode="since", frames={KEY: 2})),
            includedIds={KEY: [B, C]},
        )
        output = simple_review_apply.apply(self.root, edited)
        project = load_project(output)
        self.assertEqual(project.study["simpleAnalysis"]["includedIds"], {KEY: [C]})
        self.assertEqual(len(project.fields[0]["frames"]), 3)
        with (output / "正式统计/逐帧计数与尺寸.csv").open(encoding="utf-8-sig", newline="") as fp:
            self.assertEqual(
                [(r["原始帧"], r["入选数"]) for r in csv.DictReader(fp)], [("2", "1"), ("3", "2")]
            )

    def test_reject_stale_edits_conflicts_or_invalid_retracking_without_side_effects(self):
        for request in (
            settings(includedIds={KEY: [A]}, excludedIds={KEY: [A]}),
            settings(excludedObservations={KEY: ["2:foreign-candidate"]}),
            settings(excludedIds={KEY: [f"{KEY}_G88"]}),
            dict(action="confirm", selection=selection(cohort=dict(mode="forward", frames={KEY: 2}))),
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                simple_review_apply.apply(self.root, request)
        with patch.object(simple_review_apply, "_attach", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "原图"):
                simple_review_apply.apply(self.root, settings(searchMissing=True))
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(list(self.base.iterdir()), [self.root])

    def test_cancellation_during_publication_cleans_stage_and_permits_retry(self):
        stop = Event()

        def progress(_n, _total, msg):
            if "保存新版本" in msg:
                stop.set()

        with self.assertRaises(analysis.Cancelled):
            simple_review_apply.apply(self.root, settings(clearOnly=True), progress, stop.is_set)
        self.assertTrue(stop.is_set())
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertFalse(list(self.base.glob("*.running")))
        retry = simple_review_apply.apply(self.root, settings(clearOnly=True))
        self.assertTrue(load_project(retry).study["smartAnalysis"]["clearOnly"])


class LoopbackReviewTests(TemporaryProject):
    """Use the desktop listener, HTTP parser, job lock and result routes on localhost."""

    def setUp(self):
        super().setUp()
        save_project(self.root, study())
        self.callbacks = []
        self.server = DesktopReviewServer(activity=self.callbacks.append)
        self.addCleanup(self.server.close)
        self.route = self.route_for(self.root)

    def route_for(self, root):
        url = self.server._url(root, "单球原图与轨迹.html")
        return urlsplit(url).path.rsplit("/", 1)[0] + "/review-api/"

    def send(self, endpoint, payload=None, *, code=200, route=None):
        conn = HTTPConnection("127.0.0.1", self.server.server.server_port, timeout=5)
        try:
            headers = {"Origin": self.server.origin, "Content-Type": "application/json"}
            body = None if payload is None else json.dumps(payload).encode("utf8")
            conn.request(
                "GET" if body is None else "POST",
                (route or self.route) + endpoint,
                body=body,
                headers=headers,
            )
            response = conn.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, code, result.get("message"))
            return result
        finally:
            conn.close()

    def finished(self, expected):
        worker = self.server.worker
        worker.join(8)
        self.assertFalse(worker.is_alive(), "review worker remained active")
        self.assertFalse(self.server.running)
        self.assertFalse(self.server.task_lock.locked())
        state = self.send("status")
        self.assertEqual(state["status"], expected, state.get("message"))
        return state

    def test_plan_endpoint_never_starts_a_job_and_invalidates_cached_index(self):
        self.assertEqual(self.send("status")["status"], "idle")
        self.send("plan", settings(workers=0), code=422)
        self.send("apply", settings(trialFrames=12, action="trial"), code=400)
        plan = self.send("plan", settings(relink=relink_settings(10)))
        self.assertEqual((plan["kind"], plan["totalFields"]), ("filter", 1))
        save_project(self.root, study(field(), field("01_01", free=False)))
        new = self.send("plan", settings(relink=relink_settings(10)))
        self.assertEqual((new["kind"], new["totalFields"], new["reusableFields"]), ("track", 2, 1))
        self.assertEqual(self.send("status")["status"], "idle")
        self.assertEqual(self.callbacks, [])

    def test_double_click_cancellation_scope_and_retry_across_real_review_publication(self):
        second = save_project(self.base / "第二项目", study())
        second_route = self.route_for(second.root)
        payload = settings(clearOnly=True, excludedIds={KEY: [B]}, workers=1)
        real_apply = simple_review_apply.apply
        started = Event()

        # Pause an actual filter pass at progress reporting, before publication.
        # Simulate a named processing step so both progress surfaces can be checked.
        def paused_apply(root, options, progress, stopped):
            def notify(n, total, msg):
                if not started.is_set() and "保存新版本" in msg:
                    progress(2, 3, "逐帧定量 · 视野 1/1")
                    started.set()
                    if not self.server.cancelled.wait(5):
                        raise RuntimeError("cancel was not delivered")
                progress(n, total, msg)

            return real_apply(root, options, notify, stopped)

        with patch.object(simple_review_apply, "apply", paused_apply):
            first = self.send("apply", payload, code=202)
            self.assertTrue(started.wait(5))
            job = first["job"]
            duplicate = self.send("apply", payload, code=202)
            self.assertEqual(duplicate["job"], job)
            active = self.send("status")
            self.assertEqual((active["completed"], active["total"]), (2, 3))
            self.assertIn("定量", active["countLabel"])
            self.send("apply", settings(), code=409)
            self.send("window-preview", {}, code=409)
            self.send("cancel", {"job": True}, code=400)
            self.send("cancel", {"job": job + 1}, code=409)
            self.send("cancel", {"job": job}, route=second_route, code=409)
            self.assertFalse(self.server.cancelled.is_set())
            self.assertEqual(self.send("cancel", {"job": job})["status"], "cancelling")
            self.finished("cancelled")
        self.assertFalse(list(self.base.glob("*.running")))
        self.send("cancel", {"job": job}, code=409)
        retry = self.send("apply", payload, code=202)
        self.assertGreater(retry["job"], job)
        self.assertFalse(self.server.cancelled.is_set())
        done = self.finished("done")
        self.assertEqual(self.send("apply", payload), done)
        self.assertEqual(self.callbacks[-1]["status"], "done")
        output = self.callbacks[-1]["output"]
        cfg = load_project(output).study["simpleAnalysis"]
        self.assertEqual(cfg["excludedIds"], {KEY: [B]})
        self.assertEqual(done["url"], self.server._url(output, "单球原图与轨迹.html"))
        output.rename(self.base / "moved-output")
        replacement = self.send("apply", payload, code=202)
        self.assertGreater(replacement["job"], retry["job"])
        self.assertNotEqual(self.finished("done")["url"], done["url"])
        self.assertTrue((self.callbacks[-1]["output"] / "data/study.js").is_file())

    def test_busy_desktop_failed_job_and_resubmission_release_the_lock(self):
        payload = settings(clearOnly=True)
        with self.server.task_lock:
            self.send("apply", payload, code=409)
        self.assertEqual(self.send("status")["status"], "idle")
        with patch.object(simple_review_apply, "apply", side_effect=FileNotFoundError("缺少原图")):
            first = self.send("apply", payload, code=202)
            self.assertIn("缺少原图", self.finished("error")["message"])
        retry = self.send("apply", payload, code=202)
        self.assertGreater(retry["job"], first["job"])
        self.finished("done")


if __name__ == "__main__":
    unittest.main()
