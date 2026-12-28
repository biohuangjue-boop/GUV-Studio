"""Audit all fields without using annotated identities in detection or tracking."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from tools.guvbench import PROFILES, SCALE, T, write_csv
from tools.guvbench_scores import score


def read(folder, stem):
    with (folder / (stem + ".csv")).open(encoding="utf-8-sig") as f:
        frames = [[] for _ in range(T)]
        for r in csv.DictReader(f):
            if stem != "truth" or int(r["visible"]):
                frames[int(r["frame"]) - 1].append(r)
    return frames


def track(data, profile):
    return [
        [
            (
                int(o[profile]),
                float(o["x_px"]),
                float(o["y_px"]),
                float(o["equivalent_radius_px" if profile == "id" else "radius_px"]),
            )
            for o in fr
        ]
        for fr in data
    ]


def evaluate(folder, full=True, details=None):
    meta = json.loads((folder / "recommended.json").read_text("utf8"))
    choice = meta["current"]
    ann = read(folder, "truth")
    truth = track(ann, "id")
    common = read(folder, "recommended")
    seed, scene = folder.name.split("_", 1)
    for p in PROFILES:
        source = "recommended" if not full or p == choice else p
        samples = common if source == "recommended" else read(folder, p)
        if p != choice and full:
            assert json.loads((folder / (p + ".json")).read_text("utf8"))["current"] == p
        observed = track(samples, p)
        metrics = score(truth, observed)
        matches = metrics.pop("matches")
        if details is not None:
            for t, pairs in enumerate(matches):
                lookup = dict(pairs)
                for i, row in enumerate(ann[t]):
                    j = lookup.get(i)
                    hit = samples[t][j] if j is not None else None
                    actual_area = float(row["area_px2"]) * SCALE**2
                    area = float(hit["area_um2"]) if hit and hit["area_um2"] else None
                    details.append(
                        [
                            folder.name,
                            p,
                            t + 1,
                            row["id"],
                            row["shape"],
                            row["x_px"],
                            row["y_px"],
                            hit[p] if hit else "",
                            hit["candidate_key"] if hit else "",
                            round(actual_area, 6),
                            area,
                            round(100 * (area / actual_area - 1), 4) if area else "",
                        ]
                    )
        yield dict(case=folder.name, seed=seed, scene=scene, profile=p, recommended=p == choice, **metrics)


def combine(rows):
    res = {
        k: sum(r[k] for r in rows)
        for k in (
            "gt",
            "detected",
            "matched",
            "fn",
            "fp",
            "idtp",
            "idfp",
            "idfn",
            "pending",
            "switches",
            "wrong_links",
            "links",
            "consistent",
            "tracks",
        )
    }
    res["idf1"] = 2 * res["idtp"] / (res["gt"] + res["detected"])
    res["recall"] = res["matched"] / res["gt"]
    res["precision"] = res["matched"] / res["detected"] if res["detected"] else 0
    return res


def aggregate(root, full):
    per_case = defaultdict(list)
    rows = []
    details = []
    for folder in sorted((root / "dataset").iterdir()):
        if not (folder / "recommended.json").exists():
            continue
        per_case[folder.name] = list(evaluate(folder, full, details if full else None))
        rows.extend(per_case[folder.name])
    if not rows:
        raise ValueError("No completed analysis")
    mode = "full" if full else "fixed"
    write_csv(root / (mode + "_scores.csv"), list(rows[0]), [x.values() for x in rows])
    if full:
        write_csv(
            root / "identity_audit.csv",
            [
                "case",
                "profile",
                "frame",
                "truth_id",
                "shape",
                "truth_x",
                "truth_y",
                "predicted_id",
                "candidate_key",
                "ideal_area_um2",
                "measured_area_um2",
                "area_bias_pct",
            ],
            details,
        )
    winners = []
    cases = []
    for key, group in per_case.items():
        auto = next(r for r in group if r["recommended"])
        best = max(r["idf1"] for r in group)
        tied = [r for r in group if abs(r["idf1"] - best) < 1e-10]
        win = auto in tied
        winners.append(auto if win else min(tied, key=lambda r: r["wrong_links"]))
        cases.append(
            dict(
                case=key,
                scene=auto["scene"],
                choice=auto["profile"],
                best=[r["profile"] for r in tied],
                win=win,
                gap=best - auto["idf1"],
                scores=group,
            )
        )
    groups = {p: combine([r for r in rows if r["profile"] == p]) for p in PROFILES}
    groups["auto"] = combine([r for r in rows if r["recommended"]])
    groups["oracle"] = combine(winners)
    result = dict(groups=groups, cases=cases)
    (root / (mode + "_scores.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(
        mode,
        len(cases),
        "top including ties",
        sum(t["win"] for t in cases),
        "all tied",
        sum(len(t["best"]) == 3 for t in cases),
    )
    for p, r in groups.items():
        print(p, round(100 * r["idf1"], 2), r["switches"], r["wrong_links"], r["consistent"], r["tracks"])
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--fixed-only", action="store_true")
    a = p.parse_args()
    aggregate(a.root, False)
    if not a.fixed_only:
        aggregate(a.root, True)


if __name__ == "__main__":
    main()
