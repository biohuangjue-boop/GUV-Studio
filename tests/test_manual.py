"""Verify all manual entry points, bundled content and the scope-aware API guide."""

import json
import tempfile
import unittest
from pathlib import Path

from guvstudio import __version__
from guvstudio.agent.access import Scope
from guvstudio.agent.guide import guide
from guvstudio.agent.protocol import Session
from guvstudio.agent.tools import catalog, validate
from guvstudio.project.templates import TEMPLATES, VIEWER
from tools.build_guide import GUIDE, render


class ManualTests(unittest.TestCase):
    def test_offline_pages_and_version(self):
        html = render()
        self.assertEqual(html.encode("utf8"), GUIDE.read_bytes())
        self.assertIn("GUV Studio " + __version__, html)
        self.assertNotIn("@@", html)
        for name in ("使用说明.html", "Guide.html", "给AI的说明.md", "阅读说明.md", "GUV-Agent-Quickstart.md"):
            self.assertEqual(TEMPLATES[name], name)
        for page in ("index.html", "GUV预览.html"):
            self.assertIn('href="使用说明.html"', (VIEWER / page).read_text("utf8"))
        english = (VIEWER / "Guide.html").read_text("utf8")
        self.assertIn(__version__, english)
        self.assertIn('href="使用说明.html"', english)
        self.assertIn('href="Guide.html"', html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn("data/study.js", html)
        self.assertNotIn("fetch(", html)
        self.assertIn('id="files"', html)
        self.assertIn('id="assistant"', html)

    def test_guide_examples_match_permissions_and_schema_without_file_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            projects = work / "do-not-create"
            for scope in (
                Scope(projects),
                Scope(projects, only_projects=("unpublished-project",)),
                Scope(projects, inputs=work),
                Scope(projects, inputs=work, allow_run=True),
            ):
                result = guide(scope)
                serialized = json.dumps(result)
                self.assertNotIn("unpublished-project", serialized)
                self.assertNotIn(str(work.name), serialized)
                self.assertEqual(result["available_tools"], [t["name"] for t in catalog(scope)["tools"]])
                self.assertEqual(result["allow_run"], scope.allow_run)
                self.assertEqual(result["can_inspect"], scope.inputs is not None)
                self.assertEqual("guv_analyze" in serialized, scope.allow_run)
                self.assertEqual("guv_inspect" in serialized, scope.inputs is not None)
                self.assertNotIn("guv_confirm", serialized)
                for step in result["examples"]:
                    args = dict(step["arguments"])
                    if "job" in args:
                        args["job"] = "a" * 32
                    validate(scope, step["tool"], args)
                session = Session(scope)
                reply = session.reply(
                    dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-11-25"))
                )
                self.assertEqual(reply["result"]["instructions"], result["instructions"])
            self.assertFalse(projects.exists())
