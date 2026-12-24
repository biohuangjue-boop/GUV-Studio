"""Synthetic desktop contracts for versioned, per-user review drafts."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import ProxyHandler, Request, build_opener

from guvstudio.review import drafts
from guvstudio.review.session import DesktopReviewServer


class ReviewDrafts(unittest.TestCase):
    def setUp(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        self.home = Path(empty.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.home / "account-a"))
        env.start()
        self.addCleanup(env.stop)
        self.project = self.make_project("试跑")
        self.opener = build_opener(ProxyHandler({}))
        self.value = dict(
            draft=dict(
                ranges={"µm": [3, 20]},
                clearOnly=True,
                trackingFit="recommended",
                regionWidths=[2, 1.5, 0.5],
                cohort=dict(mode="reference", frames={"A": 2}),
            ),
            manual=dict(
                includedIds={"A": ["G1"]}, excludedIds={"A": ["G2"]}, excludedObservations={"A": ["2:G1"]}
            ),
            event=dict(change=10, gap=15, minFrames=2, overlap=25),
        )

    def make_project(self, name):
        root = self.home / name
        (root / "data").mkdir(parents=True)
        (root / "data/study.js").write_text('window.GUV_STUDY={"study":"synthetic"};', "utf8")
        (root / "分析参数.json").write_text('{"simple_analysis":{"stage":"review"}}', "utf8")
        return root

    def session(self):
        server = DesktopReviewServer()
        self.addCleanup(server.close)
        url = server._url(self.project, "单球原图与轨迹.html")
        return server, urljoin(url, "review-api/draft")

    def send(self, url, body=None, origin=None):
        req = Request(url)
        if body is not None:
            req.data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        if origin:
            req.add_header("Origin", origin)
        with self.opener.open(req, timeout=5) as result:
            return json.load(result)

    def test_private_desktop_restart_and_discard(self):
        a, url = self.session()
        notifications = []
        a.on_draft = lambda *args: notifications.append(args)
        before = self.send(url)
        self.assertEqual(before["value"], {})
        posted = dict(before, value=self.value)
        with self.assertRaises(HTTPError) as err:
            self.send(url, posted)
        self.assertEqual(err.exception.code, 403)
        self.assertEqual(self.send(url, posted, a.origin), {"revision": 1})
        self.assertEqual(notifications, [(self.project.resolve(), self.value)])
        b, new = self.session()
        self.assertNotEqual(a.origin, b.origin)
        restored = self.send(new)
        self.assertEqual(restored["value"], self.value)
        with self.opener.open(urljoin(new, "../review_flow.js"), timeout=5) as js:
            source = js.read().decode()
        prefix = source.splitlines()[1]
        seed = json.loads(
            json.loads(prefix.removeprefix("window.GUVDraftSeed=JSON.parse(").removesuffix(");"))
        )
        self.assertEqual(seed, restored)
        self.assertNotIn(str(self.home), source)
        self.assertEqual(self.send(new, dict(restored, value={}), b.origin), {"revision": 2})
        with self.assertRaises(HTTPError) as err:
            self.send(url, posted, a.origin)
        self.assertEqual(err.exception.code, 409)
        self.assertEqual(drafts.read_draft(self.project), {})
        self.assertEqual(
            sorted(p.name for p in self.project.rglob("*")), ["data", "study.js", "分析参数.json"]
        )

    def test_scope_and_validation(self):
        info = drafts.snapshot(self.project)
        for value in [
            {"next": "other.html"},
            {"manual": dict(self.value["manual"], excludedIds={"A": [42]})},
            {"event": {"change": -1}},
            {"draft": dict(self.value["draft"], regionWidths=[0.1, 1, 2])},
            {"draft": dict(self.value["draft"], path="untrusted")},
        ]:
            with self.assertRaises(ValueError):
                drafts.save(self.project, dict(info, value=value))
        drafts.save(self.project, dict(info, value=self.value))
        self.assertEqual(drafts.read_draft(self.project), self.value)
        self.assertEqual(drafts.read_draft(self.make_project("已确认")), {})
        with patch.dict(os.environ, LOCALAPPDATA=str(self.home / "account-b")):
            self.assertEqual(drafts.read_draft(self.project), {})
        old = drafts.snapshot(self.project)
        (self.project / "data/study.js").write_text('window.GUV_STUDY={"study":"version2"};', "utf8")
        self.assertEqual(drafts.read_draft(self.project), {})
        with self.assertRaises(drafts.StaleDraft):
            drafts.save(self.project, old)
