"""The offline transport must not change measurements, scripts or the source project."""

import base64
import gzip
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from guvstudio.library.results import _allowed
from guvstudio.project import offline
from guvstudio.project.share import archive
from guvstudio.project.study import write_study
from guvstudio.project.templates import TEMPLATES, VIEWER, install_current_templates


class OfflineLargeStudy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "项目"
        (self.root / "data").mkdir(parents=True)
        self.study = self.root / "data/study.js"
        self.model = {"study": "标记", "fields": [
            {"key": "01_00", "frames": [{"sourceFrame": i, "objects": [{"n": i, "area": i * 1.1}]} for i in range(51)]}
        ]}
        (self.root / "分析参数.json").write_text('{"simple_analysis":{"stage":"review"}}', "utf8")
        install_current_templates(self.root)
        self.check = lambda: None

    def decode(self, parts):
        values = []
        for name, content in parts:
            self.assertTrue(_allowed(name))
            match = re.fullmatch(rb'window.GUV_OFFLINE_PART="([A-Za-z0-9+/=]+)";\n', content)
            self.assertIsNotNone(match)
            values.append(base64.b64decode(match[1], validate=True))
        return gzip.decompress(b"".join(values))

    def test_small_projects_remain_direct(self):
        write_study(self.study, self.model, self.check)
        self.assertFalse((self.root / offline.PART_DIR).exists())
        self.assertEqual((self.root / "单球原图与轨迹.html").read_bytes(), (VIEWER / "index.html").read_bytes())
        self.assertEqual(offline.desktop_auxiliary(b"same", self.root), b"same")

    @patch.object(offline, "LIMIT", 1)
    @patch.object(offline, "PART_BYTES", 71)
    def test_all_offline_entries_and_source_bytes(self):
        write_study(self.study, self.model, self.check)
        parts = [(path.relative_to(self.root).as_posix(), path.read_bytes())
                 for path in sorted((self.root / offline.PART_DIR).glob("*.js"))]
        self.assertGreater(len(parts), 2)
        data = self.decode(parts)
        self.assertEqual(json.loads(data), self.model)
        self.assertEqual(self.study.read_bytes().strip(), b"window.GUV_STUDY=" + data + b";")
        for name in ("单球原图与轨迹.html", *offline.AUXILIARY):
            previous = (VIEWER / TEMPLATES[name]).read_bytes()
            original = re.findall(rb'<script (?:defer )?src="([^"]+\.js)"', previous)
            actual = (self.root / name).read_bytes()
            self.assertNotRegex(actual, rb'<script (?:defer )?src="data/study\.js"')
            self.assertIn(f"startOfflineStudy({len(data)},{len(parts)});".encode(), actual)
            self.assertEqual(re.findall(rb'data-guv-src="([^"]+\.js)"', actual),
                             original[original.index(b"data/study.js") + 1 :], name)
            self.assertEqual(offline.offline_html(actual, (len(data), len(parts))), actual)
        self.assertFalse(_allowed("data/offline/extra.js"))
        self.assertFalse(_allowed("data/offline/000001.js.old"))

    @patch.object(offline, "LIMIT", 1)
    def test_desktop_auxiliary_streams_the_original_without_side_files(self):
        self.study.write_bytes(b'window.GUV_STUDY={"fields":[]};')
        for name in offline.AUXILIARY:
            page = offline.desktop_auxiliary((VIEWER / name).read_bytes(), self.root)
            self.assertIn(b'startStudyPage(() => fetch("review-api/study"', page)
            self.assertNotIn(b'src="data/study.js"', page)

    @patch.object(offline, "LIMIT", 1)
    @patch.object(offline, "PART_BYTES", 125)
    def test_zip_of_an_older_project_is_self_contained(self):
        # No old offline parts should be propagated into the new export.
        self.study.write_bytes(b'window.GUV_STUDY=' + json.dumps(self.model).encode() + b';')
        stored = self.root / offline.PART_DIR / "999999.js"
        stored.parent.mkdir()
        stored.write_text("old", "utf8")
        original = (self.root / "单球原图与轨迹.html").read_bytes()
        with patch("guvstudio.project.marks.snapshot", return_value=None):
            target = archive(self.root)
        with ZipFile(target) as z:
            self.assertNotIn("项目/data/offline/999999.js", z.namelist())
            names = sorted(n for n in z.namelist() if n.startswith("项目/data/offline/"))
            self.assertGreater(len(names), 1)
            data = self.decode([(name.split("/", 1)[1], z.read(name)) for name in names])
            self.assertEqual(json.loads(data), self.model)
            self.assertIn(b'id="offline-study"', z.read("项目/单球原图与轨迹.html"))
        self.assertEqual(stored.read_text("utf8"), "old")
        self.assertEqual((self.root / "单球原图与轨迹.html").read_bytes(), original)

    @patch.object(offline, "LIMIT", 1)
    def test_cancellation_propagates_before_publication(self):
        self.study.write_bytes(b'window.GUV_STUDY={"fields":[]};')
        def stop():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            offline.prepare_offline(self.root, stop)
        self.assertFalse((self.root / offline.PART_DIR).exists())
