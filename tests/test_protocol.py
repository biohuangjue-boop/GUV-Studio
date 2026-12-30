"""Network-free protocol intake, submission, enforcement and Tk integration."""
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol_fixture import protocol

from guvstudio.agent.access import Scope
from guvstudio.agent.tools import call
from guvstudio.core.models import Options, Source
from guvstudio.pipeline.runner import run
from guvstudio.records import client, convert, schema, submission


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, LOCALAPPDATA=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.image = self.root / "test.png"
        from PIL import Image

        Image.new("RGB", (60, 60)).save(self.image)
        self.src = Source(str(self.image), 0, None, 0, None)
        self.file, self.doc = protocol(self.root, self.src)

    def test_submit_and_recheck(self):
        with self.assertRaises(ValueError):
            submission.submit(self.doc, self.file, [self.src], ["A"])
        rid = submission.submit(self.doc, self.file, [self.src], ["A"], confirmed=True)
        bound = replace(self.src, record_id=rid)
        self.assertEqual(submission.require_sources([bound]), rid)
        with self.assertRaises(ValueError):
            submission.require_sources([replace(bound, pixel_um=0.5)])
        self.image.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            submission.require_sources([bound])
        submission.store(rid).write_text("{}")
        with self.assertRaises(ValueError):
            submission.read(rid)

    def test_missing_and_invalid(self):
        for key in ("groups", "inner_phase.lipids", "inner_phase.scaffolds"):
            self.assertIn(key, {g["path"] for g in schema.find_gaps(schema.blank_record())})
        self.doc["record"]["groups"] = []
        self.doc["gaps"] = []
        with self.assertRaises(ValueError):
            submission.submit(self.doc, self.file, [self.src], ["A"], confirmed=True)
        self.assertTrue(convert.apply_manual(self.doc, {"meta.date": "2026-02-31"}))
        self.assertTrue(convert.apply_manual(self.doc, {"imaging.size_unit": "unknown"}))
        self.assertEqual(schema.coerce("imaging.frame_interval_s", "1e-3"), (.001, None))
        self.assertTrue(convert.apply_manual(self.doc, {"groups[0].unknown": "x"}))
        self.assertEqual(self.doc["record"]["groups"], [])

    def test_analysis_blocks_before_planning(self):
        with patch("guvstudio.pipeline.runner._plans", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "实验记录"):
                run([self.src], Options(), self.root)
        scope = Scope(self.root / "out", self.root, True)
        args = dict(source="test.png", request_id="test")
        self.assertFalse(call(scope, "guv_analyze", args)["ok"])
        self.assertFalse(call(scope, "guv_analyze", dict(args, record_id="a"*64))["ok"])
        self.assertFalse(scope.projects.exists())

    def test_ordered_fallback_and_manual_protection(self):
        endpoints = [dict(url="https://example.org/anthropic", dialect="anthropic", key_env="FIRST"),
                     dict(url="https://example.com", dialect="openai", key_env="SECOND")]
        self.enterContext(patch.dict(os.environ, GUV_RECORD_ENDPOINTS=json.dumps(endpoints),
                                     FIRST="one", SECOND="two"))
        reply = {"choices": [{"message": {"content": '{"values":{"meta.title":"Extracted"}}'}}]}
        with patch.object(client, "_post", side_effect=[client.ApiError("offline"), reply]) as post:
            result = convert.convert_pdf(self.file, text="test", only=["抬头"], into=self.doc)
        self.assertEqual(result["record"]["meta"]["title"], "Synthetic")
        self.assertEqual(post.call_args_list[0].args[2]["x-api-key"], "one")
        self.assertEqual(post.call_args_list[1].args[2]["Authorization"], "Bearer two")
        with patch.object(client, "_post", side_effect=client.ApiError("offline")) as post:
            with self.assertRaises(client.ApiError):
                convert.convert_pdf(self.file, text="test")
            self.assertEqual(post.call_count, 2)
        with patch.object(client, "_post", side_effect=AssertionError):
            with self.assertRaises(client.ApiError):
                convert.convert_pdf(self.file)

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "desktop")
    def test_desktop(self):

        from guvstudio.desktop.window import App

        from guvstudio.cli import create_root

        root = create_root()
        root.withdraw()
        app = App(root)
        self.addCleanup(app.close)
        errors = []
        root.report_callback_exception = lambda *err: errors.append(err)
        app.add([self.image])
        with patch.object(app, "protocol_dialog") as open_form:
            app.simple.start(True)
            open_form.assert_called_once()
        from guvstudio.records import native
        dlg = app.protocol_dialog()
        self.assertTrue(dlg.upload.winfo_manager())
        fresh = native.blank(self.doc["origin"])
        with patch("guvstudio.records.intake.read_pdf", return_value="text"), patch(
                "guvstudio.records.intake.extract", side_effect=lambda *_: native.blank(fresh["origin"])) as extract:
            import time
            for _ in range(2):
                dlg.load(self.file, auto=True)
                limit = time.monotonic() + 4
                while dlg.running and time.monotonic() < limit:
                    root.update()
                    time.sleep(0.01)
                self.assertFalse(dlg.running)
                self.assertFalse(dlg.upload.winfo_manager())
                self.assertIsNone(dlg.doc["meta"]["title"])
                dlg.fields["meta.title"][0].set("previous")
                dlg.save()
            self.assertEqual(extract.call_count, 2)
        self.assertIsNotNone(dlg)
        self.doc["not_applicable"].pop("inner_phase.scaffolds")
        self.doc["record"]["inner_phase"].update(scaffolds=[{"name": "D"}],
                                                mix_components=[{"name": "M", "volume_ul": 4}])
        dlg.doc = self.doc
        dlg.render()
        self.assertFalse(dlg.editor.targets)
        self.assertEqual(dlg.doc["schema_version"], 2)
        self.assertIn("mix.inputs[0].n", dlg.fields)
        var = dlg.fields["lipid_preparation.inputs[0].n"][0]
        var.set("")
        self.assertEqual(len(dlg.editor.targets), 1)
        dlg.gap_button.invoke()
        self.assertIs(dlg.editor.last, dlg.editor.targets[0])
        var.set("abc")
        self.assertEqual(len(dlg.editor.targets), 1)
        var.set("1")
        self.assertFalse(dlg.editor.targets)
        dlg.collect()
        tube = dlg.doc["work_process"]["dispensing"]["tubes"][0]
        tube["inputs"].extend(dict(ingredient=ref, n=0, unit="µL") for ref in dlg.doc["ingredients"])
        dlg.render()
        dlg.save()
        self.assertEqual(json.loads(dlg.cache.read_bytes()), dlg.doc)
        old = dlg.cache
        dlg.load(self.file)
        self.assertNotEqual(dlg.cache, old)
        self.assertFalse(dlg.doc["ingredients"])
        dlg.import_json(old)
        self.assertEqual(dlg.doc["work_process"]["dispensing"]["tubes"][0], tube)
        root.update_idletasks()
        dlg.tabs.select(1)
        dlg.change_tab()
        dlg.save()
        with patch("tkinter.messagebox.askyesno", side_effect=[True, False]):
            dlg.submit()
        self.assertTrue(app.ready())
        self.assertFalse(errors)
