"""Optional notebook sections, field links, single-project edits and revision checks."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.agent.access import RequestError, Scope
from guvstudio.agent.guide import guide
from guvstudio.agent.protocol import CLIENT, MODERN, VERSION, encode
from guvstudio.agent.tools import call, definitions, validate
from guvstudio.library import Library, experiment
from guvstudio.project.manifest import MANIFEST, REVIEW, STUDY, TRIAL

BASE = dict(project="示例项目", experiment="条件与观察", author="示例记录员")
DATA = dict(
    BASE, purpose="核对不同时间点的轮廓", findings="原始第 5 帧未检测到轮廓。",
    conclusion="仅凭缺口无法判断目标是否消失。", pending="复看第 4、6 帧",
    protocol="另存原始记录", notes="只需记录本文。",
    groups=[
        dict(name="A", sample="样本甲", fields="01_00, 02_00，01_00"),
        dict(sample="样本乙", fields="02_00、03_00", condition="备注"),
        dict(name="未分配样本"),
    ],
    sources=[dict(name="记录.pdf", location="第 2 页", note="待人工核对")],
    template=dict(
        schema="guv.experiment.v1",
        timing=dict(start="09:15", interval="0.20", unit="s"),
        dyes=[dict(channel="G")],
    ),
)
UPDATE = "guv_update_experiment"


class NotebookTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "示例"
        (self.project / STUDY).parent.mkdir(parents=True)
        for filename in (STUDY, REVIEW, TRIAL):
            (self.project / filename).touch()
        manifest = dict(
            simple_analysis=dict(stage="review"), project_info=dict(frameCounts=[7, 4]),
            cohorts=[dict(field="01_00"), dict(field="02_00")],
        )
        (self.project / MANIFEST).write_bytes(encode(manifest))
        self.args = dict(project=self.project.name, base="new", changes=DATA)
        self.scope = Scope(self.root, edit_experiment=self.project.name)

    def test_record_roundtrip_history_and_parallel_library(self):
        library = Library(self.root)
        prior = library.save(BASE)
        self.assertFalse(prior["data"].keys() & {"groups", "sources", "pending", "purpose"})
        first = library.save(DATA, parent=prior["version"])
        other = library.save(dict(DATA, author="同事"), parent=prior["version"])
        self.assertEqual(library.get(prior["version"]), prior)
        self.assertEqual(library.get(other["version"])["data"]["pending"], DATA["pending"])
        local = experiment.attach(self.project, first, library.library_id)
        self.assertEqual(local["data"], first["data"])
        # Partial template edits preserve precision, other timing keys and unrelated sections.
        edit = dict(template=dict(timing=dict(start="10:00")), pending="核对完成")
        args = dict(self.args, base=local["version"], changes=edit, apply=True)
        result = call(self.scope, UPDATE, args)["result"]
        self.assertTrue(result["saved"])
        record = experiment.load(self.project)
        self.assertEqual(record["origin"], local["origin"])
        self.assertEqual(record["data"]["groups"], local["data"]["groups"])
        self.assertEqual(record["data"]["sources"], local["data"]["sources"])
        self.assertEqual(record["data"]["template"]["timing"]["interval"], "0.20")
        self.assertEqual(record["data"]["template"]["dyes"], local["data"]["template"]["dyes"])
        self.assertEqual(experiment.read_version(self.project, local["version"]), local)
        self.assertEqual(record["version"], result["version"])
        self.assertFalse(call(self.scope, UPDATE, args)["ok"])
        same = dict(args, base=record["version"])
        self.assertFalse(call(self.scope, UPDATE, same)["result"]["saved"])
        self.assertEqual(experiment.load(self.project), record)
        self.assertEqual(library.get(first["version"]), first)

    def test_read_scope_and_template_projection(self):
        record = experiment.save(self.project, DATA, base=None)
        readonly = Scope(self.root, only_projects=(self.project.name,))
        project = dict(project=self.project.name)
        book = call(readonly, "guv_experiment", dict(project, view="notebook"))["result"]
        self.assertEqual(book["record"]["version"], record["version"])
        self.assertEqual(book["record"]["data"]["findings"], DATA["findings"])
        self.assertFalse(book["record"]["data"].keys() & {"members", "author", "notes", "protocol"})
        self.assertEqual(book["field_links"]["rows_by_field"], {"01_00": [1], "02_00": [1, 2]})
        self.assertEqual(book["field_links"]["ambiguous_fields"], ["02_00"])
        self.assertEqual(book["field_links"]["unknown_fields"], {"03_00": [2]})
        self.assertEqual(book["field_links"]["rows_without_fields"], [3])
        small = call(readonly, "guv_experiment", dict(project, view="template"))["result"]
        self.assertEqual(set(small["record"]["data"]), {"date", "template"})
        self.assertEqual(call(readonly, "guv_experiment", project)["result"]["record"], record)

    def test_only_explicit_edit_session_allows_saving(self):
        for scope in (
            Scope(self.root), Scope(self.root, only_projects=(self.project.name,)),
            Scope(self.root, inputs=self.root, allow_run=True),
        ):
            self.assertNotIn(UPDATE, definitions(scope))
            self.assertFalse(call(scope, UPDATE, dict(self.args, apply=True))["ok"])
        for params in (
            dict(only_projects=(self.project.name,)), dict(inputs=self.root), dict(allow_run=True),
        ):
            with self.assertRaises(RequestError):
                Scope(self.root, edit_experiment=self.project.name, **params)
        self.assertFalse(call(self.scope, UPDATE, dict(self.args, project="其他项目", apply=True))["ok"])
        self.assertTrue(guide(self.scope)["can_edit_experiment"])
        self.assertFalse(definitions(self.scope)[UPDATE].schema()["annotations"]["readOnlyHint"])
        self.assertNotIn("guv_analyze", definitions(self.scope))
        for step in guide(self.scope)["examples"]:
            validate(self.scope, step["tool"], step["arguments"])
        for edit in (
            {}, dict(groups=[dict(name=" ")]), dict(groups=[dict(name="A", extra=True)]),
            dict(sources=[dict(note="记录")]), dict(pending="x" * 100001), dict(purpose=2),
            dict(sources=[dict(location="1")] * 501), dict(groups="字符串"),
            dict(template=dict(timing="09:00")), dict(template=dict(dyes=[dict(channel="G", value="0")])),
            dict(groups=[dict(name="A", fields=[1])]),
        ):
            with self.subTest(edit_keys=edit.keys()):
                args = dict(self.args, changes=dict(BASE, **edit) if edit else {}, apply=True)
                self.assertFalse(call(self.scope, UPDATE, args)["ok"])
        self.assertIsNone(experiment.load(self.project))
        self.assertFalse((self.project / experiment.HISTORY).exists())

    def test_cli_preview_mcp_save_and_conflict_between_check_and_write(self):
        flags = [
            sys.executable, "-m", "guvstudio.agent", "--projects", self.root,
            "--edit-experiment", self.project.name,
        ]

        def run(options, payload):
            process = subprocess.run(
                [*flags, *options], input=encode(payload), timeout=30, capture_output=True, check=True,
                cwd=Path(__file__).resolve().parents[1],
            )
            return json.loads(process.stdout)

        preview = run(["call", UPDATE, "--stdin"], self.args)["result"]
        self.assertFalse(preview["saved"])
        self.assertEqual(preview["proposed"]["purpose"], DATA["purpose"])
        self.assertIsNone(experiment.load(self.project))
        params = dict(name=UPDATE, arguments=dict(self.args, apply=True), _meta={VERSION: MODERN, CLIENT: {}})
        reply = run(["mcp"], dict(jsonrpc="2.0", id=1, method="tools/call", params=params))
        self.assertTrue(reply["result"]["structuredContent"]["result"]["saved"])
        saved = experiment.load(self.project)
        original = experiment.save

        def competing_save(*args, **kw):
            original(self.project, dict(DATA, pending="来自另一窗口"), base=saved["version"])
            return original(*args, **kw)

        with patch.object(experiment, "save", competing_save):
            conflict = call(
                self.scope, UPDATE, dict(self.args, changes=dict(pending="过期"), base=saved["version"], apply=True)
            )
        self.assertEqual(conflict["error"]["code"], "invalid_request")
        self.assertIn("已改变", conflict["error"]["message"])
        self.assertEqual(experiment.load(self.project)["data"]["pending"], "来自另一窗口")
