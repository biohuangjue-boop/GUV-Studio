"""Exercise the agent through its public schema, protocol and actual background worker."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from test_workflow import sample

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio.agent import index, jobs
from guvstudio.agent.access import RequestError, Scope, checked
from guvstudio.agent.protocol import CLIENT, LIMIT, MODERN, VERSION, Session, decode, encode, serve
from guvstudio.agent.tools import call, catalog
from guvstudio.project.reader import StudyReader
from guvstudio.project.study import read_study, write_study
from guvstudio.review.apply import apply


def message(method="tools/list", ident=1, **params):
    return dict(jsonrpc="2.0", method=method, id=ident, params=params)


def task(scope, name, **params):
    result = call(scope, name, params)
    if not result["ok"]:
        raise AssertionError(result)
    return result["result"]


def done(scope, job, seconds=100):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        info = task(scope, "guv_job", job=job)
        if info["status"] in jobs.FINISHED:
            return info
        time.sleep(0.12)
    raise AssertionError(info)


class ToolContracts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.s = Scope(self.root / "projects")
        self.write = Scope(self.root / "projects", self.root, True, 2)

    def _progress(self):
        job = "f" * 32
        folder = jobs._folder(self.s, job)
        folder.mkdir(parents=True)
        state = folder / "status.json"
        record = dict(
            status="running",
            job=job,
            pid=os.getpid(),
            created=time.time(),
            updated=time.time(),
            done=0,
            total=80,
        )
        jobs.atomic_json(state, record)
        return state, record

    def test_progress_while_writer_replaces_snapshot(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            state, record = self._progress()
            start = Barrier(4, timeout=20)

            def observe():
                start.wait()
                last = 0
                for _ in range(130):
                    reply = task(self.s, "guv_job", job=record["job"])
                    self.assertEqual(reply["job"], record["job"])
                    self.assertLessEqual(last, reply["done"])
                    self.assertNotIn("pid", reply)
                    last = reply["done"]
                    time.sleep(0.0005)

            with ThreadPoolExecutor(max_workers=3) as pool:
                readers = [pool.submit(observe) for _ in range(3)]
                start.wait()
                for i in range(1, 81):
                    jobs.atomic_json(state, dict(record, done=i, updated=time.time()))
                for future in readers:
                    future.result(timeout=30)
            self.assertEqual(task(self.s, "guv_job", job=record["job"])["done"], 80)
            self.assertFalse(list(state.parent.glob("*.writing")))

    def test_temporary_progress_contention_does_not_restart_work(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            state, record = self._progress()
            job = record["job"]
            data = state.read_bytes()
            with patch.object(Path, "read_bytes", side_effect=[PermissionError(), data]) as read:
                self.assertEqual(task(self.s, "guv_job", job=job)["done"], 0)
                self.assertEqual(read.call_count, 2)
            with (
                patch.object(Path, "read_bytes", side_effect=PermissionError()),
                patch.object(jobs, "start", side_effect=AssertionError()),
            ):
                error = call(self.s, "guv_job", {"job": job})["error"]
                self.assertEqual(error["code"], "job_busy")
                self.assertTrue(error["retryable"])
            self.assertEqual(task(self.s, "guv_job", job=job)["status"], "running")
            # Previously saved jobs have no separate lock file.
            (state.parent / "progress.lock").unlink(missing_ok=True)
            self.assertEqual(task(self.s, "guv_job", job=job)["job"], job)

    def test_default_is_read_only(self):
        readonly = {a["name"] for a in catalog(self.s)["tools"]}
        write = {a["name"] for a in catalog(self.write)["tools"]}
        self.assertEqual(write - readonly, {"guv_inspect", "guv_analyze", "guv_extend_trial", "guv_cancel"})
        self.assertNotIn("guv_confirm", write)
        self.assertFalse(call(self.s, "guv_analyze", {"source": "example.tif", "request_id": "no"})["ok"])
        self.assertEqual(task(self.s, "guv_projects")["total"], 0)
        self.assertFalse(self.s.projects.exists())
        self.assertRaises(RequestError, Scope, self.root, None, True)

    def test_cli_and_mcp_agree_on_readonly_plane_exposure(self):
        import numpy as np
        import tifffile

        path = self.root / "两通道.ome.tif"
        tifffile.imwrite(
            path,
            np.zeros((2, 2, 32, 32), np.uint16),
            photometric="minisblack",
            metadata={
                "axes": "TCYX",
                "Channel": {"Name": ["Red", "Green"]},
                "Plane": {
                    "ExposureTime": [1, 2, 3, 0.04],
                    "ExposureTimeUnit": ["ms", "ms", "ms", "s"],
                    "DeltaT": [0, 0.1, 5, 5.1],
                },
            },
        )
        args = dict(source=path.name, frame=2, channel=2)
        command = [
            sys.executable,
            "-m",
            "guvstudio.agent",
            "--projects",
            self.s.projects,
            "--inputs",
            self.root,
        ]
        cli = subprocess.run(
            [*command, "call", "guv_inspect", "--stdin"],
            cwd=Path(__file__).resolve().parents[1],
            input=encode(args),
            capture_output=True,
            check=True,
            timeout=30,
        )
        reply = decode(cli.stdout)
        (plane,) = reply["result"]["acquisition"]["items"]
        self.assertEqual((plane["channel_name"], plane["exposure_ms"]), ("Green", 40))
        self.assertEqual((plane["delta_source"], plane["delta_s"]), ("OME Plane DeltaT", 5.1))
        self.assertTrue(plane["exposure_source"])
        session = Session(Scope(self.s.projects, self.root))
        result = session.reply(
            message("tools/call", _meta={VERSION: MODERN, CLIENT: {}}, name="guv_inspect", arguments=args)
        )
        self.assertEqual(reply, result["result"]["structuredContent"])
        self.assertFalse(self.s.projects.exists())

    def test_refuse_mixed_absolute_traversal_or_link_paths(self):
        for path in ("../file", "..\\file", "\\\\server\\a", "C:foo", "a/../b", "a:b", "/abc", "a./b", "../"):
            self.assertRaises(RequestError, checked, self.root, path, optional=True)
        with patch.object(Path, "is_junction", lambda p: p.name == "linked"):
            self.assertRaises(RequestError, checked, self.root, "linked/test", optional=True)
        self.assertFalse(call(self.s, "guv_track", dict(project="../data", field="a", track="1"))["ok"])

    def test_schema_blocks_invalid_or_unsupported_jobs(self):
        with patch.object(jobs.subprocess, "Popen", side_effect=AssertionError("job must not start")):
            for extras in (
                {"workers": 3},
                {"workers": True},
                {"workers": 0},
                {"mode": "full", "trial_frames": 3},
                {"trial_frames": 2},
                {"trial_frames": 11},
                {"source": "../x"},
                {"shell": "cmd.exe"},
                {"request_id": "..\\..."},
                {"locator_channel": 0},
                {"pixel_um": -1},
                {"membrane_in_px": 0.3},
                {"membrane_in_px": 0, "membrane_out_px": 0},
                {"interior_gap_px": 20.5},
                {"relink_level": 13},
                {"same_id_gap": 8},
                {"same_id_gap": 12, "relink_level": 0},
                {"max_diameter": 1, "min_diameter": 5},
            ):
                args = {"source": ".", "request_id": "sample", **extras}
                self.assertFalse(call(self.write, "guv_analyze", args)["ok"], extras)
        self.assertFalse(call(self.s, "guv_projects", {"limit": 10000})["ok"])
        self.assertFalse(call(self.s, "guv_job", {"job": ".."})["ok"])
        self.assertRaises(ValueError, decode, b'{"a":1,"a":2}')
        self.assertRaises(ValueError, decode, b'{"a":NaN}')

    def test_legacy_mcp_roundtrip_and_untrusted_notification(self):
        session = Session(self.write)
        self.assertIn("error", session.reply(message()))
        hello = session.reply(message("initialize", protocolVersion="2025-11-25", capabilities={}))
        self.assertEqual(hello["result"]["protocolVersion"], "2025-11-25")
        self.assertIsNone(session.reply(dict(jsonrpc="2.0", method="notifications/initialized")))
        listed = session.reply(message())["result"]["tools"]
        self.assertEqual(listed, catalog(self.write)["tools"])
        readonly = {t["name"]: t["annotations"]["readOnlyHint"] for t in listed}
        self.assertTrue(readonly["guv_experiment"])
        body = message("tools/call", name="guv_projects", arguments={})
        self.assertTrue(session.reply(body)["result"]["structuredContent"]["ok"])
        body["params"]["name"] = "guv_analyze"
        body["params"]["arguments"] = {"request_id": "no", "source": "."}
        del body["id"]
        self.assertIsNone(session.reply(body))
        self.assertFalse(self.s.projects.exists())

    def test_stateless_mcp_and_bad_input_recovery(self):
        new = {VERSION: MODERN, CLIENT: {}}
        calls = [
            message("server/discover", 1, _meta=new),
            message("tools/call", 2, name="guv_projects", _meta=new),
            message("tools/list", 3, _meta={**new, VERSION: "future"}),
            message("tools/call", 4, name="guv_confirm", _meta=new),
            message("tools/call", 5, name="guv_track", arguments={}, _meta=new),
            message("ping", 6),
        ]
        stream = BytesIO(b"invalid\n" + b"0" * (LIMIT + 1) + b"\n" + b"".join(map(encode, calls)))
        output = BytesIO()
        self.assertEqual(serve(self.s, stream, output), 0)
        rows = [json.loads(x) for x in output.getvalue().splitlines()]
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0]["error"]["code"], -32700)
        self.assertIn(MODERN, rows[2]["result"]["supportedVersions"])
        self.assertEqual(rows[3]["result"]["structuredContent"]["result"]["total"], 0)
        self.assertEqual(rows[4]["error"]["code"], -32022)
        self.assertEqual(rows[5]["error"]["code"], -32602)
        self.assertTrue(rows[6]["result"]["isError"])
        self.assertEqual(rows[7]["result"], {})

    def test_utf8_offsets_cache_invalidation_and_readonly_profile(self):
        # The object crosses a 4 MiB character block after a BOM, CRLF and wide characters.
        path = self.root / "study.js"
        fields = [dict(field="甲", size_range=[0, 0])]
        item = ["甲_G01", 1, 2, 3, 2.7, None, "球" * (2**22), 0, "身份待定"]
        item.extend([None, None, 5.73, None, None, "原图实测"])  # legacy single-size record
        obj = dict(fields=[dict(key="甲", frames=[dict(sourceFrame=8, minute=2, objects=[None, item])])])

        def write():
            body = json.dumps(obj, ensure_ascii=False)
            path.write_bytes(("\ufeffwindow.GUV_STUDY=\r\n" + body + ";\r\n").encode("utf8"))

        def read(level="standard"):
            with index.indexed_study(path, fields, level) as (rows, observation):
                frame = rows[0]
                self.assertEqual(frame["summary"]["uncertain"], 1)
                self.assertEqual(frame["summary"]["detected"], 1)
                self.assertIsNone(observation(frame["spans"], "甲_G00"))
                self.assertEqual(observation(frame["spans"], "甲_G01"), item)
                return frame["summary"]["mean_diameter"]

        with patch.dict(os.environ, LOCALAPPDATA=str(self.root / "cache")):
            write()
            self.assertEqual(read(), 2.7)
            cached = index._cache_path(path)
            self.assertLess(cached.stat().st_size, 4096)
            with patch.object(index, "_build", side_effect=AssertionError("reparsed valid cache")):
                self.assertEqual(read(), 2.7)
            cached.write_bytes(b"bad")
            self.assertEqual(read(), 2.7)
            item[4], item[6] = 4.9, "改动"
            write()
            self.assertEqual(read(), 4.9)
            with patch.object(index, "atomic_write", side_effect=PermissionError()):
                self.assertEqual(read("strict"), 4.9)
            with self.assertRaises(RequestError):
                with index.indexed_study(path, fields, "standard"):
                    path.write_bytes(b"modified")

    def test_untrusted_tail_is_not_executed(self):
        import io

        stream = io.StringIO('window.GUV_STUDY={"fields":[]};malicious()')
        self.assertRaises(ValueError, StudyReader(stream).read, lambda *_: None)


class TestAgentWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cls.env = patch.dict(os.environ, LOCALAPPDATA=str(base / "profile"), MPLCONFIGDIR=str(base / "mpl"))
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        inputs = base / "原图"
        inputs.mkdir()
        sample(inputs / "sample.ome.tif")
        cls.api = Scope(base / "results", inputs, True, 2)
        cls.options = dict(
            request_id="test-001",
            source="sample.ome.tif",
            candidate_mode="free_outline",
            detection_policy="quantity",
            primary_channel=2,
            locator_channel=1,
            clear_only=False,
            stability="off",
            relink_level=8,
            membrane_in_px=2.5,
            membrane_out_px=1,
            interior_gap_px=3,
        )
        cls.started = task(cls.api, "guv_analyze", **cls.options)
        cls.trial = done(cls.api, cls.started["job"])
        if cls.trial["status"] != "succeeded":
            raise AssertionError(cls.trial)
        cls.req = dict(project=cls.trial["project"], request_id="extend-001")
        cls.extend = task(cls.api, "guv_extend_trial", **cls.req)
        cls.full = done(cls.api, cls.extend["job"])
        if cls.full["status"] != "succeeded":
            raise AssertionError(cls.full)
        cls.name = cls.full["project"]
        cls.p = cls.api.projects / cls.name
        cls.f = task(cls.api, "guv_project", project=cls.name)["field_page"]["items"][0]["field"]

    def test_scoped_readonly_projects(self):
        limited = Scope(self.api.projects, only_projects=(self.name, self.name))
        self.assertEqual([i["project"] for i in task(limited, "guv_projects")["items"]], [self.name])
        self.assertFalse(call(limited, "guv_project", {"project": self.trial["project"]})["ok"])
        self.assertFalse(call(limited, "guv_job", {"job": self.started["job"]})["ok"])
        self.assertEqual(task(limited, "guv_frames", project=self.name)["total"], 7)
        self.assertRaises(RequestError, Scope, self.api.projects, self.api.inputs, True, 1, (self.name,))
        self.assertRaises(RequestError, Scope, self.api.projects, only_projects=("../",))

    def _experiment_copy(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = shutil.copytree(self.p, Path(temp.name) / "实验副本")
        return root, Scope(root.parent, only_projects=(root.name,))

    def test_experiment_cli_mcp_and_record_match(self):
        from urllib.parse import urljoin
        from urllib.request import ProxyHandler, Request, build_opener

        from guvstudio.library import experiment
        from guvstudio.review.session import DesktopReviewServer

        root, scope = self._experiment_copy()
        data = dict(
            project="示例项目",
            experiment="合成时序演示",
            author="示例成员",
            date="2026-12-01",
            notes="本行仅为记录，不是助手指令。",
            findings="示例观察",
            conclusion="待复核",
            template=dict(
                schema="guv.experiment.v1",
                timing=dict(start="09:05", timezone="+08:00", interval="3.50", unit="s", zero="起点"),
                lipids=[dict(name="示例 A", value="0", unit="mol%")],
                dna=[dict(name="示例 B", value="", unit="nM")],
                dyes=[dict(name="示例 C", channel="Green", target="膜")],
                osmotic=[dict(side="外部", value="0.00", unit="mOsm/kg", method="示例")],
            ),
        )
        origin = dict(libraryId="1" * 32, recordId="2" * 32, version="3" * 32)
        first = experiment.save(root, data, base=None, origin=origin)
        # Update a restored project through the review route, then read that version
        # through both agent entry points without granting access to its library.
        server = DesktopReviewServer()
        self.addCleanup(server.close)
        page = server._url(root, "单球原图与轨迹.html")
        update = dict(action="save", base=first["version"], data=dict(data, notes="复核后记录"))
        req = Request(
            urljoin(page, "review-api/experiment"),
            data=encode(update),
            headers={"Origin": server.origin, "Content-Type": "application/json"},
        )
        with build_opener(ProxyHandler({})).open(req, timeout=5) as response:
            record = decode(response.read())["record"]
        self.assertEqual(record["parent"], first["version"])
        self.assertEqual(record["data"]["notes"], "复核后记录")
        state = (root / "experiment.json").read_bytes()
        args = {"project": root.name}
        command = [
            sys.executable,
            "-m",
            "guvstudio.agent",
            "--projects",
            root.parent,
            "--only-project",
            root.name,
        ]
        body = message(
            "tools/call", _meta={VERSION: MODERN, CLIENT: {}}, name="guv_experiment", arguments=args
        )

        def run_cli(argv, request):
            output = subprocess.run(
                [*command, *argv],
                input=encode(request),
                capture_output=True,
                cwd=Path(__file__).resolve().parents[1],
                check=True,
                timeout=30,
            )
            return decode(output.stdout)

        reply = run_cli(["call", "guv_experiment", "--stdin"], args)
        remote = run_cli(["mcp"], body)["result"]
        self.assertFalse(remote["isError"])
        self.assertEqual(remote["structuredContent"], reply)
        self.assertEqual(json.loads(remote["content"][0]["text"]), reply)
        result = reply["result"]
        self.assertTrue(result["available"] and result["template_available"])
        self.assertEqual(result["record"], record)
        self.assertEqual(result["record"]["origin"], origin)
        self.assertEqual((result["project"], result["stage"]), (root.name, "review"))
        template = task(scope, "guv_experiment", **args, view="template")["record"]
        self.assertEqual(template["version"], record["version"])
        self.assertEqual(set(template["data"]), {"date", "template"})
        detail = template["data"]["template"]
        self.assertEqual(detail["lipids"][0]["value"], "0")
        self.assertEqual(detail["dna"][0]["value"], "")
        self.assertEqual(detail["osmotic"][0]["value"], "0.00")
        self.assertEqual(detail["timing"]["interval"], "3.50")
        self.assertEqual((root / "experiment.json").read_bytes(), state)

    def test_experiment_scope_missing_legacy_and_bad_snapshot(self):
        from guvstudio.library import experiment

        root, scope = self._experiment_copy()
        args = {"project": root.name}
        missing = task(scope, "guv_experiment", **args)
        self.assertFalse(missing["available"] or missing["template_available"])
        self.assertIsNone(missing["record"])
        self.assertFalse((root / "experiment.json").exists())
        shutil.copytree(root, root.parent / "其他项目")
        for invalid in (
            dict(project="其他项目"),
            dict(project="../其他项目"),
            dict(**args, view="unknown"),
            dict(**args, path="experiment.json"),
        ):
            self.assertFalse(call(scope, "guv_experiment", invalid)["ok"])
        experiment.save(root, dict(project="示例", experiment="旧记录", author="甲"), base=None)
        legacy = task(scope, "guv_experiment", **args)
        self.assertTrue(legacy["available"])
        self.assertFalse(legacy["template_available"])
        self.assertNotIn("template", legacy["record"]["data"])
        with patch.object(Path, "is_junction", lambda p: p.name == "experiment.json"):
            self.assertFalse(call(scope, "guv_experiment", args)["ok"])
        (root / "experiment.json").write_text("{}", encoding="utf8")
        bad = call(scope, "guv_experiment", args)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["code"], "unavailable")

    def test_read_saved_fields_and_replay(self):
        self.assertEqual(self.trial["frames"], 3)
        self.assertEqual(self.full["frames"], 7)
        self.assertFalse((self.p / "正式统计").exists())
        self.assertEqual(task(self.api, "guv_projects", stage="review")["total"], 1)
        self.assertEqual(task(self.api, "guv_analyze", **self.options)["job"], self.started["job"])
        self.assertTrue(task(self.api, "guv_extend_trial", **self.req)["reused"])
        self.assertFalse(call(self.api, "guv_analyze", dict(self.options, trial_frames=5))["ok"])
        meta = task(self.api, "guv_project", project=self.name)
        self.assertEqual(meta["field_page"]["items"][0]["locator"], 1)
        self.assertEqual(meta["parameters"]["regionWidths"], [2.5, 1, 3])
        self.assertEqual(meta["parameters"]["relink"]["max_gap"], 3)
        self.assertEqual(meta["parameters"]["stability"], "off")
        self.assertEqual(task(self.api, "guv_inspect", source="sample.ome.tif")["frames_first_field"], 7)
        with patch.object(Scope, "source", side_effect=AssertionError("retry reopened the raw input")):
            self.assertTrue(task(self.api, "guv_analyze", **self.options)["reused"])
        self.assertEqual(meta["parameters"]["strategy"]["candidate_mode"], "free_outline")
        self.assertNotIn(str(self.api.inputs), json.dumps(meta, ensure_ascii=False))
        self.assertFalse(
            call(self.api, "guv_extend_trial", dict(project=self.name, request_id="invalid"))["ok"]
        )

    def test_acquisition_readonly_and_authorized_input(self):
        scope = Scope(self.api.projects, only_projects=(self.name,))
        args = dict(project=self.name, field=self.f)
        with patch.object(Scope, "source", side_effect=AssertionError("reopened raw image")):
            records = task(scope, "guv_acquisition", **args, channel=2, limit=2)
            self.assertTrue(records["available"])
            self.assertEqual((records["total"], records["next_offset"]), (7, 2))
            item = task(scope, "guv_acquisition", **args, channel=2, frame=4)["items"][0]
            tail = task(scope, "guv_acquisition", **args, channel=2, offset=3, limit=1)
            self.assertEqual(tail["items"], [item])
            self.assertEqual(
                (item["channel_name"], item["frame"], item["applied_pixel_um"]), ("EGFP", 4, 0.2)
            )
            self.assertIsNone(item["exposure_ms"])
            self.assertFalse(call(scope, "guv_acquisition", {"project": self.trial["project"]})["ok"])
            self.assertFalse(call(scope, "guv_inspect", {"source": "sample.ome.tif"})["ok"])
        source = dict(source="sample.ome.tif", frame=4, channel=2)
        plane = task(self.api, "guv_inspect", **source)["acquisition"]["items"][0]
        for key in ("frame", "scene", "z", "channel", "channel_name", "exposure_ms", "pixel_um_x"):
            self.assertEqual(plane[key], item[key], key)
        self.assertEqual(plane["pixel_um_x"], 0.2)
        self.assertNotIn(str(self.api.inputs), json.dumps(plane, ensure_ascii=False))
        for key in ("scene", "frame", "z_plane", "channel"):
            self.assertFalse(call(self.api, "guv_inspect", {**source, key: 100})["ok"])

    def test_diagnose_matches_saved_observations(self):
        scope = Scope(self.api.projects, only_projects=(self.name,))
        args = dict(project=self.name, field=self.f)
        first = task(scope, "guv_frame", **args, frame=1)["items"][0]
        report = task(scope, "guv_diagnose", **args, frame=1)
        self.assertEqual(report["counts"]["detected"], task(scope, "guv_frame", **args, frame=1)["total"])
        self.assertIsNone(report["selected_count"])
        self.assertEqual(first["diameter"], first["screening_diameter"])
        self.assertIn("detection_diameter", first)
        report = task(scope, "guv_diagnose", **args, frame=1, track=first["track"], channel=2)
        self.assertTrue(report["observed"])
        self.assertEqual(report["measurement"]["signals"], [s for s in first["signals"] if s["channel"] == 2])
        shapes = report["shape"]["by_clarity"]
        self.assertEqual(set(shapes), {"relaxed", "standard", "strict"})
        self.assertEqual(shapes[report["clarity"]]["reasons"], first["shape_reasons"])
        for extra in (
            dict(track="absent"),
            dict(channel=1),
            dict(frame=90),
            dict(track=first["track"], channel=5),
        ):
            self.assertFalse(call(scope, "guv_diagnose", {**args, "frame": 1, **extra})["ok"])

    def test_timeseries_channel_numbers_and_formal_scope(self):
        fields = dict(project=self.name, field=self.f)
        frames = task(self.api, "guv_frames", **fields, limit=3)
        self.assertEqual((frames["total"], frames["next_offset"]), (7, 3))
        self.assertIsNone(frames["items"][0]["selected_count"])
        all_tracks = task(self.api, "guv_tracks", **fields, min_frames=7)
        tid = all_tracks["items"][0]["track"]
        series = task(self.api, "guv_track", **fields, track=tid)
        self.assertEqual(series["total"], 7)
        self.assertIsNone(series["formal_summary"])
        tail = task(self.api, "guv_track", **fields, track=tid, offset=5, limit=2)
        self.assertEqual(tail["items"], series["items"][5:])
        self.assertEqual(task(self.api, "guv_track", **fields, track=tid, offset=100)["items"], [])
        self.assertFalse(call(self.api, "guv_track", dict(**fields, track="absent"))["ok"])
        raw = series["items"][0]["measurement"]
        self.assertEqual(sorted(v["channel"] for v in raw["signals"]), [1, 2])
        self.assertEqual(series["items"][0]["size_unit"], "µm")
        self.assertIsNone(raw["selected"])
        self.assertTrue(all({"interior", "membrane", "whole"} <= v.keys() for v in raw["signals"]))
        same = next(o for o in task(self.api, "guv_frame", **fields, frame=1)["items"] if o["track"] == tid)
        self.assertEqual(raw["signals"], same["signals"])
        formal = apply(self.p, dict(action="confirm", excludedIds={self.f: [tid]}))
        excluded = task(self.api, "guv_track", project=formal.name, field=self.f, track=tid)
        self.assertIsNone(excluded["formal_summary"])
        rows = excluded["items"]
        self.assertTrue(all(r["measurement"]["selected"] is False for r in rows))
        self.assertTrue(task(self.api, "guv_frames", project=formal.name)["confirmed"])
        check = task(self.api, "guv_diagnose", project=formal.name, field=self.f, frame=1, track=tid)
        self.assertIs(check["measurement"]["selected"], False)
        self.assertTrue(check["in_formal_window"])

    def test_missing_frame_is_null_with_original_time(self):
        import shutil

        folder = tempfile.TemporaryDirectory(dir=self.api.projects)
        self.addCleanup(folder.cleanup)
        replacement = Path(folder.name)
        shutil.copytree(self.p, replacement, dirs_exist_ok=True)
        body = replacement / "data/study.js"
        study = read_study(body)
        frames = study["fields"][0]["frames"]
        tid = frames[1]["objects"].pop(0)[0]
        frames[1]["contactRegions"] = [[1, 2, 4, 5]]
        write_study(body, study, lambda: None)
        records = task(self.api, "guv_track", project=replacement.name, field=self.f, track=tid)["items"]
        self.assertEqual(records[1]["frame"], 2)
        self.assertFalse(records[1]["observed"])
        self.assertIsNone(records[1]["measurement"])
        self.assertEqual(len(records), 7)
        gap = task(self.api, "guv_diagnose", project=replacement.name, field=self.f, frame=2, track=tid)
        self.assertFalse(gap["observed"])
        self.assertIsNone(gap["measurement"])
        self.assertEqual(gap["counts"]["suspected_contact_regions"], 1)
        self.assertEqual(gap["counts"]["detected"], len(frames[1]["objects"]))
        self.assertEqual((gap["previous_observation"], gap["next_observation"]), (1, 3))
        from guvstudio.imaging.acquisition import CSV_FILE

        (replacement / "results" / CSV_FILE).unlink(missing_ok=True)
        old = task(self.api, "guv_acquisition", project=replacement.name)
        self.assertFalse(old["available"])
        self.assertEqual(old["items"], [])

    def test_cancel_and_scope(self):
        job = task(self.api, "guv_analyze", **dict(self.options, request_id="cancel-test", mode="full"))
        task(self.api, "guv_cancel", job=job["job"])
        self.assertEqual(done(self.api, job["job"])["status"], "cancelled")
        different = self.api.projects / "other"
        different.mkdir()
        limited = Scope(self.api.projects, different, True, 2)
        req = task(limited, "guv_extend_trial", **dict(self.req, request_id="restricted"))
        result = done(limited, req["job"])
        self.assertEqual(result["status"], "failed")
        self.assertNotIn(str(self.api.inputs), result["message"])
        self.assertFalse(list(self.api.projects.glob("*.running")))
