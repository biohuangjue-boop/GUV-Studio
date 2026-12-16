"""Offline review of gaps and abrupt changes in a fixed cohort."""

import csv
from functools import lru_cache
from html import escape
from urllib.parse import urlencode

import cv2
import numpy as np

from guvstudio.segmentation.circle_size import best_circle
from guvstudio.tracking.recovery import center, correlation_search, frame_drift

HEADERS = [
    "视野",
    "GUV编号",
    "起始源帧",
    "结束源帧",
    "参考源帧",
    "触发原因",
    "图像复核结论",
    "参考直径",
    "原测直径",
    "复测圆直径",
    "尺寸单位",
    "往返匹配相关度",
    "复核位置X(px)",
    "复核位置Y(px)",
    "复核前拟合直径",
    "图像估计尺度比",
    "尺度匹配相关度",
    "缺口前参考源帧",
    "缺口后参考源帧",
    "前帧原图往返相关度",
    "后帧原图往返相关度",
    "重识别固定参考源帧",
    "重现前连续缺失源帧数",
    "重识别外观分数",
    "参考帧原图圆心往返相关度",
    "尺度追踪参考源帧",
    "定位边缘半径比",
    "尺度追踪匹配分数",
    "原位邻域固定参考源帧",
    "原位中心距除以参考半径",
    "原位缩放比",
    "原位最低往返相关度",
    "原位非对称纹理相关度",
    "整段追踪参考源帧",
    "整段追踪匹配分数",
    "整段追踪边缘支持比例",
    "整段追踪方向",
    "整段追踪匹配依据",
]


def native_identity_check(before, after, prior, current, shift, allow_scale=False):
    """Search around the drift-corrected reference circle, including competitors."""
    from guvstudio.tracking.temporal import _tracking_patch

    a = prior.get("centers") or {}
    b = current.get("centers") or {}
    radius = a.get("circle_radius_px")
    other = b.get("circle_radius_px")
    if radius is None or other is None or radius < 5:
        return None
    ratio = other / radius
    minimum, maximum = (0.5, 2.0) if allow_scale else (0.8, 1.25)
    if not minimum <= ratio <= maximum:
        return None
    old = np.array([a["circle_x"], a["circle_y"]], dtype=float)
    target = np.array([b["circle_x"], b["circle_y"]], dtype=float)
    expected = old + shift
    reach = int(min(64, np.ceil(0.80 * radius + 2)))
    if np.linalg.norm(target - expected) > reach - 1:
        return None
    half = (
        int(np.ceil(1.3 * max(radius, other))) + 2 * reach + 8
        if allow_scale
        else int(np.ceil(1.17 * radius)) + 2 * reach + 4
    )
    past = _tracking_patch(before, old, half)
    now = _tracking_patch(after, expected, half)
    if past is None or now is None:
        return None
    previous, p0 = past
    image, p1 = now
    if allow_scale:
        forward = scaled_match(previous, image, old - p0, expected - p1, radius, ratio, reach)
        reverse = scaled_match(image, previous, target - p1, target - shift - p0, other, 1 / ratio, reach)
    else:
        forward = correlation_search(previous, image, old - p0, expected - p1, radius, reach)
        reverse = correlation_search(image, previous, target - p1, target - shift - p0, radius, reach)
    if forward is None or reverse is None:
        return None
    error = max(np.linalg.norm(forward[0] + p1 - target), np.linalg.norm(reverse[0] + p0 - old))
    score = min(forward[1], reverse[1])
    return round(score, 4) if score >= 0.88 and error <= max(1.8, 0.13 * radius) else None


def scaled_match(source, target, original, expected, radius, factor, reach=5):
    """Verify a proposed change of scale using a resampled local template."""
    half = int(np.ceil(1.25 * radius * factor)) + 4
    axis = np.arange(-half, half + 1, dtype="float32") / factor
    xx, yy = np.meshgrid(axis + original[0], axis + original[1])
    if xx.min() < 0 or yy.min() < 0 or xx.max() >= source.shape[1] - 1 or yy.max() >= source.shape[0] - 1:
        return None
    template = cv2.remap(source, xx.astype("float32"), yy.astype("float32"), cv2.INTER_LINEAR)
    return correlation_search(
        template, target, np.array([half, half], dtype=float), expected, radius * factor, reach
    )


def review(tracks, initial, candidates, frames, plan, options, cancel):
    from guvstudio.core.geometry import track_guv_id
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, spatial_unit, tracking_channel

    src = plan["source"]
    scale = plan["size"] / 976
    times = plan["times"]

    @lru_cache(maxsize=2)
    def raw(t):
        return source_io.source_data(src).plane(plan["scene"], src.z, times[t], tracking_channel(src))

    @lru_cache(maxsize=4)
    def image(t):
        im = frames[t]["reg"]
        return None if im is None else im.astype("float32")

    @lru_cache(maxsize=16)
    def drift(ref, t):
        shift = frame_drift(image(ref), image(t))
        return np.zeros(2) if shift is None else shift

    def observed(o):
        return o.get("d") if o and o["edge_status"].startswith("原图") else None

    frame_index = {number + 1: t for t, number in enumerate(times)}
    pending = []
    # Prepare requests in frame order to share native planes between IDs.
    for i, track in enumerate(tracks):
        is_open = getattr(options, "cohort_mode", "forward") == "all_frames"
        t = min(track) if is_open else 0
        stop = max(track) + 1 if is_open else len(times)
        while t < stop:
            o = track.get(t)
            if t not in initial[i]:
                candidate = candidates[i].get(t)
                if candidate is None:
                    end = t
                    while end + 1 < stop and end + 1 not in initial[i] and end + 1 not in candidates[i]:
                        end += 1
                    ref = max((q for q in initial[i] if q < t), default=min(initial[i]))
                    pending.append((t, i, end, ref, "追踪缺测", None, None))
                    t = end + 1
                    continue
                evidence = candidate.get("sequence_evidence")
                ref = (
                    frame_index[evidence["ref_frame"]]
                    if evidence
                    else min(initial[i], key=lambda q: (abs(t - q), q))
                )
                pending.append((t, i, t, ref, "追踪寻回", candidate, None))
            if o is not None:
                if "pre_review_d" in o:
                    ref = o["review_reference"]
                    pending.append((t, i, t, ref, "圆边界复查", o, track[ref]["d"]))
                prev = [q for q in range(max(0, t - 5), t) if observed(track.get(q)) is not None]
                if prev:
                    ref = prev[-1]
                    baseline = float(np.median([track[q]["d"] for q in prev[-3:]]))
                    d = observed(o)
                    if d is None or abs(d - baseline) >= options.review_change_pct * 0.01 * baseline:
                        ref = min(reversed(prev[-3:]), key=lambda q: abs(track[q]["d"] - baseline))
                        pending.append((t, i, t, ref, "轮廓缺测" if d is None else "直径突变", o, baseline))
                    elif (
                        t == ref + 1
                        and np.linalg.norm(center(o) - center(track[ref])) > 0.65 * track[ref]["r"] / 2
                    ):
                        pending.append((t, i, t, ref, "位置跳变", o, baseline))
            t += 1
    rows = []
    for t, i, end, ref, reason, obj, baseline in sorted(pending, key=lambda x: (x[0], x[1], x[4])):
        cancel()
        track = tracks[i]
        anchor = track.get(ref)
        old = observed(track.get(t))
        x = y = alt = score = native_score = None
        bracket = (obj or {}).get("bracket_evidence")
        reid = (obj or {}).get("reacquisition_evidence")
        scale_evidence = (obj or {}).get("scale_tracking_evidence")
        local_evidence = (obj or {}).get("local_tracking_evidence")
        sequence = (obj or {}).get("sequence_evidence") or {}
        if obj is None:
            status = "双向搜索未取得可靠定位，保留缺测"
        else:
            p = center(obj)
            xy = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
            x, y = xy
            if anchor is not None and image(ref) is not None and image(t) is not None:
                q = center(anchor)
                r = anchor["r"] / 2
                m = correlation_search(image(ref), image(t), q, p, r, 4)
                back = correlation_search(image(t), image(ref), p, q, r, 4)
                if m and back and max(np.linalg.norm(m[0] - p), np.linalg.norm(back[0] - q)) <= 1.6:
                    score = round(min(m[1], back[1]), 4)
            # Start the verification fit from the reference size, independently
            # of the current contour that triggered the alert.
            seed = {
                **obj,
                "poly": None,
                "r": anchor["r"]
                if anchor is not None and not (scale_evidence or local_evidence or sequence)
                else obj["r"],
            }
            rerun = best_circle(raw(t), seed, scale, spatial_scale(src), src.membrane is not None)
            if rerun["edge_status"].startswith("原图"):
                alt = rerun["d"]
            rescaled = False
            if (
                score is None
                and alt is not None
                and anchor is not None
                and image(ref) is not None
                and image(t) is not None
            ):
                factor = alt / anchor["d"]
                if 0.65 <= factor <= 1.55 and abs(factor - 1) > 0.08 and np.linalg.norm(p - q) < 0.6 * r:
                    forward = scaled_match(image(ref), image(t), q, p, r, factor)
                    reverse = scaled_match(image(t), image(ref), p, q, r * factor, 1 / factor)
                    if (
                        forward
                        and reverse
                        and min(forward[1], reverse[1]) >= 0.88
                        and max(np.linalg.norm(forward[0] - p), np.linalg.norm(reverse[0] - q)) < 1.4
                    ):
                        score = round(min(forward[1], reverse[1]), 4)
                        rescaled = True
            competing = False
            if score is not None and np.linalg.norm(p - q) > 0.40 * r:
                expected = q + drift(ref, t)
                distance = np.linalg.norm(p - expected)
                if distance > 0.40 * r:
                    reach = int(min(40, np.ceil(distance + 0.50 * r + 2)))
                    broad = correlation_search(image(ref), image(t), q, expected, r, reach)
                    if broad is None or np.linalg.norm(broad[0] - p) > max(1.6, 0.20 * r):
                        competing = True
            if (
                reason == "追踪寻回"
                and (bracket or reid or scale_evidence or local_evidence or sequence)
                and score is None
                and alt is not None
                and anchor is not None
                and image(ref) is not None
                and image(t) is not None
            ):
                native_score = native_identity_check(
                    raw(ref),
                    raw(t),
                    anchor,
                    rerun,
                    drift(ref, t) * 2 * scale,
                    allow_scale=bool(scale_evidence or local_evidence or sequence),
                )
            if competing:
                status = "运动路径存在竞争匹配或歧义，疑似串号"
            elif native_score is not None:
                status = "参考帧原图与当帧圆边界支持寻回" + ("，已计入" if t in track else "，仅建议位置")
            elif reason == "追踪寻回" and bracket and score is None:
                status = "前后原图一致，另一次参考帧核查未确认身份"
            elif reason == "追踪寻回" and reid and score is None:
                status = "固定参考外观符合，重现身份待确认"
            elif reason == "追踪寻回" and scale_evidence and score is None:
                status = "缩放后找到候选，独立身份复核未通过"
            elif reason == "追踪寻回" and local_evidence and score is None:
                status = "原位邻域找到候选，独立身份复核未通过"
            elif reason == "追踪寻回" and sequence and score is None:
                status = "整段追踪已计入，独立身份复核未确认"
            elif score is None:
                status = "外观往返核对未通过，身份待确认"
            elif alt is None:
                status = "外观匹配，原图圆边界证据不足"
            elif reason == "追踪寻回":
                status = "外观与圆边界支持寻回" + ("，已计入" if t in track else "，仅建议位置")
            elif reason == "位置跳变":
                status = "往返外观与圆边界支持当帧位置"
            elif old is None:
                status = "外观与原图圆支持候选尺寸，待确认"
            elif abs(alt - old) <= 0.08 * old:
                status = (
                    "按半径缩放后外观匹配，原图圆支持尺寸变化"
                    if rescaled
                    else "外观匹配，原图圆也支持尺寸变化"
                )
            else:
                status = "外观匹配，原轮廓与复测圆的尺寸不一致"
        if reason == "圆边界复查":
            alt = old
            status = (
                "缩放复查改用同一边界，已计入" if old is not None else "图像尺度与圆尺寸冲突，正式尺寸留空"
            )
        rows.append(
            [
                plan["key"],
                track_guv_id(plan, i),
                times[t] + 1,
                times[end] + 1,
                times[ref] + 1,
                reason,
                status,
                baseline,
                old,
                alt,
                spatial_unit(src),
                score,
                x,
                y,
                *[(obj or {}).get(k) for k in ("pre_review_d", "review_scale", "review_score")],
                *(bracket or (None,) * 4),
                *(reid or (None,) * 3),
                native_score,
                *(scale_evidence or (None,) * 3),
                *(local_evidence or (None,) * 5),
                *(sequence.get(k) for k in ("ref_frame", "match", "support", "direction", "comparison")),
            ]
        )
    if (
        options.scale_tracking
        and options.segmentation_strategy == "best_circle"
        and getattr(options, "area_boundary", "follow") == "follow"
    ):
        for i, track in enumerate(tracks):
            cancel()
            last = None
            for t, o in sorted(track.items()):
                if observed(o) is None:
                    continue
                if last is not None:
                    ref, prior = last
                    before = prior["edge_status"].split(" · ")[0]
                    after = o["edge_status"].split(" · ")[0]
                    if (
                        prior.get("scale_tracking_evidence") or o.get("scale_tracking_evidence")
                    ) and before != after:
                        row = [
                            plan["key"],
                            track_guv_id(plan, i),
                            times[t] + 1,
                            times[t] + 1,
                            times[ref] + 1,
                            "圆边界定义变化",
                            f"{before} → {after}，跨帧直径需核对",
                            prior["d"],
                            o["d"],
                            None,
                            spatial_unit(src),
                        ]
                        rows.append(row + [None] * (len(HEADERS) - len(row)))
                last = t, o
    return rows


def write_review(root, rows, project=()):
    # Audit rows refer to source frame numbers. Join the final exported measurements,
    # including the independently accepted contour when the circle was rejected.
    measurements = {
        (f["key"], frame["sourceFrame"], o[0]): o
        for f in project
        for frame in f["frames"]
        for o in frame["objects"]
    }

    def geometry(field, frame, key):
        obj = measurements.get((field, frame, key))
        if obj is None:
            return (None, None, None, None, "未定位" if project else "未提供逐帧数据")
        return (
            obj[11],
            obj[4],
            obj[19] if len(obj) > 19 else None,
            obj[20] if len(obj) > 20 else None,
            obj[14],
        )

    quantity_headers = ["所选策略面积", "所选策略直径", "轮廓面积", "轮廓等效直径", "尺寸状态"]
    geometry_headers = [prefix + h for prefix in ("参考帧", "起始帧") for h in quantity_headers]
    rows = [list(row) + [None] * (len(HEADERS) - len(row)) for row in rows]
    with (root / "results/自动复核.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADERS + geometry_headers)
        for row in rows:
            w.writerow([*row, *geometry(row[0], row[4], row[1]), *geometry(row[0], row[2], row[1])])
    sections = []

    def resolved(row):
        return any(s in row[6] for s in ("支持尺寸变化", "支持当帧位置", "支持寻回", "改用同一边界"))

    groups = [
        ("需重点检查", [r for r in rows if not resolved(r) and r[5] != "追踪缺测"]),
        ("持续未定位", [r for r in rows if r[5] == "追踪缺测"]),
        ("图像证据支持", [r for r in rows if resolved(r)]),
    ]
    scale_matches = [row for row in rows if row[5] == "追踪寻回" and row[25] is not None]
    if scale_matches:
        groups.insert(0, ("尺度自适应追踪新增定位", scale_matches))
    local_matches = [row for row in rows if row[5] == "追踪寻回" and row[28] is not None]
    if local_matches:
        groups.insert(0, ("原位邻域寻回", local_matches))
    sequence_matches = [row for row in rows if row[5] == "追踪寻回" and row[33] is not None]
    if sequence_matches:
        groups.insert(0, ("整段原图连续追踪找回的位置", sequence_matches))
    for title, group in groups:
        items = []
        intervals = []
        for row in sorted(group, key=lambda v: (v[1], v[5], v[2])):
            if (
                intervals
                and not any(row[k] or intervals[-1][k] for k in (17, 21, 25, 28, 33))
                and row[5] in ("追踪寻回", "轮廓缺测")
                and intervals[-1][1] == row[1]
                and intervals[-1][5:7] == row[5:7]
                and intervals[-1][3] + 1 == row[2]
            ):
                intervals[-1][3] = row[3]
            else:
                intervals.append(list(row))
        for row in intervals:
            field, key, t, end, ref, kind, status, base, old, alt, unit = row[:11]
            initial, left, right = row[14], row[17], row[18]
            fixed, gap, appearance = row[21:24]
            scale_ref, radius_ratio, scale_score = row[25:28]
            local_ref, distance, local_ratio, local_score, texture = row[28:33]
            sequence_ref, sequence_score, edge_support, direction, cue = row[33:38]
            target = "index.html?" + urlencode(dict(guv=key, frame=t, ref=ref))
            references = str(ref)
            if left is not None:
                links = []
                for label, frame in [("前", left), ("后", right)]:
                    compare = "index.html?" + urlencode(dict(guv=key, frame=t, ref=frame))
                    links.append(f'<a href="{escape(compare)}">{label} {frame}</a>')
                references += " · " + " / ".join(links)
            if fixed is not None:
                compare = "index.html?" + urlencode(dict(guv=key, frame=t, ref=fixed))
                references += f' · <a href="{escape(compare)}">固定 {fixed}</a>'
                kind += f"（重现前缺失 {gap} 帧，外观分数 {appearance:.2f}）"
            if scale_ref is not None:
                compare = "index.html?" + urlencode(dict(guv=key, frame=t, ref=scale_ref))
                references += f' · <a href="{escape(compare)}">尺度参考 {scale_ref}</a>'
                kind += f"（边缘半径比 {radius_ratio:.2f}，匹配分数 {scale_score:.2f}）"
            if local_ref is not None:
                compare = "index.html?" + urlencode(dict(guv=key, frame=t, ref=local_ref))
                references += f' · <a href="{escape(compare)}">原位参考 {local_ref}</a>'
                kind += f"（原位邻域，中心距 {distance:.2f} 倍参考半径，尺度 {local_ratio:.2f}，往返 {local_score:.2f}，纹理 {texture:.2f}）"
            if sequence_ref is not None:
                kind += f"（整段原图连续追踪，{escape(direction)}{escape(cue or '')}匹配 {sequence_score:.2f}，边缘支持 {edge_support:.0%}）"
            name = str(t) if t == end else f"{t}–{end}"
            sizes = " / ".join(
                "—" if v is None else f"{v:.2f}" for v in (base, initial if initial is not None else old, alt)
            )
            area, diam, contour_area, contour_diam, edge_status = geometry(field, t, key)
            pair = lambda a, b: " / ".join("—" if v is None else f"{v:.2f}" for v in (a, b))
            items.append(
                f'<tr><td><a href="{escape(target)}">{escape(key)}</a></td><td>{name}</td><td>{references}</td>'
                f"<td>{escape(kind)} · {escape(status)}</td><td>{sizes} {unit}</td>"
                f"<td>{pair(area, contour_area)} {unit}²</td><td>{pair(diam, contour_diam)} {unit}</td>"
                f"<td>{escape(edge_status or '')}</td></tr>"
            )
        sections.append(
            f"<details><summary>{title}（{len(items)}）</summary><table><tr><th>编号</th><th>源帧</th>"
            "<th>参考帧</th><th>复核结论</th><th>参考 / 原测 / 复测圆直径</th>"
            "<th>起始帧面积<br>所选策略 / 轮廓</th><th>起始帧直径<br>所选策略 / 轮廓</th><th>起始帧尺寸状态</th></tr>"
            + "".join(items)
            + "</table></details>"
        )
    page = (
        '<!doctype html><meta charset="utf-8"><title>自动图像复核</title><style>body{max-width:1150px;margin:36px auto;'
        "padding:0 18px;font:16px/1.65 system-ui;color:#193b40}td,th{padding:6px 10px;text-align:left;border-bottom:1px solid #ddd}"
        "summary{cursor:pointer;font-weight:650;padding:10px}a{color:#006d72}</style><h1>自动图像复核</h1>"
        "<p>点击编号可并排查看事件起始帧和参考帧，浏览该编号的完整面积与直径曲线。面积为二维截面积。连续事件合并显示时，右侧尺寸对应起始帧。逐事件 CSV 包含参考帧和起始帧的最终测量值。复测圆直径单列保留供核对。</p>"
        '<a href="results/自动复核.csv">下载逐事件 CSV</a>　<a href="index.html">返回逐球复核</a>'
        + "".join(sections)
    )
    (root / "自动复核.html").write_text(page, encoding="utf8")
