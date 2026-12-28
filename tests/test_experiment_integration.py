"""Review ↔ project library ↔ derived results, using only small synthetic frames."""

import json
import os
import shutil
import sys
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.api import analyze, apply, archive, load_project
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.library import Library, experiment, results
from guvstudio.library.session import Workspace
from guvstudio.review.session import DesktopReviewServer

DATA = dict(
    project="合成数据回归",
    experiment="圆形序列",
    author="示例甲",
    date="2025-06-05",
    template=dict(
        schema="guv.experiment.v1",
        timing=dict(start="09:11", timezone="+08:00", interval="0.25", unit="s"),
        dyes=[dict(channel="灰度", target="边界")],
        osmotic=[dict(side="内部", unit="mOsm/kg", value="0"), dict(side="外部", unit="mOsm/L")],
    ),
)


class ExperimentIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(root / "profile"))
        env.start()
        cls.addClassCleanup(env.stop)
        paths = []
        for t in range(4):
            frame = np.zeros((240, 320), np.uint16)
            for x, y, r in [(60, 60, 24), (175, 60, 30), (205, 175, 33)]:
                cv2.circle(frame, (x + t, y), r, 2000, 3)
            path = root / f"image{t}.png"
            cv2.imencode(".png", cv2.GaussianBlur(frame, (5, 5), 1))[1].tofile(path)
            paths.append(path)
        info, errors = inspect_inputs(paths, series=True)
        if errors:
            raise AssertionError(errors)
        cls.source = analyze(
            [info[0].source], {"px": [0, 0]}, root, workers=1, clear_only=False, stability="off"
        )

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.project = shutil.copytree(self.source, self.base / self.source.name)
        self.server = DesktopReviewServer()
        self.addCleanup(self.server.close)

    def request(self, body=None, *, project=None, expected=200):
        url = urlsplit(self.server._url(project or self.project, "单球原图与轨迹.html"))
        path = url.path.rsplit("/", 1)[0] + "/review-api/experiment"
        conn = HTTPConnection(url.hostname, url.port, timeout=6)
        try:
            headers = {"Origin": self.server.origin, "Content-Type": "application/json"}
            if body is None:
                conn.request("GET", path, headers=headers)
            else:
                conn.request("POST", path, json.dumps(body, ensure_ascii=False).encode("utf8"), headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, expected, result)
            return result
        finally:
            conn.close()

    def save(self, data=DATA, base=None, *, project=None):
        return self.request(dict(action="save", base=base, data=data), project=project)["record"]

    def workspace(self):
        space = Workspace(Library(self.base), self.project, self.base / "取回", "示例甲")
        self.addCleanup(space.close)
        return space

    def job(self, space, expected="done", **body):
        reply = space.call(body)
        deadline = time.monotonic() + 15
        while reply["status"] == "running":
            if time.monotonic() > deadline:
                self.fail("Library operation timed out")
            time.sleep(0.01)
            reply = space.call(dict(action="status", job=reply["job"]))
        self.assertEqual(reply["status"], expected, reply)
        return reply

    def test_review_saves_validates_stale_tabs_and_notifies_desktop(self):
        self.assertEqual(self.request(), dict(record=None, canArchive=False))
        opened = []
        self.server.on_library = opened.append
        command = dict(action="save", base=None, data=DATA)
        with self.server.task_lock:
            self.request(command, expected=409)
        self.assertIsNone(experiment.load(self.project))
        self.request(dict(command, origin={}), expected=422)
        first = self.save()
        self.assertEqual(self.request(), dict(record=first, canArchive=True))
        self.request(command, expected=409)
        self.request(dict(action="library", base=None), expected=409)
        self.assertEqual(opened, [])
        self.request(dict(action="library", base=first["version"]))
        self.assertEqual(opened, [self.project])
        self.request(dict(command, base=first["version"], data=dict(DATA, template={})), expected=422)
        self.assertEqual(experiment.load(self.project), first)

    def test_library_binds_selected_branch_and_reopens_the_restored_copy(self):
        first = self.save()
        space = self.workspace()
        opened = []
        space.on_review = opened.append
        state = space.call(dict(action="list"))
        self.assertTrue(state["canOpenReview"])
        self.assertEqual(state["pendingRecord"], first)
        command = dict(action="save", parent=None, data=dict(DATA, notes="归档版"), attach="pending")
        self.job(space, expected="error", **command, bindBase=None)
        self.assertEqual(space.library.list_records(), [])
        saved = self.job(space, **command, bindBase=first["version"])
        self.assertFalse(saved.get("warning"))
        record = saved["record"]
        bound = self.request()["record"]
        self.assertEqual(bound["parent"], first["version"])
        self.assertEqual(bound["origin"]["version"], record["version"])
        self.assertEqual(bound["data"], record["data"])
        with self.assertRaises(ValueError):
            space.call(dict(action="review", job=saved["job"]))
        # The same image snapshot can carry different text on different branches.
        second = self.job(
            space,
            action="save",
            parent=record["version"],
            attach="inherit",
            data=dict(record["data"], author="示例乙", notes="补充版"),
        )["record"]
        self.assertEqual(second["result"]["archiveId"], record["result"]["archiveId"])
        restored = self.job(space, action="restore", version=second["version"])
        output = Path(restored["output"])
        self.assertNotEqual(output, self.project)
        self.assertEqual(results.inspect_result(output), results.inspect_result(self.project))
        with self.assertRaises(ValueError):
            space.call(dict(action="review", job=saved["job"]))
        space.call(dict(action="review", job=restored["job"]))
        self.assertEqual(opened, [output])
        current = self.request(project=opened[0])["record"]
        self.assertEqual(current["data"], second["data"])
        self.assertEqual(
            current["origin"],
            dict(libraryId=space.library.library_id, recordId=second["recordId"], version=second["version"]),
        )
        self.assertEqual(self.request()["record"], bound)
        self.assertEqual(space.library.get(record["version"]), record)

    def test_later_local_edit_during_transfer_is_not_overwritten(self):
        first = self.save()
        space = self.workspace()
        real_archive = results.archive_result

        def during_transfer(*args, **kwargs):
            snapshot = real_archive(*args, **kwargs)
            self.save(dict(DATA, notes="复核期间新改动"), first["version"])
            return snapshot

        with patch.object(results, "archive_result", side_effect=during_transfer):
            result = self.job(
                space, action="save", parent=None, data=DATA, attach="pending", bindBase=first["version"]
            )
        self.assertTrue(result["warning"])
        self.assertEqual(space.library.get(result["record"]["version"]), result["record"])
        self.assertEqual(self.request()["record"]["data"]["notes"], "复核期间新改动")

    def test_confirm_reuse_and_changed_metadata_never_replace_other_versions(self):
        source_measurements = (self.project / "data/study.js").read_bytes()
        first = self.save()
        confirm = dict(action="confirm")
        original = apply(self.project, confirm)
        self.assertEqual(original, apply(self.project, confirm))
        self.assertEqual(self.request(project=original)["record"], first)
        self.assertEqual(load_project(original).study["simpleAnalysis"]["stage"], "confirmed")
        edited = self.save(dict(DATA, notes="独立复核"), first["version"], project=original)
        self.assertEqual(self.request()["record"], first)
        second = self.save(dict(DATA, notes="补充条件"), first["version"])
        updated = apply(self.project, confirm)
        self.assertNotEqual(original, updated)
        self.assertEqual(self.request(project=original)["record"], edited)
        self.assertEqual(self.request(project=updated)["record"], second)
        self.assertEqual(self.request()["record"], second)
        self.assertEqual((self.project / "data/study.js").read_bytes(), source_measurements)
        self.assertEqual(
            results.inspect_result(original)["observations"], results.inspect_result(updated)["observations"]
        )
        with ZipFile(archive(self.project)) as z:
            self.assertEqual(json.loads(z.read(self.project.name + "/experiment.json")), second)
            self.assertFalse(any(".experiment-history" in name for name in z.namelist()))


if __name__ == "__main__":
    unittest.main()
