"""Offline, no-write checks for the two desktop experiment import entries."""

import base64
import io
import json
import sys
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.library import Library, store
from guvstudio.library.record_import import TEXT_LIMIT, import_draft
from guvstudio.library.session import DesktopLibrary, Workspace
from guvstudio.review.session import DesktopReviewServer


def sample_pdf(*lines):
    """In-memory ordinary PDF, one short line in Helvetica per page."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject(
        {NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
         NameObject("/BaseFont"): NameObject("/Helvetica")}
    )
    for line in lines:
        page = writer.add_blank_page(500, 500)
        if not line:
            continue
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 30 400 Td ({line}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    out = io.BytesIO()
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode("ascii")


class ImportTests(unittest.TestCase):
    def test_fields_and_page_evidence_preserve_blank_and_zero(self):
        reply = import_draft(dict(name="笔记.txt", text="""项目：教室演示
实验标题：分组记录
作者：A
成员：A、B
日期：2026年3月1日
## 实验目的
核对两组图像。
**观察：** 第 5 帧轮廓变暗。
第 6 帧恢复。
待核对：检查两种轮廓
分组：组一 | 甲 | 对照 | 01_00,02_00
条件项：室温 | 20 | °C
结果项：计数 | 0 | 个
开始时间：8:30
时间间隔：0.50 分钟
时区：UTC+08:00
DNA：标记样本
脂质：成分一 | 0 | mol%
染料： | Green
渗透压：内 | 1.00 | mOsm/kg
来源：观察本 | 2
"""))
        self.assertEqual(reply["warnings"], [])
        self.assertEqual(reply["pages"], 1)
        self.assertIn("组一", reply["evidence"]["groups.0"])
        self.assertIn("0.50", reply["evidence"]["template.timing.interval"])
        self.assertNotIn("conclusion", reply["draft"])
        record = store._normalize(reply["draft"])
        self.assertEqual(record["purpose"], "核对两组图像。")
        self.assertEqual(record["members"], ["A", "B"])
        self.assertEqual(record["date"], "2026-03-01")
        self.assertEqual(record["findings"], "第 5 帧轮廓变暗。\n第 6 帧恢复。")
        self.assertEqual(record["groups"][0]["fields"], "01_00,02_00")
        self.assertEqual(record["conditions"][0]["unit"], "°C")
        self.assertEqual(record["outcomes"][0]["value"], "0")
        template = record["template"]
        self.assertEqual(template["timing"]["start"], "08:30")
        self.assertEqual(template["timing"]["unit"], "min")
        self.assertEqual(template["timing"]["interval"], "0.50")
        self.assertEqual(template["timing"]["timezone"], "+08:00")
        self.assertEqual(template["dyes"][0]["name"], "")
        self.assertEqual(template["dyes"][0]["channel"], "Green")
        self.assertEqual(template["lipids"][0]["value"], "0")
        self.assertEqual(template["osmotic"][0]["value"], "1.00")
        self.assertEqual(template["dna"][0]["value"], "")
        self.assertEqual(record["sources"][-1]["name"], "笔记.txt")

    def test_multilingual_explicit_labels_only_and_conflicting_values(self):
        response = import_draft(dict(text="""Discard this unlabelled heading
Project: Classroom
Project: Other
Authors' day
Aim: Check the chart.
02
分组及视野
Observation: Label A was missing.
Other heading: Nothing to add
结论：待定
Group: A | Sample A | note | 01_00
Frame interval: 2 ms
Frame interval: 2 min
Date: 2024-02-31
Lipid: A | 2
"""))
        data = response["draft"]
        self.assertNotIn("date", data)
        self.assertNotIn("author", data)
        self.assertEqual(data["project"], "Classroom")
        self.assertEqual(data["purpose"], "Check the chart.")
        self.assertEqual(data["findings"], "Label A was missing.")
        self.assertEqual(data["conclusion"], "待定")
        self.assertEqual(data["groups"][0]["sample"], "Sample A")
        self.assertEqual(data["template"]["timing"], {"interval": "2", "unit": "ms"})
        self.assertNotIn("lipids", data["template"])
        self.assertEqual(len(response["warnings"]), 4)

    def test_only_readable_pdf_text_and_attribution(self):
        response = import_draft(dict(
            name=r"docs\chart.pdf", pdf=sample_pdf("Project: Campus", "", "Observation: Line A")
        ))
        self.assertEqual(response["pages"], 3)
        self.assertIn("第 2 页", response["warnings"][0])
        self.assertIn("第 3 页", response["evidence"]["findings"])
        self.assertEqual(response["draft"]["project"], "Campus")
        self.assertEqual(response["draft"]["findings"], "Line A")
        self.assertEqual(response["draft"]["sources"][0]["name"], "chart.pdf")
        self.assertNotIn("docs", str(response))
        with self.assertRaisesRegex(ValueError, "扫描件"):
            import_draft(dict(pdf=sample_pdf("")))

    def test_missing_values_are_not_invented(self):
        reply = import_draft(dict(text="An ordinary paragraph with no labels."))
        self.assertEqual(reply["draft"], {})
        self.assertTrue(reply["warnings"])
        for empty in ({}, dict(name="no-data.txt"), dict(text=""), dict(text="I" * (TEXT_LIMIT + 1))):
            with self.assertRaises(ValueError):
                import_draft(empty)

    def test_shared_desktop_endpoint_is_preview_only(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        project = base / "review"
        (project / "data").mkdir(parents=True)
        (project / "index.html").write_text("<html></html>", "utf8")
        (project / "data" / "study.js").write_text("window.GUV_STUDY={};", "utf8")
        library = Library(base)
        review, index = DesktopReviewServer(), DesktopLibrary()
        self.addCleanup(review.close)
        self.addCleanup(index.close)
        space = Workspace(library, None, base / "copies", "A")
        urls = [review._url(project, "index.html"), index.url(space)]
        before = {f.relative_to(base) for f in base.rglob("*")}
        doc = dict(name="notes.pdf", pdf=sample_pdf("Purpose: Check chart."))
        for url in urls:
            parsed = urlsplit(url)
            headers = {"Origin": f"{parsed.scheme}://{parsed.netloc}", "Content-Type": "application/json"}
            path = parsed.path.rsplit("/", 1)[0] + "/experiment-import"
            for payload, expected in [(doc, 200), ({"text": "目的：试用"}, 200), ({"text": ""}, 422)]:
                conn = HTTPConnection(parsed.hostname, parsed.port, timeout=8)
                with self.subTest(filename=parsed.path.split("/")[-1], expected=expected):
                    try:
                        conn.request("POST", path, json.dumps(payload).encode(), headers)
                        reply = conn.getresponse()
                        data = json.loads(reply.read())
                        self.assertEqual(reply.status, expected, data)
                        if expected == 200:
                            self.assertEqual(data, import_draft(payload))
                    finally:
                        conn.close()
        self.assertEqual(before, {f.relative_to(base) for f in base.rglob("*")})
        self.assertEqual(library.list_records(), [])
