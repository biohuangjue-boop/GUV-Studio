"""Synthetic snapshots exercising both review stages, verification and retry."""

import csv
import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

from guvstudio.library import results as r


class LibraryResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "分析"
        self.library = base / "GUV-Library"
        self.local = base / "下载"
        for p in self.root, self.library, self.local:
            p.mkdir()
        self.meta = dict(
            project_info=dict(
                stage="review", study="S", appVersion="1.57.5", frameCounts=[2], observations=2
            ),
            simple_analysis=dict(stage="review", trackingFit="recommended"),
            cohorts=[dict(field="01_00", spatial_unit="px", quantified_channels=[dict(id=1, name="GFP")])],
            inputs=[dict(path="input.czi")],
        )
        self.save_meta()
        self.write(r.STUDY, 'window.GUV_STUDY = {"study":"S"};')
        self.write(r.REVIEW, "review")
        self.write(r.MULTI, "多通道荧光")
        self.write("frames/01_00/00001_c1.webp", "display")
        self.write("results/成像参数.csv", "通道名,曝光时间(ms)\nGFP,20\nGFP,20\n")
        self.write("input.czi", "original")
        self.write("results/个人笔记.csv", "notes")
        self.write("data/overrides.js", "test")
        self.write("正式统计/index.html", "old")
        header = [str(index) for index in range(44)]
        header[6] = "GUV 编号"

        def make_row(frame, d):
            row = [""] * 44
            row[2:7] = ["视野A", frame, frame, "", "01_00_G001"]
            row[11:13] = [20, 314]
            row[22] = "px"
            row[39:41] = [50, d]
            return row

        with (self.root / r.DETAIL).open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows([header, make_row(1, 10), make_row(2, 14)])

    def write(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf8")

    def save_meta(self):
        self.write(r.MANIFEST, json.dumps(self.meta, ensure_ascii=False))

    def formal(self):
        self.meta["project_info"]["stage"] = self.meta["simple_analysis"]["stage"] = "confirmed"
        self.save_meta()
        self.write(r.SETTINGS, json.dumps(dict(study="S", stage="confirmed")))
        self.write(r.FORMAL + "入选多通道荧光.csv", "GFP")
        self.write(r.COUNTS, "视野编号,原始帧,入选数\n01_00,1,0\n01_00,2,1\n")
        self.write(
            r.SELECTED,
            "视野编号,原始帧,尺寸单位,实测等效直径,实测截面积,GUV编号\n01_00,2,px,14,50,01_00_G001\n",
        )
        self.write(r.GROUP, "视野编号,原始帧,通道编号,入选数\n01_00,1,1,0\n01_00,2,1,1\n")

    def test_draft_archive_restore_idempotent_and_private(self):
        info = r.inspect_result(self.root / r.REVIEW)
        self.assertEqual((info["stage"], info["observations"], info["selected"]), ("review", 2, None))
        self.assertEqual(info["summary"][0]["diameter"], 12)
        self.assertEqual(info["acquisition"]["GFP"]["曝光时间(ms)"], ["20"])
        self.assertEqual(info["channels"], ["GFP"])
        self.assertNotIn(str(self.root), json.dumps(info, ensure_ascii=False))
        archived = r.archive_result(self.root, self.library)
        self.assertEqual(archived, r.archive_result(self.root, self.library))
        self.assertEqual(len(list((self.library / "assets").iterdir())), 1)
        restored = r.restore_result(self.library, archived, self.local)
        self.assertEqual(r.inspect_result(restored), info)
        self.assertNotEqual(restored, r.restore_result(self.library, archived, self.local))
        for excluded in ("input.czi", "results/个人笔记.csv", "data/overrides.js", "正式统计/index.html"):
            self.assertFalse((restored / excluded).exists())
        self.assertTrue((restored / "frames/01_00/00001_c1.webp").exists())
        self.assertEqual((restored / r.DETAIL).read_bytes(), (self.root / r.DETAIL).read_bytes())

    def test_confirmed_uses_selected_measured_only(self):
        self.formal()
        info = r.archive_result(self.root, self.library)
        self.assertEqual((info["stage"], info["observations"], info["selected"]), ("confirmed", 2, 1))
        field = info["summary"][0]
        self.assertEqual((field["diameterCount"], field["diameter"], field["unit"]), (1, 14, "px"))
        restored = r.restore_result(self.library, info, self.local)
        self.assertTrue((restored / r.GROUP).is_file())
        self.write(r.GROUP, "视野编号,原始帧,通道编号,入选数\n01_00,2,1,2\n")
        with self.assertRaises(ValueError):
            r.inspect_result(self.root)
        self.assertEqual(r.inspect_result(restored)["selected"], 1)

    def test_boundary_choice_and_missing_measurements(self):
        self.meta["cohorts"][0]["circle_size"] = True
        self.save_meta()
        self.assertEqual(r.inspect_result(self.root)["summary"][0]["diameter"], 20)
        self.meta["project_info"]["observations"] = 3
        self.save_meta()
        with self.assertRaises(ValueError):
            r.inspect_result(self.root)

    def test_counts_are_not_enough_to_validate_selection(self):
        self.formal()
        self.write(r.SELECTED, (self.root / r.SELECTED).read_text("utf8").replace("G001", "G002"))
        with self.assertRaises(ValueError):
            r.inspect_result(self.root)

    def test_changed_summary_does_not_publish_restored_project(self):
        info = r.archive_result(self.root, self.library)
        info["summary"][0]["diameter"] += 2
        with self.assertRaises(ValueError):
            r.restore_result(self.library, info, self.local)
        self.assertEqual(list(self.local.iterdir()), [])

    def test_concurrent_identical_writes_share_one_snapshot(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(lambda _: r.archive_result(self.root, self.library), range(2)))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(len(list((self.library / "assets").iterdir())), 1)

    def test_private_path_split_across_study_blocks_never_leaves_local_machine(self):
        start = 'window.GUV_STUDY = {"source":"'
        self.write(r.STUDY, start + " " * (r.CHUNK - len(start) - 2) + 'C:\\\\private\\\\input.czi"};')
        with self.assertRaises(ValueError):
            r.archive_result(self.root, self.library)
        self.assertEqual(list(self.library.iterdir()), [])

    def test_no_local_sources_or_untrusted_archives(self):
        self.meta["inputs"][0]["path"] = "C:\\private\\in.czi"
        self.save_meta()
        with self.assertRaises(ValueError):
            r.archive_result(self.root, self.library)
        with self.assertRaises(ValueError):
            r.restore_result(self.library, {"archiveId": "../raw"}, self.local)
        for path in (
            "../myfile.txt",
            "/absolute.txt",
            "frames/../../private.csv",
            "data/study.js:ads",
            "a.exe",
        ):
            archive = self.local / "test.zip"
            with ZipFile(archive, "w") as z:
                z.writestr(path, b"bad")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            out = self.library / "assets" / digest / "project.zip"
            out.parent.mkdir(parents=True)
            archive.rename(out)
            with self.assertRaises(ValueError):
                r.restore_result(self.library, dict(archiveId=digest, bytes=out.stat().st_size), self.local)
            self.assertEqual(list(self.local.iterdir()), [])

    def test_retry_and_damage_detection(self):
        def interrupt(done, total, msg):
            if "传输" in msg:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            r.archive_result(self.root, self.library, progress=interrupt)
        self.assertEqual(list((self.library / "assets").iterdir()), [])
        info = r.archive_result(self.root, self.library)
        stored = self.library / "assets" / info["archiveId"] / "project.zip"
        stored.write_bytes(b"x" * info["bytes"])
        with self.assertRaises(ValueError):
            r.restore_result(self.library, info, self.local)
        self.assertEqual(list(self.local.iterdir()), [])
        with self.assertRaises(ValueError):
            r.archive_result(self.root, self.library)
        self.assertEqual(stored.read_bytes(), b"x" * info["bytes"])


if __name__ == "__main__":
    unittest.main()
