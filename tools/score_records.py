"""Score local annotated facts. No API, prompts or production imports."""
import csv
import json
import re
import sys
from pathlib import Path


def norm(s):
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]', '', str(s or '').lower())


def matches(row, query, group=False, ignore_row=False):
    name = row.get("name")
    if not isinstance(name, str) or name.lstrip().startswith(("[", "{")):
        return False
    if group:
        if ignore_row:
            name = re.sub(r"\s*\(row \d+\)$", "", name, flags=re.I)
        return re.sub(r'^(group|组)', '', norm(name)) == norm(query)
    key, _, layer = query.partition('@')
    label = norm(name)
    if layer:
        context = norm(name + str(row.get("note") or ""))
        if not (layer in context or {"outer":"外层","inner":"内层"}[layer] in context):
            return False
    target, *exclude = key.split("!")
    return any(term in label for term in target.split('|')) and not any(x in label for x in exclude)


def score(case, record, ignore_row=False):
    inner = record.get("inner_phase", {})
    checks = {}
    for kind, fields in (("lipids", ["volume_ul","stock_mg_per_ml"]),
                         ("groups", ["name"]), ("scaffolds", ["conc_ng_per_ul"])):
        rows = (record if kind == "groups" else inner).get(kind, [])
        for key in case.get(kind, []):
            items = [r for r in rows if matches(r, key, kind == "groups", ignore_row)]
            gold = [key] if kind == "groups" else case[kind][key]
            for field, want in zip(fields, gold if isinstance(gold, list) else [gold], strict=True):
                if want is None:
                    continue
                got = items[0].get(field) if len(items) == 1 else None
                status = "missing" if got is None else "ok" if field == "name" or got == want else "wrong"
                checks[f"{kind}/{key}/{field}"] = dict(status=status, expected=want, actual=got)
    return checks


if __name__ == "__main__":
    base = Path(sys.argv[1])
    summary = []
    for run in sys.argv[2:]:
        for case in json.loads((base / 'gold.json').read_text()):
            folder = base / run / Path(case['file']).stem
            stats = json.loads((folder / 'stats.json').read_text())
            if case['kind'] == 'unreadable':
                print(run, "OCR required", stats['status'])
                continue
            result = folder / 'result.json'
            doc = json.loads(result.read_text()) if result.exists() else {}
            checks = score(case, doc.get('record', {}))
            relaxed = score(case, doc.get("record", {}), ignore_row=True)
            summary.append(dict(run=run, file=case["file"], status=stats["status"],
                                checks=len(checks), correct=sum(c["status"]=="ok" for c in checks.values()),
                                relaxed=sum(v["status"]=="ok" for v in relaxed.values()),
                                wrong=sum(c["status"]=="wrong" for c in checks.values()),
                                missing=sum(c["status"]=="missing" for c in checks.values()),
                                calls_or_turns=stats["calls"], seconds=stats["seconds"], output_tokens=stats["output"],
                                gaps=len(doc.get("gaps", [])), unverified=len(doc.get("unverified", [])),
                                warnings=len(doc.get("warnings", []))))
            (folder / 'scores.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2))
            print(run, case['file'][:8], *(sum(c['status'] == k for c in checks.values())
                  for k in ('ok','wrong','missing')), stats['calls'],stats['seconds'],stats['input'],stats['output'])
            print(' '.join(k for k,v in checks.items() if v['status']!='ok'))

    if summary:
        with (base / "summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(summary[0]))
            writer.writeheader()
            writer.writerows(summary)
