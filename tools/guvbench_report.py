"""Build a local, interactive, read-only report from the numeric benchmark outputs."""

import argparse
import base64
import json
from pathlib import Path

import cv2
import numpy as np
import tifffile

from tools.guvbench import PROFILES, SCALE, SCENES, H, T, W, write_csv
from tools.guvbench_evaluate import combine, read, track
from tools.guvbench_scores import score


def preview(a, bf):
    v = (a.astype(np.float32) - (1200 if bf else 120)) * (255 / (3300 if bf else 4200))
    ok, buf = cv2.imencode(".jpg", np.clip(v, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise ValueError("Preview error")
    return base64.b64encode(buf).decode("ascii")


def contours(field, name, detections):
    # Save a simplified presentation copy of the app's displayed outlines.
    # Scores and sizes always use the original numeric observations.
    dest = field / (name + "_geometry.json")
    if dest.exists():
        data = json.loads(dest.read_text("utf8"))
        if data["keys"] == [[d["candidate_key"] for d in fr] for fr in detections]:
            return data["lines"]
    from guvstudio.api import load_project

    projects = [
        p
        for p in (field.parent.parent / "_runs" / field.name / name).iterdir()
        if (p / "data" / "study.js").exists()
    ]
    if len(projects) != 1:
        raise ValueError("Expected one analysis directory under " + str(projects))
    app = load_project(projects[0])
    f = app.fields[0]
    scale = f["native"] / app.study["preview"]
    outlines = []
    for frame, fr in zip(f["frames"], detections, strict=True):
        row = []
        for j, (o, d) in enumerate(zip(frame["objects"], fr, strict=True)):
            assert d["candidate_key"] == frame["candidateKeys"][j]
            if not d["area_um2"]:
                row.append([])
                continue
            if f.get("circleSize") and o[14].startswith("原图") and o[18]:
                x, y, r = o[18]
                phi = np.arange(32) * np.pi / 16
                a = np.column_stack((x + r * np.cos(phi), y + r * np.sin(phi)))
            else:
                a = (np.array(o[21] or o[10] or [], dtype="float32").reshape(-1, 2) + 0.5) * scale - 0.5
            if a.size:
                a = cv2.approxPolyDP(a.astype("float32"), 0.42, True).ravel()
            row.append(np.rint(a * 10).astype(int).tolist())
        outlines.append(row)
    dest.write_text(
        json.dumps(
            dict(keys=[[d["candidate_key"] for d in fr] for fr in detections], lines=outlines),
            separators=(",", ":"),
        ),
        encoding="utf8",
    )
    return outlines


def audit(field, truth, profile, name, events, stats):
    info = json.loads((field / (name + ".json")).read_text("utf8"))
    assert info["current"] == profile
    detections = read(field, name)
    outlines = contours(field, name, detections)
    refs, pred = track(truth, "id"), track(detections, profile)
    result = score(refs, pred)
    drawn = []
    last_true = {}
    last_pred = {}
    wrong = swaps = missed = 0
    for t, pairs in enumerate(result.pop("matches")):
        mapping = {j: i for i, j in pairs}
        omitted = sorted(set(range(len(refs[t]))) - set(mapping.values()))
        current = []
        for i in omitted:
            missed += 1
            events.append([field.name, name, profile, t + 1, refs[t][i][0], "", "", "miss"])
        for j, (assigned, x, y, r) in enumerate(pred[t]):
            actual = refs[t][mapping[j]][0] if j in mapping else 0
            wrong_link = changed = False
            if actual and assigned > 0:
                wrong_link = last_pred.get(assigned, actual) != actual
                changed = last_true.get(actual, assigned) != assigned
                if wrong_link:
                    events.append(
                        [
                            field.name,
                            name,
                            profile,
                            t + 1,
                            actual,
                            assigned,
                            last_pred[assigned],
                            "wrong_link",
                        ]
                    )
                    wrong += 1
                if changed:
                    events.append(
                        [field.name, name, profile, t + 1, actual, assigned, last_true[actual], "switch"]
                    )
                    swaps += 1
                last_pred[assigned] = actual
                last_true[actual] = assigned
            color = 4 if not actual else 3 if assigned < 0 else 2 if wrong_link else 1 if changed else 0
            current.append([assigned, round(x, 2), round(y, 2), round(r, 2), actual, color, outlines[t][j]])
            if actual:
                ref = truth[t][mapping[j]]
                area = detections[t][j]["area_um2"]
                ideal = float(ref["area_px2"]) * SCALE**2
                stats.append(
                    [
                        field.name,
                        name,
                        profile,
                        t + 1,
                        actual,
                        ref["shape"],
                        assigned,
                        round(ideal, 6),
                        area,
                        round(100 * (float(area) / ideal - 1), 3) if area else "",
                    ]
                )
        drawn.append([current, omitted])
    assert (wrong, swaps, missed) == (result["wrong_links"], result["switches"], result["fn"])
    return dict(profile=profile, method=info["method"], frames=drawn, score=result)


def pack(root):
    totals = json.loads((root / "full_scores.json").read_text("utf8"))
    fixed = json.loads((root / "fixed_scores.json").read_text("utf8"))
    data = []
    events = []
    stats = []
    outline = []
    for record in totals["cases"]:
        folder = root / "dataset" / record["case"]
        scene = record["scene"]
        meta = json.loads((folder / "recommended.json").read_text("utf8"))
        truth = read(folder, "truth")
        masks = np.load(folder / "masks.npz")["bits"]
        with tifffile.TiffFile(folder / "input.ome.tif") as f:
            assert f.series[0].axes == "TCYX"
            images = f.asarray()
        assert images.shape == (T, 2, H, W) and images.dtype == np.uint16
        actual = []
        for t, rows in enumerate(truth):
            layer = []
            all_bits = 0
            for row in rows:
                ident = int(row["id"])
                bit = 1 << (ident - 1)
                all_bits |= bit
                mask = ((masks[t] & bit) > 0).astype("uint8")
                assert int(mask.sum()) == int(row["area_px2"])
                contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                assert len(contours) == 1
                poly = cv2.approxPolyDP(contours[0], 0.65, True).ravel().tolist()
                layer.append([ident, round(float(row["x_px"]), 2), round(float(row["y_px"]), 2), poly])
            assert int(np.bitwise_or.reduce(masks[t].ravel())) == all_bits
            actual.append(layer)
        profiles = {}
        for k in PROFILES:
            name = "recommended" if k == record["choice"] else k
            profiles[k] = audit(folder, truth, k, name, events, stats)
            report = next(r for r in record["scores"] if r["profile"] == k)
            assert all(report[key] == v for key, v in profiles[k]["score"].items())
        if (folder / "outline.json").exists():
            special = json.loads((folder / "outline.json").read_text("utf8"))["current"]
            profiles["outline"] = audit(folder, truth, special, "outline", events, stats)
            outline.append(dict(case=folder.name, profile=special, **profiles["outline"]["score"]))
        data.append(
            dict(
                info=record,
                reason=meta["profile"]["reason"],
                evidence=meta["profile"]["evidence"],
                truth=actual,
                results=profiles,
                images=[
                    [preview(a, scene == "brightfield" and k == 0) for k, a in enumerate(pair)]
                    for pair in images
                ],
            )
        )
    write_csv(
        root / "events.csv",
        [
            "case",
            "run",
            "profile",
            "frame",
            "truth_id",
            "pred_id",
            "previous_truth_for_wrong_link_or_previous_pred_for_switch",
            "event",
        ],
        events,
    )
    write_csv(
        root / "areas.csv",
        [
            "case",
            "run",
            "profile",
            "frame",
            "truth_id",
            "shape",
            "pred_id",
            "ideal_um2",
            "measured_um2",
            "relative_error_pct",
        ],
        stats,
    )
    if outline:
        write_csv(root / "outline.csv", list(outline[0]), [r.values() for r in outline])
        print("Free outline:", combine(outline))
    summary = []
    for s in SCENES:
        for p in ("auto", *PROFILES, "outline"):
            selected = [
                q["results"][q["info"]["choice"] if p == "auto" else p]["score"]
                for q in data
                if q["info"]["scene"] == s and (p != "outline" or p in q["results"])
            ]
            if selected:
                summary.append(dict(scene=s, method=p, **combine(selected)))
    write_csv(root / "scene_summary.csv", list(summary[0]), [r.values() for r in summary])
    note = "追踪分数不评价轮廓面积是否准确。"
    if outline:
        totals["groups"]["outline"] = combine(outline)
        values = [r[-1] for r in stats if r[0].endswith("_shapes") and r[1] == "outline" and r[-1] != ""]
        if values:
            note += f"在异形场景中，按实际轮廓找到的 {len(values)} 个有效面积相对模拟膜中线的面积偏差中位数为 {float(np.median(values)):+.1f}%。内侧梯度、膜峰和外侧边缘的面积定义不同。"
    payload = dict(data=data, groups=totals["groups"], fixed=fixed["groups"], summary=summary, note=note)
    template = Path(__file__).with_name("guvbench_view.html")
    if template.is_file():
        html = template.read_text("utf8").replace(
            "/*PAYLOAD*/",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
                "</", "<\\/"
            ),
        )
        (root / "查看追踪对照.html").write_text(html, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    pack(parser.parse_args().root)
