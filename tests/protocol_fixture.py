"""Submit a synthetic record through the same local store as the application."""
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter

from guvstudio.records import convert, submission


def protocol(root, src):
    pdf = Path(root) / "protocol.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(pdf)
    doc = submission.draft(pdf)
    doc["not_applicable"] = {path: "Synthetic image fixture" for path in submission.OPTIONAL}
    errors = convert.apply_manual(doc, {
        "meta.title": "Synthetic", "meta.date": "2026-01-01",
        "groups[0].name": "A", "inner_phase.lipids[0].name": "test",
        "inner_phase.lipids[0].stock_mg_per_ml": 1, "inner_phase.lipids[0].volume_ul": 1,
        "imaging.size_unit": "µm" if src.pixel_um else "px",
    })
    assert not errors, errors
    return pdf, doc


def submitted(root, src):
    pdf, doc = protocol(root, src)
    return submission.submit(doc, pdf, [src], ["A"], confirmed=True)


def submit_desktop(app, folder):
    pdf, doc = protocol(folder, next(iter(app.sources.values())))
    dialog = app.protocol_dialog(pdf)
    dialog.doc = doc
    dialog.render()
    with patch("tkinter.messagebox.askyesno", side_effect=[True, False]):
        dialog.submit()
    assert app.ready()
