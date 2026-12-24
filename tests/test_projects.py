"""Project directory, copy, index and desktop routing contracts."""

import json
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio import __version__
from guvstudio.core.models import Cancelled
from guvstudio.desktop.projects import ProjectBrowser
from guvstudio.project.files import copy_project
from guvstudio.project.manifest import (
    discover,
    inspect_project,
    project_location,
    saved_settings,
    write_manifest,
)
from guvstudio.project.share import archive
from guvstudio.project.staging import staged_directory


def create(root, name, stage, *, legacy=False):
    sub = root / name
    (sub / "data").mkdir(parents=True)
    (sub / "data/study.js").write_text('throw new Error("never run during indexing")', "utf8")
    for file in ("index.html", "单球原图与轨迹.html", "GUV预览.html"):
        (sub / file).touch()
    if stage == "confirmed":
        (sub / "正式统计").mkdir()
        (sub / "正式统计/index.html").touch()
        (sub / "正式统计/统计设置.json").write_text("{}", "utf8")
    metadata = dict(
        inputs=[dict(path="sample_" + stage + ".tif")],
        cohorts=[dict(frame_methods=["a", "b"], tracking_summary={"located": 3})],
    )
    study = dict(
        study="original-id",
        simpleAnalysis=dict(stage=stage),
        smartAnalysis={},
        fields=[{"frames": [{"objects": ["a", None, "b"]}, {"objects": ["c"]}]}],
    )
    if legacy:
        metadata.update(simple_analysis=study["simpleAnalysis"], smart_analysis={})
        (sub / "分析参数.json").write_text(json.dumps(metadata), "utf8")
        (sub / "智能分析记录.json").write_text(json.dumps(dict(study="prior-id")), "utf8")
    else:
        write_manifest(sub, study, metadata)
    return sub


class ProjectFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_legacy_and_current_metadata_do_not_parse_study(self):
        a = create(self.root, "试跑_20261201", "trial", legacy=True)
        b = create(self.root, "已改名", "confirmed")
        c = create(self.root, "第三组", "review")
        (self.root / "images").mkdir()
        create(self.root, ".GUV-test.running", "review")
        self.assertEqual(project_location(b / "正式统计/index.html"), (b, True))
        for p in [b, b / "results", b / "data/study.js", b / "分析参数.json", b / "单球原图与轨迹.html"]:
            self.assertEqual(project_location(p), (b, False))
        self.assertEqual(saved_settings(b)["study"], "original-id")
        self.assertEqual(saved_settings(a)["study"], "prior-id")
        items = discover(self.root)
        self.assertEqual(len(items), 3)
        self.assertEqual([p.root for p in items if p.matches("SAMPLE 20261201", "trial")], [a])
        self.assertEqual([p.root for p in items if p.has_report], [b])
        self.assertEqual([p.root for p in items if p.stage == "review"], [c])
        self.assertTrue(all((p.frames, p.observations) == (2, 3) for p in items))
        self.assertEqual(
            json.loads((c / "分析参数.json").read_text("utf8"))["project_info"]["appVersion"], __version__
        )
        self.assertEqual(discover(self.root, lambda: True), [])

    def test_unknown_batch_task_fails_without_running_analysis(self):
        from guvstudio.batch import batch

        job = self.root / "job.json"
        report = self.root / "job" / "report.json"
        job.write_text(
            json.dumps({"task": "misspelled", "report": str(report), "sources": [], "options": {}}),
            "utf-8-sig",
        )
        with patch("guvstudio.pipeline.runner.run", side_effect=AssertionError("incorrectly ran analysis")):
            self.assertEqual(batch(job), 1)
        status = json.loads(report.read_text("utf8"))
        self.assertFalse(status["ok"])
        self.assertIn("misspelled", status["traceback"])
        self.assertFalse(list(report.parent.glob("*.tmp")))

    def test_missing_files_and_invalid_metadata_visible(self):
        a = create(self.root, "A", "confirmed")
        (a / "正式统计/index.html").unlink()
        self.assertEqual(inspect_project(a).stage, "partial")
        b = create(self.root, "B", "review")
        (b / "分析参数.json").write_text("[]", "utf8")
        self.assertEqual(inspect_project(b).stage, "partial")
        self.assertEqual(len(discover(self.root)), 2)
        self.assertFalse(inspect_project(b).has_report)

    def test_staging_is_private_and_no_partial_publication(self):
        for status in ["cancelled", "error", "preview"]:
            final = self.root / status
            with self.subTest(status=status):

                def run():
                    with staged_directory(final, lambda: None, publish=status != "preview") as stage:
                        self.assertEqual(stage.parent, self.root)
                        (stage / "sample").write_bytes(b"partial")
                        if status == "error":
                            raise OSError("write error")
                        if status == "cancelled":
                            raise Cancelled()

                if status == "preview":
                    run()
                else:
                    self.assertRaises(OSError if status == "error" else Cancelled, run)
                self.assertFalse(final.exists())
                self.assertFalse(list(self.root.iterdir()))

    @unittest.skipUnless(sys.platform == "win32", "Windows folder inheritance")
    def test_published_folder_uses_normal_inheritance_only_for_new_results(self):
        from guvstudio.project import staging

        final = self.root / "正常项目"
        with patch.object(staging.tempfile, "mkdtemp", wraps=tempfile.mkdtemp) as private:
            with staged_directory(final, lambda: None) as stage:
                self.assertFalse(stage.name.startswith("."))
                self.assertTrue(stage.name.endswith(".running"))
                (stage / "数据.csv").write_bytes(b"saved")
                self.assertFalse(final.exists())
            private.assert_not_called()
            self.assertEqual((final / "数据.csv").read_bytes(), b"saved")
            with staged_directory(self.root / "preview", lambda: None, publish=False) as stage:
                private.assert_called_once()
                self.assertTrue(stage.is_dir())
            self.assertFalse(stage.exists())
        self.assertEqual(list(self.root.iterdir()), [final])

    def test_same_name_race_and_retry(self):
        final = self.root / "report"
        foreign = self.root / ".GUV-foreign.running"
        foreign.mkdir()

        def save():
            with staged_directory(final, lambda: None) as stage:
                (stage / "value").write_bytes(b"one")

        save()
        self.assertRaises(FileExistsError, save)
        with staged_directory(
            final, lambda: None, accept_existing=lambda p: (p / "value").read_bytes() == b"one"
        ) as stage:
            (stage / "value").write_bytes(b"two")
        self.assertEqual((final / "value").read_bytes(), b"one")
        self.assertEqual({final, foreign}, set(self.root.iterdir()))

    def test_copy_independence_and_archive_ignore_incomplete_subtrees(self):
        source = self.root / "source"
        source.mkdir()
        (source / "memo.txt").write_bytes(b"keep")
        partial = source / ".GUV-temp.running"
        partial.mkdir()
        (partial / "partial.txt").write_bytes(b"ignore")
        dest = self.root / "copy"
        with staged_directory(dest, lambda: None) as stage:
            copy_project(source, stage, lambda: None)
        self.assertEqual([p.name for p in dest.iterdir()], ["memo.txt"])
        (dest / "memo.txt").write_bytes(b"new")
        self.assertEqual((source / "memo.txt").read_bytes(), b"keep")
        with ZipFile(archive(source)) as z:
            self.assertEqual(z.namelist(), ["source/memo.txt"])
        self.assertRaises(ValueError, copy_project, source, source / "embedded", lambda: None)

    def test_cancel_midway_through_large_copy(self):
        src = self.root / "src"
        src.mkdir()
        with (src / "image").open("wb") as out:
            out.truncate(12 * 1024**2)
        dest = self.root / "dest"

        def save():
            with staged_directory(dest, lambda: None) as stage:

                def check():
                    if (stage / "image").is_file():
                        raise Cancelled()

                copy_project(src, stage, check)

        self.assertRaises(Cancelled, save)
        self.assertEqual(list(self.root.iterdir()), [src])
        self.assertEqual((src / "image").stat().st_size, 12 * 1024**2)

    def test_no_overwrite_or_duplicate_when_sharing(self):
        root = self.root / "sample.v1"
        root.mkdir()
        (root / "review_marks.js").touch()
        (root / "notes").write_text("initial", "utf8")
        prior = self.root / "sample.v1.zip"
        prior.write_bytes(b"preserve")
        original = archive(root)
        self.assertEqual(original.name, "sample.v1 (2).zip")
        self.assertEqual(archive(root), original)
        (root / "notes").write_text("edited", "utf8")
        updated = archive(root)
        self.assertEqual(updated.name, "sample.v1 (3).zip")
        self.assertEqual(archive(root), updated)
        with ZipFile(original) as z:
            self.assertEqual(z.read("sample.v1/notes"), b"initial")
        with ZipFile(updated) as z:
            self.assertEqual(z.read("sample.v1/notes"), b"edited")
        self.assertEqual(prior.read_bytes(), b"preserve")
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_link_in_project_does_not_export_other_files(self):
        original = self.root / "private.txt"
        original.write_bytes(b"private")
        folder = self.root / "folder"
        folder.mkdir()
        with patch.object(Path, "is_junction", lambda p: p.name == "shortcut"):
            (folder / "shortcut").mkdir()
            self.assertRaises(ValueError, archive, folder)
        self.assertFalse((self.root / "folder.zip").exists())
        self.assertEqual(original.read_bytes(), b"private")

    def test_project_picker_tk_search_refresh_and_report(self):
        a = create(self.root, "draft", "review")
        b = create(self.root, "stats", "confirmed")
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        opened = []
        dialog = ProjectBrowser(root, self.root, opened.append)

        def wait():
            deadline = time.monotonic() + 6
            while dialog.loading and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            root.update()
            self.assertFalse(dialog.loading)

        wait()
        self.assertEqual(len(dialog.visible), 2)
        dialog.query.set("draft")
        self.assertEqual(dialog.active().root, a)
        self.assertTrue(dialog.report.instate(["disabled"]))
        dialog.query.set("no record")
        self.assertFalse(dialog.active())
        self.assertTrue(dialog.primary.instate(["disabled"]))
        dialog.query.set("")
        dialog.category.set("已确认")
        dialog.refresh()
        dialog.refresh()
        wait()
        self.assertEqual(dialog.active().root, b)
        self.assertFalse(dialog.report.instate(["disabled"]))
        dialog.report.invoke()
        self.assertEqual(opened, [b / "正式统计"])
        self.assertFalse(dialog.winfo_exists())


if __name__ == "__main__":
    unittest.main()
