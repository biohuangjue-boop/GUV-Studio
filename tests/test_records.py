"""Record conversion without the network. Uses a hand-written extraction payload."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio.records.cli import render_markdown
from guvstudio.records.client import parse_json
from guvstudio.records.convert import _assemble, apply_manual
from guvstudio.records.schema import blank_record, fill, find_gaps, spec_prompt, walk_spec

PAYLOAD = {
    "values": {
        "meta.title": "Synthetic record A",
        "meta.date": "20240229",
        "meta.system_volume_ul": "12 ul 体系",
        "inner_phase.lipids": [
            {"name": "Demo-A", "stock_mg_per_ml": 20, "volume_ul": 11},
            {"name": "Demo-B", "stock_mg_per_ml": 20, "volume_ul": 5},
            {"name": "Demo-C", "volume_ul": 0.5, "channel": "膜区"},
        ],
        "inner_phase.crowder": {"name": "Polymer-X", "stock_g_per_l": 120, "final_g_per_l": 30},
        "inner_phase.atp": {"stock_mm": 12, "final_mm": 1.25},
        "inner_phase.protein": {"name": "Protein-Y", "stock_um": 4.25, "final_um": 0.1},
        "inner_phase.scaffolds": [{"name": "Sample-A", "amount_fmol": 1.75}],
        "membrane.centrifugation_rcf_g": "320g",
        "membrane.centrifugation_min": "7min",
        "incubation.temperature_c": 22,
        "incubation.duration_min": 13,
        "groups": [
            {"name": "1", "mix_ul": 7.25, "bsa_ul": 1, "atp_ul": 1, "scaffold_name": "Sample-A"},
            {"name": "2", "mix_ul": 9.75, "scaffold_name": "Sample-B"},
        ],
    },
    "evidence": {"inner_phase.atp.final_mm": "ATP 12mM(final 1.25mM)"},
    "ambiguities": [{"path": "imaging.size_unit", "reason": "原文没写像素标定"}],
}


class ReplyParsingTest(unittest.TestCase):
    def test_recovers_fields_before_a_break(self):
        # 模型偶尔漏逗号或写到一半断掉，已经填好的字段不该整节丢掉。
        self.assertEqual(parse_json('{"values": {"a": 1} "evidence": {"a": "x"}}'), {"values": {"a": 1}})
        self.assertEqual(parse_json('{"values": {"x": 1}, "evidence": {"x": "ab'), {"values": {"x": 1}})
        self.assertEqual(parse_json('```json\n{"values": {"b": [1, 2,],},}\n```'), {"values": {"b": [1, 2]}})

    def test_rejects_answers_without_json(self):
        with self.assertRaises(ValueError):
            parse_json("抱歉，我读不到这份文件。")


class SpecTest(unittest.TestCase):
    def test_paths_are_unique_and_prompted(self):
        paths = [path for path, node in walk_spec() if "fields" not in node]
        self.assertEqual(len(paths), len(set(paths)))
        prompt = spec_prompt()
        for path in ("inner_phase.lipids[].volume_ul", "membrane.centrifugation_rcf_g", "imaging.size_unit"):
            self.assertIn(path, prompt)

    def test_blank_record_lists_every_required_field(self):
        gaps = {gap["path"] for gap in find_gaps(blank_record())}
        self.assertIn("meta.title", gaps)
        self.assertIn("membrane.centrifugation_min", gaps)
        self.assertIsNone(blank_record()["incubation"]["temperature_c"])


class AssembleTest(unittest.TestCase):
    def setUp(self):
        self.document = _assemble(PAYLOAD, {"file": "t.pdf", "pages": 2, "mode": "text"})

    def test_values_land_in_the_right_rows(self):
        record = self.document["record"]
        self.assertEqual(record["meta"]["date"], "2024-02-29")
        self.assertEqual(record["meta"]["system_volume_ul"], 12.0)
        self.assertEqual(record["membrane"]["centrifugation_rcf_g"], 320.0)
        self.assertEqual(record["inner_phase"]["crowder"]["name"], "Polymer-X")
        self.assertEqual(len(record["groups"]), 2)
        self.assertEqual(record["groups"][1]["scaffold_name"], "Sample-B")

    def test_required_gaps_are_listed(self):
        gaps = {gap["path"]: gap for gap in self.document["gaps"]}
        self.assertIn("imaging.size_unit", gaps)
        self.assertEqual(gaps["inner_phase.lipids[].stock_mg_per_ml"]["rows"], [2])
        self.assertNotIn("inner_phase.atp.final_mm", gaps)

    def test_evidence_is_kept_per_field(self):
        self.assertEqual(
            self.document["sources"]["inner_phase.atp.final_mm"]["quote"], "ATP 12mM(final 1.25mM)"
        )

    def test_manual_fill_clears_the_gap_and_marks_the_source(self):
        problems = apply_manual(
            self.document, {"imaging.size_unit": "µm", "inner_phase.lipids[2].stock_mg_per_ml": "20 mg/mL"}
        )
        self.assertEqual(problems, [])
        self.assertEqual(self.document["gaps"], [])
        self.assertEqual(self.document["record"]["inner_phase"]["lipids"][2]["stock_mg_per_ml"], 20.0)
        self.assertEqual(self.document["sources"]["inner_phase.lipids[2].stock_mg_per_ml"]["from"], "manual")

    def test_manual_edit_targets_the_named_row(self):
        apply_manual(self.document, {"inner_phase.lipids[0].mol_pct": "70"})
        self.assertEqual(self.document["record"]["inner_phase"]["lipids"][0]["mol_pct"], 70.0)
        self.assertIsNone(self.document["record"]["inner_phase"]["lipids"][2]["mol_pct"])

    def test_empty_value_clears_the_field_and_its_source(self):
        apply_manual(self.document, {"inner_phase.crowder.name": ""})
        self.assertIsNone(self.document["record"]["inner_phase"]["crowder"]["name"])
        self.assertNotIn("inner_phase.crowder.name", self.document["sources"])

    def test_writing_the_next_index_appends_a_row(self):
        apply_manual(
            self.document,
            {"inner_phase.lipids[3].name": "Demo-C", "inner_phase.lipids[3].volume_ul": "0.5"},
        )
        rows = self.document["record"]["inner_phase"]["lipids"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[3]["name"], "Demo-C")
        self.assertEqual(rows[3]["volume_ul"], 0.5)

    def test_unproven_fields_are_listed(self):
        # 模型有时用常规值凑满必填项，没有原文引用的要单独列出来核对。
        self.assertIn("membrane.centrifugation_min", self.document["unverified"])
        self.assertNotIn("inner_phase.atp.final_mm", self.document["unverified"])
        # 整块赋值、又没有任何一项带引用的列表，同样说不出出处。
        self.assertIn("inner_phase.lipids", self.document["unverified"])

    def test_unknown_paths_are_reported_not_dropped_silently(self):
        problems = fill(self.document["record"], {"inner_phase.unknown": 1, "groups[9].note": "x"})
        self.assertEqual(len(problems), 2)

    def test_markdown_shows_labels_and_units(self):
        page = render_markdown(self.document)
        self.assertIn("终浓度=1.25 mM", page)
        self.assertIn("待补充", page)

    def test_document_is_json_serialisable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "实验记录.json"
            path.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema_version"], 1)


class LipidTableTests(unittest.TestCase):
    body = "lipid ：\nA (20mg/mL)\nB (20mg/mL)\nmaterial ：\ntube B A C\n1 5ul 11ul 0.5ul x3"

    def test_recovers_missing_volumes_by_header_not_row_order(self):
        from guvstudio.records.tables import reconcile

        doc = _assemble({"values": {"inner_phase.lipids": [{"name": "A"}, {"name": "B"}]}}, {})
        for _ in range(2):
            reconcile(doc, self.body)
        rows = doc["record"]["inner_phase"]["lipids"]
        self.assertEqual([(r["name"], r["volume_ul"]) for r in rows], [("A", 11), ("B", 5), ("C", .5)])
        self.assertIn("11ul", doc["sources"]["inner_phase.lipids[0].volume_ul"]["quote"])
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertEqual(next(g["rows"] for g in doc["gaps"] if "stock_mg" in g["path"]), [2])

    def test_keeps_manual_edits_and_rejects_ambiguous_tables(self):
        from guvstudio.records.tables import reconcile

        doc = _assemble({}, {})
        reconcile(doc, self.body + "\n2 20ul 30ul 1ul")
        reconcile(doc, self.body.replace("5ul", ""))
        self.assertEqual(doc["record"]["inner_phase"]["lipids"], [])
        reconcile(doc, self.body)
        path = "inner_phase.lipids[0].volume_ul"
        apply_manual(doc, {path: "22"})
        reconcile(doc, self.body)
        self.assertEqual(doc["record"]["inner_phase"]["lipids"][0]["volume_ul"], 22)
        self.assertEqual(doc["sources"][path]["from"], "manual")


if __name__ == "__main__":
    unittest.main()
