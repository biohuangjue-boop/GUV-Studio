"""Exercise the desktop library bridge on loopback with an isolated synthetic share."""

import json
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.library import Library, session

DATA = dict(project="项目 A", experiment="模拟成像", author="甲", outcomes=[dict(name="数量", value="0")])
PENDING = dict(study="S", stage="review")
ARCHIVE = dict(PENDING, archiveId="a" * 64)


def save(author="甲", parent=None, attach="none"):
    return dict(action="save", data=dict(DATA, author=author), parent=parent, attach=attach)


class LibrarySessionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = Library(self.root)
        self.source = self.root / "模拟分析"
        self.source.mkdir()
        self.destination = self.root / "本机取回"
        self.authors = []
        self.server = session.DesktopLibrary()
        self.addCleanup(self.server.close)
        self.space = self.workspace()
        self.tab = self.open_tab(self.space)

    def workspace(self, source=None):
        return session.Workspace(
            Library(self.root), source, self.destination, "初始用户", self.authors.append
        )

    def open_tab(self, space):
        url = urlsplit(self.server.url(space))
        self.assertEqual(url.hostname, "127.0.0.1")
        self.assertTrue(url.path.endswith("/library.html"))
        return url.path.removesuffix("library.html")

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server.server_port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def api(self, body, *, tab=None, expected=200):
        status, headers, raw = self.request(
            "POST",
            (tab or self.tab) + "library-api",
            json.dumps(body, ensure_ascii=False).encode(),
            {"Origin": self.server.origin, "Content-Type": "application/json"},
        )
        self.assertEqual(status, expected, raw.decode())
        self.assertEqual(headers.get_content_type(), "application/json")
        return json.loads(raw)

    def wait(self, job, *, tab=None, expected="done"):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = self.api(dict(action="status", job=job), tab=tab)
            self.assertEqual(result["job"], job)
            if result["status"] != "running":
                self.assertEqual(result["status"], expected, result)
                return result
            time.sleep(0.01)
        self.fail("Local library job did not finish")

    def test_bundled_assets_and_new_experiment(self):
        for name, kind in [
            ("library.html", "text/html"),
            ("library.js", "text/javascript"),
            ("ranking_rule.js", "text/javascript"),
            ("library.css", "text/css"),
        ]:
            status, headers, data = self.request("GET", self.tab + name)
            self.assertEqual((status, headers.get_content_type()), (200, kind))
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertTrue(data)
            self.assertEqual(data, (session.VIEWER / name).read_bytes())
            self.assertEqual(self.request("HEAD", self.tab + name)[2], b"")
        initial = self.api(dict(action="list"))
        self.assertEqual(initial["libraryId"], self.library.library_id)
        self.assertEqual((initial["records"], initial["author"], initial["pending"]), ([], "初始用户", None))
        task = self.api(save())
        self.assertEqual(task["status"], "running")
        record = self.wait(task["job"])["record"]
        self.assertEqual(record["data"]["outcomes"][0]["value"], "0")
        self.assertEqual(self.authors, ["甲"])
        current = self.api(dict(action="list"))
        self.assertEqual(current["records"], [record])
        self.assertEqual(current["author"], "甲")
        self.assertEqual(self.library.get(record["version"]), record)
        self.assertFalse(self.server.running)

    def test_only_current_origin_tab_and_library_routes(self):
        path = self.tab + "library-api"
        origin = self.server.origin
        headers = {"Content-Type": "application/json", "Origin": origin}
        body = json.dumps(save()).encode()
        for bad in [
            {"Content-Type": "application/json"},
            {**headers, "Origin": "http://localhost"},
            {**headers, "Host": "localhost"},
            {**headers, "Sec-Fetch-Site": "cross-site"},
        ]:
            with self.subTest(headers=bad):
                self.assertEqual(self.request("POST", path, body, bad)[0], 403)
        for route in ["library.json", "review-api/study", "versions/record.json", "library-api"]:
            self.assertEqual(self.request("GET", self.tab + route)[0], 404)
        for route in ["/closed-tab/library-api", self.tab + "review-api", self.tab + "library.html"]:
            self.assertEqual(self.request("POST", route, body, headers)[0], 404)
        self.assertEqual(self.request("POST", path, body, {"Origin": origin})[0], 415)
        self.assertEqual(self.request("POST", path, b"{}", headers)[0], 422)
        self.assertEqual(self.library.list_records(), [])

    def test_browser_cannot_choose_paths_or_author_its_own_archive(self):
        for body in [
            dict(action="list", root="other"),
            dict(action="restore", version="a" * 32, destination="other"),
            dict(action="restore", version="file.json"),
            dict(save(), source="other"),
            dict(save(), result=ARCHIVE),
            save(attach="pending"),
            save(attach="unknown"),
            save(parent="file.json"),
            dict(action="status", job=0),
        ]:
            with self.subTest(body=body):
                self.assertTrue(self.api(body, expected=422)["message"])
        self.assertEqual(self.space.job, 0)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.library.list_records(), [])

    def test_two_tabs_branch_from_one_parent_without_overwriting(self):
        parent = self.library.save(DATA, result=ARCHIVE)
        other = self.open_tab(self.workspace())
        self.assertNotEqual(other, self.tab)
        barrier = threading.Barrier(2, timeout=5)

        def edit(tab, author):
            barrier.wait()
            job = self.api(save(author, parent["version"], "inherit"), tab=tab)["job"]
            return self.wait(job, tab=tab)["record"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(edit, self.tab, "乙")
            b = pool.submit(edit, other, "丙")
            children = [a.result(), b.result()]
        self.assertEqual([child["data"]["author"] for child in children], ["乙", "丙"])
        self.assertNotEqual(children[0]["version"], children[1]["version"])
        for child in children:
            self.assertEqual(child["parent"], parent["version"])
            self.assertEqual(child["recordId"], parent["recordId"])
            self.assertEqual(child["result"], ARCHIVE)
        for tab, author in [(self.tab, "乙"), (other, "丙")]:
            listing = self.api(dict(action="list"), tab=tab)
            self.assertEqual(listing["author"], author)
            self.assertCountEqual(listing["records"], [parent, *children])

    @patch.object(session.results, "inspect_result", return_value=PENDING)
    def test_archive_restore_and_remove_attachment_on_new_version(self, inspect):
        tab = self.open_tab(self.workspace(self.source))
        self.assertEqual(self.api(dict(action="list"), tab=tab)["pending"], PENDING)
        with patch.object(session.results, "archive_result", return_value=ARCHIVE) as archive:
            job = self.api(save(attach="pending"), tab=tab)["job"]
            record = self.wait(job, tab=tab)["record"]
        self.assertEqual(archive.call_args.args, (self.source, self.library.path))
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(record["result"], ARCHIVE)
        output = self.destination / "本机副本"
        with patch.object(session.results, "restore_result", return_value=output) as restore:
            job = self.api(dict(action="restore", version=record["version"]))["job"]
            self.assertEqual(self.wait(job)["output"], str(output))
        self.assertEqual(restore.call_args.args, (self.library.path, ARCHIVE, self.destination))
        job = self.api(save(parent=record["version"]))["job"]
        child = self.wait(job)["record"]
        self.assertIsNone(child["result"])
        self.assertEqual(self.library.get(record["version"])["result"], ARCHIVE)
        job = self.api(dict(action="restore", version=child["version"]))["job"]
        self.assertTrue(self.wait(job, expected="error")["message"])

    @patch.object(session.results, "inspect_result", return_value=PENDING)
    def test_cancel_running_transfer_then_retry_without_stale_job(self, _inspect):
        tab = self.open_tab(self.workspace(self.source))
        started = threading.Event()
        resume = threading.Event()

        def delayed_copy(source, library, *, progress, check):
            progress(2, 10, "复制中")
            started.set()
            resume.wait(timeout=5)
            check()
            return ARCHIVE

        with patch.object(session.results, "archive_result", side_effect=delayed_copy):
            job = self.api(save(attach="pending"), tab=tab)["job"]
            try:
                self.assertTrue(started.wait(timeout=5))
                self.assertTrue(self.server.running)
                current = self.api(dict(action="status", job=job), tab=tab)
                self.assertEqual((current["completed"], current["total"]), (2, 10))
                self.api(save(), tab=tab, expected=422)
                self.api(dict(action="cancel", job=job), expected=422)
                self.api(dict(action="cancel", job=True), tab=tab, expected=422)
                self.api(dict(action="cancel", job=job), tab=tab)
            finally:
                resume.set()
            self.wait(job, tab=tab, expected="cancelled")
        self.assertEqual(self.library.list_records(), [])
        self.assertEqual(self.authors, [])
        retry = self.api(save(), tab=tab)["job"]
        self.assertGreater(retry, job)
        self.api(dict(action="cancel", job=job), tab=tab, expected=422)
        self.wait(retry, tab=tab)
        self.assertEqual(len(self.library.list_records()), 1)

    @patch.object(session.results, "inspect_result", return_value=PENDING)
    def test_modified_source_and_io_failure_leave_no_record(self, inspect):
        tab = self.open_tab(self.workspace(self.source))
        with patch.object(session.results, "archive_result") as archive:
            inspect.return_value = dict(PENDING, study="changed")
            job = self.api(save(attach="pending"), tab=tab)["job"]
            self.wait(job, tab=tab, expected="error")
            archive.assert_not_called()
            inspect.return_value = PENDING
            archive.return_value = dict(ARCHIVE, study="changed")
            job = self.api(save(attach="pending"), tab=tab)["job"]
            self.wait(job, tab=tab, expected="error")
            archive.side_effect = OSError("测试中断")
            job = self.api(save(attach="pending"), tab=tab)["job"]
            self.assertIn("测试中断", self.wait(job, tab=tab, expected="error")["message"])
        self.assertEqual(self.library.list_records(), [])
        self.assertEqual(self.authors, [])


if __name__ == "__main__":
    unittest.main()
