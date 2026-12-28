"""Local PDF evidence. Retain source cells separately from the model's answer."""
from pathlib import Path


def read(path):
    import pdfplumber

    pages = []
    with pdfplumber.open(Path(path)) as doc:
        for i, page in enumerate(doc.pages, 1):
            tables = sorted(page.find_tables(), key=lambda t: t.bbox[1])
            boxes = [t.bbox for t in tables]

            def outside(obj):
                x = (obj["x0"] + obj["x1"]) / 2
                y = (obj["top"] + obj["bottom"]) / 2
                return not any(l <= x < r and a <= y < b for l, a, r, b in boxes)

            pages.append(dict(page=i, readable=bool((page.extract_text() or "").strip()),
                              lines=[(line["top"], line["text"]) for line in page.filter(outside).extract_text_lines()],
                              tables=[dict(id=f"P{i}T{j}", bbox=t.bbox, rows=t.extract(),
                                           cells=[row.cells for row in t.rows])
                                      for j, t in enumerate(tables, 1)]))
    return pages


def render(table):
    rows = table["rows"]
    def row(values):
        return "| " + " | ".join((v or "").replace("|", r"\|").replace("\n", "<br>") for v in values) + " |"
    return "\n".join([row(rows[0]), row(["---"] * len(rows[0])), *map(row, rows[1:])])


def markdown(pages, *, index=False):
    blocks = []
    for p in pages:
        blocks.append(f"【第 {p['page']} 页】")
        parts = list(p["lines"])
        for t in p["tables"]:
            heading = f"\n### {t['id']} ({len(t['rows'])} rows)\n"
            parts.append((t["bbox"][1], heading if index else heading + render(t) + "\n"))
        blocks.extend(v for _, v in sorted(parts))
    return "\n".join(blocks)
