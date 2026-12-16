"""Export the selected, measured observations in the laboratory's eight-column format."""

import csv
from collections import defaultdict
from pathlib import Path


def selected_references(root, stage, observations, fields, check):
    # Older projects may have sampled only part of each frame. Do not present
    # their intersection with the selection as a complete selected-group file.
    from guvstudio.core.geometry import REFERENCE_HEADERS

    available = {f["key"]: f for f in fields if f.get("referenceCsv") and f.get("referenceAll")}
    if not available:
        return []
    wanted = defaultdict(set)
    with (stage / observations).open(encoding="utf-8-sig", newline="") as handle:
        for n, row in enumerate(csv.DictReader(handle)):
            if n % 1024 == 0:
                check()
            key = row["视野编号"]
            if key in available:
                wanted[key].add((int(row["原始帧"]), row["GUV编号"]))
    output = []
    allowed = (Path(root) / "results" / "参考格式CSV").resolve()
    for i, (key, field) in enumerate(available.items(), 1):
        check()
        source = (Path(root) / field["referenceCsv"]).resolve()
        if not source.is_relative_to(allowed) or source.suffix.lower() != ".csv":
            raise ValueError("固定测量区参考表路径无效。")
        # Project templates download one file per field. Use a safe name even
        # for old projects containing labels with punctuation.
        name = "入选组参考格式/" + (key if key.replace("_", "").isdigit() else f"视野{i:03}") + ".csv"
        target = stage / name
        target.parent.mkdir(exist_ok=True)
        pending = wanted[key]
        with (
            source.open(encoding="utf-8-sig", newline="") as inp,
            target.open("x", encoding="utf8", newline="") as out,
        ):
            reader = csv.reader(inp)
            writer = csv.writer(out)
            if tuple(next(reader, ())) != REFERENCE_HEADERS:
                raise ValueError("参考表列名和当前版本不一致。")
            writer.writerow(REFERENCE_HEADERS)
            for n, row in enumerate(reader):
                if n % 1024 == 0:
                    check()
                if len(row) != len(REFERENCE_HEADERS):
                    raise ValueError("参考表行缺少列。")
                position = (int(row[1]), row[0])
                if position in pending:
                    writer.writerow(row)
                    pending.remove(position)
        if pending:
            raise ValueError(f"视野 {key} 的参考表缺少 {len(pending)} 条入选观测，请检查项目是否完整。")
        output.append(name)
    return output
