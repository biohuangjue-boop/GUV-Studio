"""Preview one native contour. No preview changes a measurement or a project."""

import base64
import threading

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.imaging.sources import source_data
from guvstudio.project.originals import _attach, _restore_plan
from guvstudio.review.manual_track import next_id

METHODS = {
    "circle": "手动画圆",
    "free": "自由勾画",
    "previous": "沿用上一帧",
    "snap": "智能贴边",
    "propagate": "局部追踪",
    "restore": "恢复自动结果",
}


def _anchor(request, *, preview=False):
    if (
        not isinstance(request, dict)
        or type(request.get("frame")) is not int
        or request["frame"] < 1
        or type(request.get("create", False)) is not bool
        or not isinstance(request.get("field"), str)
        or not request["field"]
        or not isinstance(request.get("id"), str)
    ):
        raise ValueError("请指定视野、原始帧及编号。")
    if not request["id"] and not (
        preview and request.get("create") and request.get("action") in ("open", "image")
    ):
        raise ValueError("请先选择已有编号，或打开新增轮廓。")


def validate_batch(batch):
    _anchor(batch)
    edits = batch.get("edits")
    if not isinstance(edits, list) or not 1 <= len(edits) <= 11:
        raise ValueError("请选择要保存的帧，最多前后各 5 帧。")
    seen = set()
    for edit in edits:
        if (
            not isinstance(edit, dict)
            or type(edit.get("frame")) is not int
            or edit["frame"] in seen
            or edit["frame"] < 1
            or not isinstance(edit.get("method"), str)
            or edit["method"] not in METHODS
        ):
            raise ValueError("请检查重复帧、帧号和修正方式。")
        if (edit["frame"] != batch["frame"]) != (edit["method"] == "propagate"):
            raise ValueError("只能从锚点分别向前、向后重追。")
        if batch.get("create") and edit["method"] in ("restore", "previous"):
            raise ValueError("请先在当前帧画出新球的轮廓。")
        if edit["method"] != "restore":
            if type(edit.get("circle")) is not bool or not isinstance(edit.get("points"), list):
                raise ValueError("请提供完整轮廓。")
            if not 3 <= len(edit["points"]) <= 1024:
                raise ValueError("轮廓应包含 3 到 1024 个点。")
        seen.add(edit["frame"])


def locate(project, request):
    _anchor(request, preview=True)
    if project.study.get("previewOnly") or not project.study.get("simpleAnalysis"):
        raise ValueError("请在全段分析完成后修正轮廓。")
    field = next((f for f in project.fields if f["key"] == request["field"]), None)
    track = request["id"]
    if field is None:
        raise ValueError("请指定当前项目中的视野。")
    if request.get("create"):
        expected = next_id(field)
        if track and track != expected:
            raise ValueError("新增编号与当前项目不一致，请重新打开新增轮廓。")
        track = expected
    elif not any(find_row(fr, track) is not None for fr in field["frames"]):
        raise ValueError("请选择本视野已有的编号。")
    index = next((i for i, f in enumerate(field["frames"]) if f["sourceFrame"] == request["frame"]), None)
    if index is None:
        raise ValueError("本视野没有指定的原始帧。")
    return field, index, track


def find_row(frame, track):
    return next((row for row in frame["objects"] if row[0] == track), None)


def outline(field, index, track):
    if not 0 <= index < len(field["frames"]):
        return None
    frame = field["frames"][index]
    row = find_row(frame, track)
    if row is None:
        return None
    edit = frame.get("manualContours", {}).get(track)
    if edit:
        points, circle = edit["points"], edit["circle"]
    elif field.get("circleSize") and len(row) > 18 and row[18] and row[4] is not None:
        x, y, r = row[18]
        theta = np.arange(192) * (2 * np.pi / 192)
        points = np.column_stack((x + r * np.cos(theta), y + r * np.sin(theta))).tolist()
        circle = True
    else:
        poly = (row[21] if len(row) > 21 and row[19] is not None else None) or row[10]
        if not poly:
            return None
        points = (np.asarray(poly, dtype=float).reshape(-1, 2) + 0.5) * field["native"] / SIDE - 0.5
        if len(points) > 1024:
            points = points[np.linspace(0, len(points), 1024, endpoint=False, dtype=int)]
        points = points.tolist()
        circle = bool(field.get("circleSize"))
    return dict(frame=frame["sourceFrame"], points=points, circle=circle)


def verified_plan(project, field, indices, check, sources=None):
    inputs = dict(
        zip(dict.fromkeys(f["file"] for f in project.fields), _attach(project, sources), strict=True)
    )
    return _restore_plan(project, field, inputs[field["file"]], check, verify_indices=indices)


def raw_plane(plan, i, channel=None):
    ch = plan["locator"] if channel is None else channel
    if type(ch) is not int or ch not in [plan["locator"], *plan["channels"]]:
        raise ValueError("请选择本视野已有的通道。")
    if plan["availability"][i].get(ch):
        raise ValueError("此帧缺少原图通道。")
    source = plan["source"]
    return source_data(source).plane(plan["scene"], source.z, plan["times"][i], ch)


def image(plan, index, channel):
    plane = raw_plane(plan, index, channel)
    lo, hi = np.percentile(plane, [0.5, 99.92])
    if hi <= lo:
        lo, hi = float(plane.min()), float(plane.max())
    display = np.clip((plane.astype(np.float32) - float(lo)) * (255 / max(1.0, hi - lo)), 0, 255)
    ok, raw = cv2.imencode(".png", display.astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise ValueError("无法显示该帧原图。")
    return dict(
        image="data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
        width=plane.shape[1],
        height=plane.shape[0],
        channel=channel,
    )


def check_overlap(field, index, track, points):
    """Avoid assigning a second identity to a near-identical, existing observation."""
    xy = np.asarray(points, np.float32)
    center = (xy.max(0) + xy.min(0)) / 2
    size = np.ptp(xy, axis=0)
    hull = cv2.convexHull(xy)
    area = cv2.contourArea(hull)
    for row in field["frames"][index]["objects"]:
        if row[0] == track or not row[10]:
            continue
        if abs(row[1] - center[0]) > max(size[0] * 0.45, 2) or abs(row[2] - center[1]) > max(
            size[1] * 0.45, 2
        ):
            continue
        other = outline(field, index, row[0])
        if other:
            candidate = cv2.convexHull(np.asarray(other["points"], np.float32))
            shared = cv2.intersectConvexConvex(hull, candidate)[0]
            if shared > 0.72 * max(area, cv2.contourArea(candidate)):
                raise ValueError(f"与 {row[0]} 的轮廓高度重合，请先核对编号，避免重复计数。")


def propose(project, request):
    from guvstudio.measurement.manual_edges import snap, validate_outline

    field, idx, track = locate(project, request)
    frames = field["frames"]
    action = request.get("action")
    if action == "open":
        if request.get("create"):
            return dict(id=track, current=None, previous=None, edited=False)
        return dict(
            current=outline(field, idx, track),
            previous=outline(field, idx - 1, track),
            edited=track in frames[idx].get("manualContours", {}),
        )
    if action == "image":
        plan = verified_plan(project, field, [idx], lambda: None)
        return image(plan, idx, request.get("channel", field["locator"]))
    if action not in ("propagate", "snap") or type(request.get("circle")) is not bool:
        raise ValueError("请选择贴边或局部追踪。")
    points = validate_outline(request.get("points"), (field["height"], field["width"])).tolist()
    before, after = (request.get(k, 0) for k in ("before", "after"))
    if not all(type(n) is int and 0 <= n <= 5 for n in (before, after)):
        raise ValueError("前后各可追踪 0–5 帧。")
    if action == "snap":
        before = after = 0
    left, right = max(idx - before, 0), min(len(frames) - 1, idx + after)
    plan = verified_plan(project, field, range(left, right + 1), lambda: None)
    anchor = raw_plane(plan, idx)
    circle = request["circle"]
    result, warnings = [], []

    def predict(i, plane, prior, previous=None):
        proposal, score = snap(plane, prior, circle=circle, previous=previous)
        proposal = validate_outline(proposal, plane.shape).tolist()
        if previous is not None and score < 0.65:
            raise ValueError("边缘支持不足，已停止此方向的跟随。")
        check_overlap(field, i, track, proposal)
        from guvstudio.measurement.manual_edges import local_spike

        spike = local_spike(prior, proposal)
        if spike:
            warnings.append(f"第 {frames[i]['sourceFrame']} 帧局部边缘偏移约 {spike:.1f} px，建议放大核对。")
        result.append(
            dict(
                frame=frames[i]["sourceFrame"],
                points=proposal,
                circle=circle,
                confidence=round(float(score), 4),
            )
        )
        return proposal

    if action == "snap":
        predict(idx, anchor, points)
    else:
        for steps in (range(idx - 1, left - 1, -1), range(idx + 1, right + 1)):
            previous, prior = anchor, points
            for i in steps:
                try:
                    if track in frames[i].get("manualContours", {}):
                        raise ValueError("已有人工修正，已停止以免覆盖。")
                    plane = raw_plane(plan, i)
                    prior = predict(i, plane, prior, previous)
                    previous = plane
                except ValueError as exc:
                    warnings.append(f"第 {frames[i]['sourceFrame']} 帧 · {exc}")
                    break
    return dict(frames=sorted(result, key=lambda r: r["frame"]), warnings=warnings)


class ContourPreview:
    """Cache a single read-only project while drawing, never a raw image sequence."""

    def __init__(self):
        self.lock = threading.Lock()
        self.project = self.stamp = None

    def take(self, root):
        """Hand a verified snapshot to one writer, without a second multi-GB parse."""
        with self.lock:
            project, stamp = self.project, self.stamp
            self.project = self.stamp = None
            if project is not None and root == project.root:
                stat = (root / "data/study.js").stat()
                if stamp == (root, stat.st_size, stat.st_mtime_ns):
                    return project
        return None

    def read(self, root, request):
        from guvstudio.selection.postselection import load_project

        with self.lock:
            stat = (root / "data/study.js").stat()
            key = (root, stat.st_size, stat.st_mtime_ns)
            if key != self.stamp:
                self.project = None
                self.project = load_project(root)
                self.stamp = key
            return propose(self.project, request)
