"""Reproducible input sequences with identities specified before imaging.

Run with python -m tools.guvbench OUTPUT. The image pipeline receives only the OME
files. Reference masks allow overlap, so each object has its own packed bit.
"""

import argparse
import csv
import json
import math
import time
from pathlib import Path

import numpy as np
import tifffile

SCALE = 0.2
H, W, T = 320, 432, 15
SCENES = (
    "fade",
    "scales",
    "growth",
    "drift",
    "gaps",
    "motion",
    "late_jump",
    "crowd",
    "cross",
    "shapes",
    "brightfield",
)
PROFILES = ("legacy", "conservative", "adaptive")
SEEDS = (1201, 2203, 3307)


def bodies(scene, rng):
    crowded = scene == "crowd"
    rows, cols = (4, 6) if crowded else (3, 4)
    for i in range(rows * cols):
        y, x = divmod(i, cols)
        phase = rng.uniform(0, 2 * math.pi)
        r = rng.uniform(13, 24)
        cx, cy = (x + 0.5) * W / cols, (y + 0.5) * H / rows
        if scene == "scales":
            r = [7.5, 11, 21, 36][(x + y) % 4]
        if crowded:
            # Breathing doublets with occasional projected contact.
            r = rng.uniform(17, 22)
            cx = 72 + 144 * (x // 2) + (2 * (x % 2) - 1) * 22
        if scene == "cross":
            r = rng.uniform(14, 20)
        if scene in ("motion", "late_jump"):
            r = rng.uniform(11, 18)
        cx += rng.uniform(-3, 3)
        cy += rng.uniform(-4, 4)
        yield i + 1, cx, cy, r, phase, rng.uniform(0.72, 1.3)


def synth(scene, seed):
    """Pixel centres are zero-based; t in the annotation is one-based."""
    rng = np.random.default_rng([seed, SCENES.index(scene)])
    objects = list(bodies(scene, rng))
    masks = np.zeros((T, H, W), dtype=np.uint32)
    images = np.empty((T, 2, H, W), np.uint16)
    coords = []
    y, x = np.indices((H, W), dtype=np.float32)
    background = 160 + 90 * x / W + 30 * np.sin(2 * np.pi * y / H)
    bf = scene == "brightfield"
    for t in range(T):
        u = t / (T - 1)
        plane = background.copy() + (2600 if bf else 0)
        interior = background.copy()
        for idx, cx, cy, radius, a, contrast in objects:
            r = radius
            xx = cx + 2.4 * math.sin(0.42 * t + a)
            yy = cy + 2.1 * math.cos(0.31 * t + a)
            visible = True
            if scene == "growth":
                r *= 0.64 + 0.79 * (u if idx % 2 else 1 - u)
            if scene == "drift":
                xx += 24 * math.sin(4 * u)
                yy += 17 * math.sin(6 * u)
            if scene == "gaps":
                length = (idx - 1) % 4 + 1
                visible = not (idx % 5 and 4 + idx % 3 <= t < 4 + idx % 3 + length)
            if scene == "motion":
                xx += 25 * math.cos(a + t * 0.61)
                yy += 20 * math.sin(a + t * 0.61)
            if scene == "late_jump" and t >= 9:
                xx += 24 * math.cos(a)
                yy += 24 * math.sin(a)
            if scene == "crowd":
                xx += 8 * math.cos(a + t * 0.75)
                yy += 9 * math.sin(a + t * 0.75)
            if scene == "cross":
                # Paired projections pass each other, without changing their IDs.
                xx += (1 if idx % 2 else -1) * 106 * u
                yy += (1 if idx % 2 else -1) * ((idx - 1) // 4) * 7
            mode = ("circle", "rod", "ellipse", "lobed")[(idx - 1) % 4] if scene == "shapes" else "circle"
            radius_bound = 2 * r if mode != "circle" else r
            x0, x1 = max(0, int(xx - radius_bound - 10)), min(W, math.ceil(xx + radius_bound + 11))
            y0, y1 = max(0, int(yy - radius_bound - 10)), min(H, math.ceil(yy + radius_bound + 11))
            sl = np.s_[y0:y1, x0:x1]
            dx, dy = x[sl] - xx, y[sl] - yy
            angle = a + u * 0.45
            c, s = math.cos(angle), math.sin(angle)
            ax, ay = c * dx + s * dy, c * dy - s * dx
            if mode == "rod":
                dist = np.hypot(np.maximum(np.abs(ax) - 1.15 * r, 0), ay) - 0.55 * r
            elif mode == "ellipse":
                dist = np.hypot(ax / 1.42, ay / 0.77) - r
            elif mode == "lobed":
                dist = np.hypot(ax, ay) - r * (1 + 0.22 * np.cos(3 * np.arctan2(ay, ax)))
            else:
                dist = np.hypot(ax, ay) - r
            mask = dist <= 0
            area = int(mask.sum())
            assert area and not (mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any())
            signal = 1800 * contrast * ((1 - u) ** 2 if scene == "fade" else 1 - 0.18 * u)
            peak = 4600 * contrast * (0.7 if scene == "crowd" else 1)
            coords.append(
                [
                    t + 1,
                    idx,
                    int(visible),
                    mode,
                    round(xx, 5),
                    round(yy, 5),
                    area,
                    round(math.sqrt(area / math.pi), 5),
                    round(signal, 3),
                ]
            )
            if not visible:
                continue
            masks[t][sl] |= mask.astype(np.uint32) << (idx - 1)
            if bf:
                plane[sl] += contrast * (
                    1100 * np.exp(-0.5 * ((dist - 1.35) / 1.3) ** 2)
                    - 1350 * np.exp(-0.5 * ((dist + 1.25) / 1.3) ** 2)
                )
            else:
                plane[sl] += peak * np.exp(-0.5 * (dist / 1.15) ** 2)
            interior[sl] += signal / (1 + np.exp(np.clip((dist + 1.75) / 0.7, -40, 40)))
        for k, arr in enumerate((plane, interior)):
            raw = rng.poisson(np.maximum(arr, 0)) + rng.normal(0, 12, arr.shape)
            images[t, k] = np.clip(np.rint(raw), 0, 65535).astype("uint16")
    return images, masks, coords


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        w = csv.writer(out)
        w.writerow(header)
        w.writerows(rows)


def generate(folder, scene, seed):
    folder.mkdir(exist_ok=True, parents=True)
    images, masks, coords = synth(scene, seed)
    names = ["Brightfield" if scene == "brightfield" else "At647", "EGFP"]
    tifffile.imwrite(
        folder / "input.ome.tif",
        images,
        ome=True,
        photometric="minisblack",
        metadata=dict(
            axes="TCYX",
            Channel=dict(Name=names),
            PhysicalSizeX=SCALE,
            PhysicalSizeY=SCALE,
            PhysicalSizeXUnit="µm",
            PhysicalSizeYUnit="µm",
            TimeIncrement=10,
            TimeIncrementUnit="s",
        ),
    )
    write_csv(
        folder / "truth.csv",
        [
            "frame",
            "id",
            "visible",
            "shape",
            "x_px",
            "y_px",
            "area_px2",
            "equivalent_radius_px",
            "inner_amplitude_adu",
        ],
        coords,
    )
    np.savez_compressed(folder / "masks.npz", bits=masks)


def analyze_case(folder, work, scene, profile="recommended"):
    from guvstudio.api import Source, analyze, load_project
    from guvstudio.measurement.size import final_size

    bf = scene == "brightfield"
    source = Source(
        str((folder / "input.ome.tif").resolve()),
        1,
        None if bf else 0,
        0,
        SCALE,
        locator_channel=0,
        brightfield=0 if bf else None,
    )
    work.mkdir(exist_ok=True, parents=True)
    start = time.perf_counter()
    project = analyze(
        [source],
        {"µm": [0, 0]},
        work,
        workers=1,
        clear_only=False,
        stability="off",
        tracking_profile="recommended" if profile == "outline" else profile,
        strategy={"candidate_mode": "free_outline"} if profile == "outline" else None,
    )
    elapsed = round(time.perf_counter() - start, 3)
    f = load_project(project).fields[0]
    fits = f["simpleFits"]
    current = fits["current"]
    pending = {m["id"] for m in f.get("openIdentity", []) if m.get("provisional")}
    assert f["locator"] == 0 and len(f["frames"]) == T and f["pixelScale"] == SCALE
    assert set(fits["profiles"]) | {current} == set(PROFILES)
    rows = []
    for t, fr in enumerate(f["frames"]):
        assert t + 1 == fr["sourceFrame"]
        assert all(len(p[t]) == len(fr["objects"]) for p in fits["profiles"].values())
        for j, o in enumerate(fr["objects"]):
            ident = int(o[0].split("_G")[-1])
            if o[8] == "身份待定" or o[0] in pending:
                ident = -ident
            ids = {k: v[t][j] for k, v in fits["profiles"].items()}
            ids[current] = ident
            d, area = final_size(o, f.get("circleSize", False))
            rows.append(
                [
                    t + 1,
                    j,
                    fr.get("candidateKeys", [])[j] if fr.get("candidateKeys") else "",
                    o[1],
                    o[2],
                    (o[23] or 0) / (2 * SCALE),
                    d,
                    area,
                    *(ids[k] for k in PROFILES),
                ]
            )
    write_csv(
        folder / (profile + ".csv"),
        [
            "frame",
            "index",
            "candidate_key",
            "x_px",
            "y_px",
            "radius_px",
            "diameter_um",
            "area_um2",
            *PROFILES,
        ],
        rows,
    )
    record = dict(
        current=current,
        seconds=elapsed,
        profile=f["trackingProfile"],
        policy=f.get("detectionPolicy"),
        method=f.get("candidateMode"),
        locator=f["locator"],
        relink=f.get("relinkAudit", {}).get("settings"),
    )
    (folder / (profile + ".json")).write_text(
        json.dumps(record, indent=2, ensure_ascii=False), encoding="utf8"
    )
    return current, elapsed


def run_case(args):
    root, scene, seed, profile = args
    name = f"{seed}_{scene}"
    folder = root / "dataset" / name
    if not (folder / "truth.csv").is_file() or not (folder / "masks.npz").is_file():
        generate(folder, scene, seed)
    if profile == "generate" or (folder / (profile + ".json")).exists():
        return
    chosen, seconds = analyze_case(folder, root / "_runs" / name / profile, scene, profile)
    return name, chosen, seconds


def main():
    from concurrent.futures import ProcessPoolExecutor

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--seeds", type=int, nargs="+", default=SEEDS)
    p.add_argument("--scenes", nargs="+", choices=SCENES, default=SCENES)
    p.add_argument(
        "--profile",
        choices=(*PROFILES, "recommended", "generate", "alternatives", "outline"),
        default="recommended",
    )
    p.add_argument("--jobs", type=int, default=3)
    args = p.parse_args()
    tasks = [
        (args.output.resolve(), s, k, args.profile)
        for k in dict.fromkeys(args.seeds)
        for s in dict.fromkeys(args.scenes)
    ]
    if args.profile == "alternatives":
        reruns = []
        for root, scene, seed, _ in tasks:
            baseline = root / "dataset" / f"{seed}_{scene}" / "recommended.json"
            chosen = json.loads(baseline.read_text("utf8"))["current"]
            reruns.extend((root, scene, seed, p) for p in PROFILES if p != chosen)
        tasks = reruns
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for msg in pool.map(run_case, tasks):
            if msg:
                print(*msg, flush=True)


if __name__ == "__main__":
    main()
