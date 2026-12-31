"""Desktop review must consume JSON while the offline copy stays self-contained."""

import json
import re
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from guvstudio.project.study import read_study, write_study
from guvstudio.project.templates import VIEWER
from guvstudio.review.session import DesktopReviewServer


class TestStudyStream(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.study = self.root / "data" / "study.js"
        self.study.parent.mkdir()
        self.study.write_bytes(b"window.GUV_STUDY={};")
        (self.root / "分析参数.json").write_text('{"simple_analysis":{"stage":"review"}}', "utf8")
        self.server = DesktopReviewServer()
        self.addCleanup(self.server.close)
        page = self.server._url(self.root, "单球原图与轨迹.html")
        self.route = urlsplit(page).path
        self.base = self.route.rsplit("/", 1)[0] + "/"

    def request(self, suffix, method="GET"):
        connection = HTTPConnection("127.0.0.1", self.server.server.server_port, timeout=5)
        try:
            connection.request(method, self.base + suffix if suffix else self.route)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_desktop_defers_only_the_data_dependent_modules(self):
        html = self.request("")[2]
        initial = (VIEWER / "index.html").read_bytes()
        self.assertIn(b'<script src="control_help.js"', html)
        self.assertNotIn(b'<script src="data/study.js"', html)
        self.assertIn(b'<script data-guv-src="data/study.js"', html)
        scripts = re.findall(rb'<script (?:defer )?src="([^"]+\.js)"', initial)
        first_data = scripts.index(b"data/study.js")
        self.assertEqual(
            scripts[:first_data],
            [b"ui_words.js", b"review_words.js", b"ui_locale.js", b"control_help.js"],
        )
        for name in scripts[:first_data]:
            self.assertIn(b'src="' + name + b'"', html)
        self.assertEqual(
            re.findall(rb'(?<=data-guv-src=")[^"]+\.js', html), scripts[first_data:]
        )
        self.assertIn(b'<script src="data/study.js" defer>', initial)

    def test_streams_multiple_chunks_and_preserves_the_offline_data(self):
        data = dict(study="合成", fields=[dict(frames=[{"id": i, "note": "中文" * 55} for i in range(2500)])])
        write_study(self.study, data, lambda: None)
        original = self.study.read_bytes()
        status, headers, body = self.request("review-api/study")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(body), data)
        self.assertEqual(len(body), int(headers["Content-Length"]))
        status, headers, head = self.request("review-api/study", "HEAD")
        self.assertEqual((status, int(headers["Content-Length"]), head), (200, len(body), b""))
        self.assertEqual(self.request("data/study.js")[2], original)
        self.assertEqual(self.study.read_bytes(), original)

    def test_empty_marks_never_decode_observations_or_write_empty_locks(self):
        folder = self.root / "marks"
        name = '测试 "sample"'
        write_study(self.study, dict(version=2, study=name, fields=[]), lambda: None)
        with (
            patch("guvstudio.project.marks.local_folder", return_value=folder),
            patch("guvstudio.project.marks._index", side_effect=AssertionError("unexpected index")),
        ):
            for other in (False, True):
                if other:
                    folder.mkdir()
                    (folder / "elsewhere.json").write_text('{"study":"another study"}', "utf8")
                status, _, body = self.request("review-api/marks")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), dict(schema=1, study=name, notes=[], bookmarks=[]))
                self.assertEqual(folder.exists(), other)
                self.assertFalse(list(folder.glob("*.lock")))

    def test_legacy_large_marks_keep_same_key_and_validate_frame_and_id(self):
        from guvstudio.project.marks import access

        data = dict(study="legacy", fields=[
            dict(key="A", width=80, height=50, cohort=["missing"],
                 frames=[dict(sourceFrame=7, objects=[["seen"]]), dict(sourceFrame=8, objects=[])]),
            dict(key="B", width=80, height=50, frames=[dict(sourceFrame=4, objects=[["other"]])]),
        ])
        write_study(self.study, data, lambda: None)
        sample = dict(id="bookmark", field="A", sourceFrame=7, object="seen")
        change = dict(study="legacy", collection="bookmarks", put=[sample], remove=[])
        with (
            patch("guvstudio.project.marks.local_folder", return_value=self.root / "marks"),
            patch("guvstudio.project.marks._STREAM_AT", 0),
            patch("guvstudio.project.marks.read_study", side_effect=AssertionError("unexpected full load")),
        ):
            saved = access(self.root, change, loaded_study=data)
            self.assertEqual(json.loads(self.request("review-api/marks")[2]), saved)
            for bad in (dict(object="other"), dict(sourceFrame=4)):
                with self.assertRaises(ValueError):
                    access(self.root, dict(change, put=[dict(sample, **bad)]))
            saved = access(self.root, dict(change, put=[dict(sample, object="missing")]))
            self.assertEqual(saved["bookmarks"][0]["object"], "missing")
            self.assertEqual(access(self.root, loaded_study=data), saved)

    def test_simultaneous_notes_and_bookmarks_read_the_project_once(self):
        write_study(self.study, dict(study="simulated", fields=[]), lambda: None)
        (self.root / "复核意见与关键帧.json").write_text('{"schema":1,"study":"simulated"}', "utf8")

        def slow(path):
            time.sleep(0.15)
            return read_study(path)

        with (
            patch("guvstudio.project.marks.local_folder", return_value=self.root / "marks"),
            patch("guvstudio.project.marks.read_study", side_effect=slow) as read,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            responses = list(pool.map(self.request, ["review-api/marks"] * 2))
            self.assertEqual([r[0] for r in responses], [200, 200])
            self.assertEqual(read.call_count, 1)

    def test_trial_marks_persist_native_sketch_and_validate_image_bounds(self):
        from guvstudio.project.marks import access

        sample = dict(study="sample", fields=[dict(key="01_00", width=30, height=20,
            frames=[dict(sourceFrame=4, objects=[["01_00_G01"]])])])
        write_study(self.study, sample, lambda: None)
        initial = self.study.read_bytes()
        mark = dict(id="trial-check-x", field="01_00", frame=1, sourceFrame=4, object="01_00_G01",
                    reviewer="test", type="轮廓偏差", x=8, y=6, sketch=[1, 4, 7, 10, 9, 6])
        def save(note):
            return access(self.root, dict(study="sample", collection="notes", put=[note], remove=[]))

        with patch("guvstudio.project.marks.local_folder", return_value=self.root / "marks"):
            save(mark)
            self.assertEqual(access(self.root)["notes"][0]["sketch"], mark["sketch"])
            for invalid in ([1, 2], [0, 0, 2, 3, 7, 20], [30, 0, 2, 4, 3, 5], [1, 1, 2, 2, 3, float("nan")]):
                with self.assertRaises(ValueError):
                    save(dict(mark, sketch=invalid))
            self.assertEqual(access(self.root)["notes"][0]["sketch"], mark["sketch"])
            extra = dict(mark, type="误检", id="trial-check-false")
            del extra["sketch"]
            self.assertEqual(save(extra)["notes"][1]["type"], "误检")
        self.assertEqual(self.study.read_bytes(), initial)

    def test_legacy_wrapping_and_interrupted_copy(self):
        self.study.write_text('  window.GUV_STUDY = {"study":"旧版"} \n', encoding="utf-8-sig")
        self.assertEqual(json.loads(self.request("review-api/study")[2]), dict(study="旧版"))
        self.study.write_bytes(b'window.GUV_STUDY={"fields":[')
        self.assertEqual(self.request("review-api/study")[0], 422)
        self.study.unlink()
        self.assertEqual(self.request("review-api/study")[0], 503)
