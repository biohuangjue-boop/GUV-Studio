import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from guvstudio.records import narrative, reverse, schema


class NarrativeTests(unittest.TestCase):
    def test_sdk_no_steps_never_uses_template(self):
        doc = schema.new_document()
        raw = "# Test\n\nagent prose\n"
        result = {"markdown": raw, "input": {"record": doc["record"]}}
        with TemporaryDirectory() as folder, patch.object(reverse, "run", return_value=result) as agent, \
                patch.object(narrative, "render", side_effect=AssertionError):
            path = Path(folder) / "example.md"
            narrative.write(doc, path, sdk=True)
            agent.assert_called_once()
            self.assertEqual(path.read_text(), raw)
            self.assertEqual(json.loads(path.with_suffix(".reverse.json").read_text())["markdown"], raw)

    def test_layer_optional_and_supplement_separate(self):
        doc = schema.new_document()
        doc["record"]["inner_phase"]["lipids"] = [{"name": "A"}, {"name": "B", "note": "Outer layer"}]
        doc["record"]["membrane"]["mineral_oil_ul"] = 123
        data = reverse.prepare(doc, profile=None)
        self.assertNotIn("supplement", data)
        self.assertEqual(data["record"]["membrane"]["mineral_oil_ul"], 123)
        self.assertNotIn("layer", data["record"]["inner_phase"]["lipids"][0])
        self.assertEqual(data["record"]["inner_phase"]["lipids"][1]["layer"], "outer")
        self.assertNotIn("layer", doc["record"]["inner_phase"]["lipids"][1])

    def test_audit_flags_changed_steps_and_measurements(self):
        doc = schema.new_document()
        doc["record"]["steps"] = [{"action": "read 12"}]
        doc["record"]["inner_phase"]["lipids"] = [{"name":"A", "volume_ul":12}]
        data = reverse.prepare(doc, profile=None)
        result = dict(input=data, markdown="# x\nread 12\n| A | — | — | 12 | — |")
        self.assertEqual(reverse.audit(result), [])
        result["markdown"] = result["markdown"].replace("12", "17")
        self.assertEqual(len(reverse.audit(result)), 2)

    def test_table_and_no_steps(self):
        doc = schema.new_document()
        doc["record"]["groups"] = [{"name":"A|B", "water_ul":0}]
        text = narrative.render(doc)
        self.assertIn(r"A\|B | 0", text)
        self.assertIn("没有记录操作步骤", text)

    def test_offline_no_overwrite(self):
        doc = schema.new_document()
        doc["record"]["steps"] = [{"action": "A"}]
        with TemporaryDirectory() as folder, patch.object(reverse, "run") as edit:
            path = Path(folder)/"example.md"
            narrative.write(doc, path)
            with self.assertRaises(FileExistsError):
                narrative.write(doc, path, sdk=True)
            edit.assert_not_called()

    def test_ambiguous_agitation_and_oil_overwrite(self):
        doc = schema.new_document()
        doc["record"]["membrane"]["mineral_oil_ul"] = 22
        doc["record"]["inner_phase"]["lipids"] = [{"name": "A"}]
        with TemporaryDirectory() as folder:
            profile = Path(folder) / "local.json"
            profile.write_text(json.dumps(dict(source="manual", solvent="X", solvent_ul=7, mineral_oil_ul=19,
                                               order="as supplied", agitation=None, note="pending")))
            data = reverse.prepare(doc, profile)
            self.assertEqual(data["record"]["membrane"]["mineral_oil_ul"], 22)
            self.assertEqual(data["supplement"]["mineral_oil_ul"], 19)
            result = dict(input=data, markdown="# Doc\n| A | — | — | — | |\n## 用户补充\nX 7 µL，19 µL，振荡已确认")
            self.assertTrue(any("振荡" in x for x in reverse.audit(result)))
            result["markdown"] = result["markdown"].replace("已确认", "待确认")
            self.assertEqual(reverse.audit(result), [])

    def test_agent_error_never_writes_template(self):
        with TemporaryDirectory() as folder, patch.object(reverse, "run", side_effect=ValueError("failed")):
            path = Path(folder) / "out.md"
            with self.assertRaises(ValueError):
                narrative.write(schema.new_document(), path, sdk=True)
            self.assertFalse(path.exists())
            self.assertFalse(path.with_suffix(".reverse.json").exists())
