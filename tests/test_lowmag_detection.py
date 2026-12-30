"""Known ring phantoms for separating missed detections, size bias and screening.

Run the full desktop backend benchmark in a fresh directory:
    python tests/test_lowmag_detection.py --benchmark OUTPUT

These are illustrative pixel scales, not a calibrated 10x optical model. The
reported diameter errors use the membrane peak as a reference. A disk edge or
the inside of a bright rim measures a different physical landmark by design.
"""

import csv
import json
import math
import sys
import unittest
from collections import defaultdict
from pathlib import Path
from statistics import median

import numpy as np
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.core.geometry import SIDE
from guvstudio.core.models import Options
from guvstudio.desktop.jobs import RunSettings, run_snapshot
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.measurement.size import final_size
from guvstudio.pipeline.smart_overrides import clarity_preset
from guvstudio.review.apply import apply
from guvstudio.segmentation.free_outline import detect
from guvstudio.selection.postselection import load_project
from guvstudio.selection.relink_settings import normalize as relink

SCALE = 0.65
WIDTH = 976
DIAMETERS = (6, 8, 10, 12, 14, 16, 20, 26, 32, 48, 64)
MODES = {"outline": {"candidate_mode": "free_outline"}, "smart": {}, "peak": {"area_boundary": "rim"}}


def ring_sequence(length=5):
    rng = np.random.default_rng(97531)
    for t in range(length):
        rings, inside = rng.normal(300, 12, (WIDTH, WIDTH)), rng.normal(230, 9, (WIDTH, WIDTH))
        truth = []
        for row, brightness in enumerate((1400, 250)):
            for col, diameter in enumerate(DIAMETERS):
                x = 53 + col * 87 + 0.25 + 0.55 * t
                y = int(0.31 * WIDTH + row * 0.38 * WIDTH) + 0.5 + 0.36 * t
                left, top = int(x) - 40, int(y) - 40
                yy, xx = np.mgrid[top:top + 80, left:left + 80]
                distance = np.hypot(xx - x, yy - y) - diameter / 2
                rings[top:top + 80, left:left + 80] += brightness * np.exp(-(distance**2) / (2 * 0.9**2))
                inside[top:top + 80, left:left + 80] += 450 / (1 + np.exp(distance * 2))
                truth.append((x, y, diameter, brightness))
        yield np.rint(np.stack([rings, inside])).clip(0, 65535).astype("uint16"), truth


def identify(observations, truth):
    """Disjoint 2 px centre gates. A duplicate cannot increase recall."""
    matches = {}
    for centre, obj in observations:
        distance, i = min((math.dist(centre, pos[:2]), i) for i, pos in enumerate(truth))
        if distance <= 2 and (i not in matches or distance < matches[i][0]):
            matches[i] = distance, obj
    return {i: v for i, (_, v) in matches.items()}


def read_selected(folder, **changes):
    settings = dict(action="confirm")
    if changes:
        settings["selection"] = dict(
            clearOnly=False, clearStrictness="standard", topN=None,
            cohort={"mode": "all", "frames": {}}, **changes,
        )
    out = apply(folder, settings)
    with (out / "正式统计/入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {(int(r["原始帧"]), r["GUV编号"]): r["实测等效直径"] for r in csv.DictReader(stream)}


def benchmark(root):
    root.mkdir(parents=True, exist_ok=False)
    movie, truth = zip(*ring_sequence())
    tifffile.imwrite(
        root / "rings.ome.tif", np.stack(movie), photometric="minisblack", ome=True,
        metadata=dict(axes="TCYX", Channel={"Name": ["At647", "EGFP"]}, PhysicalSizeX=SCALE,
                      PhysicalSizeXUnit="µm", PhysicalSizeY=SCALE, PhysicalSizeYUnit="µm"),
    )
    inputs, errors = inspect_inputs([root / "rings.ome.tif"])
    if errors or len(inputs) != 1 or inputs[0].source.pixel_um != SCALE:
        raise ValueError("Synthetic OME stack did not import with its known calibration.")
    results = {}
    for name, overrides in MODES.items():
        clear, strictness = clarity_preset("quantity", overrides.get("candidate_mode"))
        launch = RunSettings(
            inputs=(("01", inputs[0].source),), destination=root / name,
            strategy={"detection_policy": "quantity", **overrides}, fit="recommended",
            cohort={"mode": "all", "frames": {}}, relink=relink(), clear=clear, strictness=strictness,
            stability="balanced", ranges={"µm": (0, 0)}, top_n=None, regions=Options.region_widths,
        )
        launch.destination.mkdir()
        folder = run_snapshot(
            launch, workers=1, count=None, existing=None, trial_project=None,
            parent_path=None, progress=lambda *args: None, stopped=lambda: False,
        )
        study = load_project(folder).study
        field = study["fields"][0]
        selected = read_selected(folder)
        all_rows = read_selected(folder, stability="off", ranges={"µm": [0, 0]})
        limited = read_selected(folder, stability="off", ranges={"µm": [10 * SCALE, 0]})
        if not selected.keys() <= all_rows.keys() or limited.keys() != {
            key for key, val in all_rows.items() if val and float(val) >= 10 * SCALE
        }:
            raise ValueError("Screening changed the underlying observations or used a different size.")
        results[name] = compare(field, truth, selected, all_rows, root / (name + ".csv"))
        results[name].update(
            selection_off=len(all_rows), selection_off_min10px=len(limited),
            area_boundary=field["areaBoundaryLabel"], strategy=field["smartTuning"]["selected"],
        )
        print(name, results[name], flush=True)
    (root / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")


def compare(field, truth, selected, all_rows, output):
    by_truth, by_id = defaultdict(set), defaultdict(set)
    total = matched = extra = small = small_matched = 0
    errors = []
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["帧", "真值编号", "峰强度", "膜峰直径(px)", "追踪编号", "实测直径(px)", "入选"])
        for frame, scene in zip(field["frames"], truth, strict=True):
            found = identify(((obj[1:3], obj) for obj in frame["objects"]), scene)
            matched += len(found)
            total += len(scene)
            extra += len(frame["objects"]) - len(found)
            for i, (_, _, diameter, brightness) in enumerate(scene):
                small += diameter <= 12
                small_matched += diameter <= 12 and i in found
                t, label, estimate = frame["sourceFrame"], None, None
                if i in found:
                    obj = found[i]
                    label = obj[0]
                    by_truth[i].add(label)
                    by_id[label].add(i)
                    size, _ = final_size(obj, field["circleSize"])
                    value = all_rows[t, label]
                    if (float(value) if value else None) != size:
                        raise ValueError("Mismatch between saved observations and confirmed diameter.")
                    if size is not None:
                        estimate = size / SCALE
                        errors.append(abs(estimate - diameter))
                writer.writerow([t, i + 1, brightness, diameter, label, estimate, int((t, label) in selected)])
    return dict(
        truth=total, matched=matched, extra=extra, small_truth=small, small_matched=small_matched,
        measured=len(errors), selected=len(selected), selected_measured=sum(bool(x) for x in selected.values()),
        split=sum(len(v) > 1 for v in by_truth.values()), mixed=sum(len(v) > 1 for v in by_id.values()),
        median_absolute_difference_from_peak_px=round(median(errors), 4) if errors else None,
    )


class LowMagnificationTests(unittest.TestCase):
    def test_duplicate_near_one_ring_cannot_cover_a_missed_neighbour(self):
        truth = [(10, 10, 6, 250), (40, 10, 6, 250)]
        found = identify([((9, 11), "duplicate"), ((10, 10), "best"), ((20, 10), "other")], truth)
        self.assertEqual(found, {0: "best"})

    def test_native_outline_preserves_large_controls_among_tiny_rings(self):
        image, truth = next(ring_sequence(1))
        objects, _ = detect(image[0], SIDE, SCALE, 1.0, "quantity", lambda: None)
        found = identify((((o["x"], o["y"]), o) for o in objects), truth)
        for i, (_, _, diameter, _) in enumerate(truth):
            if diameter >= 26:
                self.assertIn(i, found)
        # Retain space for improvements in small-object recall without rewarding duplicates.
        self.assertEqual(len(found), len(objects))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--benchmark":
        benchmark(Path(sys.argv[2]).resolve())
    else:
        unittest.main()
