"""Offline comparison with a held-out manifest and long-form group labels."""
import argparse
import csv
import json
import re
from pathlib import Path

from score_records import norm, score


def match(label, item, doc, aliases):
    ref = item["ingredient"]
    name = doc["ingredients"].get(ref, {}).get("name") or ref
    a, b = norm(label), norm(name)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return any(a in group and b in group for group in aliases)


def evaluate(root, manifest, groups):
    with groups.open(encoding="utf-8-sig") as stream:
        labels = list(csv.reader(stream))[1:]
    output = []
    for case in json.loads(manifest.read_text()):
        if case["kind"] == "unreadable":
            continue
        folder = root / Path(case["file"]).stem
        d = json.loads((folder / "result.json").read_text())
        if d["origin"]["sha256"] != case["sha256"]:
            raise ValueError("Source mismatch")
        items, p = d["ingredients"], d["work_process"]
        tubes = p["dispensing"]["tubes"]
        lipids = [dict(items[x["ingredient"]], volume_ul=x["n"])
                  for x in p["lipid_preparation"]["inputs"] if items[x["ingredient"]]["kind"] == "lipid"]
        dna = [v for v in items.values() if v["kind"] == "dna"]
        checks = score(case, dict(groups=tubes, inner_phase=dict(lipids=lipids, scaffolds=dna)))
        (folder / "scores.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2))
        aliases = [key.split("|") for key in case.get("scaffolds", {})]
        details = []
        for filename, group, label, n, *prior in labels:
            if not folder.name.startswith(filename):
                continue
            matches = [x for t in tubes if re.sub(r"^group", "", norm(t["name"])) == norm(group)
                       for x in t["inputs"] if match(label, x, d, aliases)]
            ok = (len(matches) == 1 and matches[0]["n"] == float(n)
                  and matches[0]["unit"].lower() in ("ul", "µl", "μl"))
            details.append([filename, group, label, n, *prior, "匹配" if ok else "待核对"])
        output.extend(details)
        print(folder.name[:8], sum(v["status"] == "ok" for v in checks.values()), len(checks),
              sum(r[-1] == "匹配" for r in details), len(details))
    with (root / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["记录", "组", "原文成分", "原文值", "最初版", "上一版", "当前版"])
        writer.writerows(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("root", "manifest", "groups"):
        parser.add_argument(name, type=Path)
    evaluate(**vars(parser.parse_args()))
