"""Estimate 2-D geometric centers from the measured vesicle outlines."""

import cv2
import numpy as np

CENTER_METHODS = {"circle": "稳健圆拟合", "centroid": "轮廓面积质心"}


def _angular_gap(points, center):
    relative = points - center
    angles = np.sort(np.arctan2(relative[:, 1], relative[:, 0]))
    return np.max(np.diff(np.r_[angles, angles[0] + 2 * np.pi]))


def _fit_circle(points, origin):
    """Minimize radial residuals using a Huber-weighted geometric circle fit."""
    center = origin.copy()
    radius = np.median(np.linalg.norm(points - center, axis=1))
    for _ in range(12):
        vec = center - points
        distances = np.linalg.norm(vec, axis=1)
        if np.min(distances) < 1e-5:
            return None
        residual = distances - radius
        mad = np.median(np.abs(residual - np.median(residual)))
        huber = max(0.35, 1.5 * 1.4826 * mad)
        weights = np.sqrt(np.minimum(1.0, huber / np.maximum(np.abs(residual), 1e-9)))
        jacobian = np.column_stack((vec / distances[:, None], -np.ones(len(vec))))
        step, _, rank, _ = np.linalg.lstsq(jacobian * weights[:, None], -residual * weights, rcond=None)
        if rank < 3 or not np.all(np.isfinite(step)):
            return None
        center += step[:2]
        radius += step[2]
        if np.linalg.norm(step) < 1e-4:
            break
    if radius <= 0:
        return None
    return center, radius, np.linalg.norm(points - center, axis=1) - radius


def measure_centers(obj, native_size, preview_size=976):
    """Return native pixel-center coordinates and QC for both center definitions.

    The area centroid weights all enclosed pixels geometrically; the circle
    center fits the perimeter. The latter is only reported for near-circular
    outlines. This function never mutates the track, the contour, or its ROI.
    Circle RMSE describes contour shape agreement, not center uncertainty.
    """
    result = dict(
        centroid_x=None,
        centroid_y=None,
        circle_x=None,
        circle_y=None,
        circle_radius_px=None,
        circle_rmse_px=None,
        centroid_status="轮廓待复核",
        circle_status="轮廓待复核",
    )
    if obj is None:
        result.update(centroid_status="追踪缺测", circle_status="追踪缺测")
        return result
    supported = obj.get("edge_valid", obj.get("edge_status", "").startswith("原图"))
    closed = obj.get("edge_status") == obj.get("freeOutline") and obj.get("freeOutline") is not None
    support = obj.get("edge_support", 1.0)
    if not supported or obj.get("poly") is None or not closed and (support is None or support < 0.70):
        return result
    vertices = np.asarray(obj["poly"], dtype=float).reshape(-1, 2)
    if len(vertices) < (3 if closed else 12) or not np.all(np.isfinite(vertices)):
        return result
    scale = native_size / preview_size
    points = (vertices + 0.5) * scale - 0.5
    anchor = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
    # A partial arc can fit a circle with zero residual. Screen it before
    # treating the polygon's artificial closing chord as a membrane segment.
    steps = np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1)
    if not closed and (np.max(steps) > 0.18 * steps.sum() or _angular_gap(points, anchor) > np.pi / 3):
        result.update(centroid_status="轮廓覆盖不足", circle_status="轮廓覆盖不足")
        return result
    moments = cv2.moments((points - anchor).astype("float32"))
    area = moments["m00"]
    if area < np.pi * 2**2:
        return result
    centroid = anchor + np.array([moments["m10"], moments["m01"]]) / area
    if (
        not closed
        and cv2.pointPolygonTest((points - anchor).astype("float32"), tuple(centroid - anchor), False) < 0
    ):
        return result
    result.update(centroid_x=float(centroid[0]), centroid_y=float(centroid[1]), centroid_status="已测")
    if closed and len(vertices) < 12:
        return result

    fit = _fit_circle(points, centroid)
    if fit is None:
        result["circle_status"] = "拟合不稳定"
        return result
    center, radius, residual = fit
    rms = float(np.sqrt(np.mean(residual**2)))
    result["circle_rmse_px"] = rms
    inliers = np.abs(residual) <= max(1.0, 0.09 * radius)
    # Use ALL vertices for RMSE so a robust fit to a subset of an ellipse
    # or two touching vesicles cannot hide the poorly fitted remainder.
    rms_limit = min(0.12 * radius, max(0.8, 0.065 * radius))
    if rms > rms_limit or inliers.mean() < 0.80 or _angular_gap(points[inliers], center) > np.pi / 2:
        result["circle_status"] = "圆拟合偏差过大"
        return result
    if np.linalg.norm(center - centroid) > 0.20 * radius:
        result["circle_status"] = "拟合不稳定"
        return result
    result.update(
        circle_x=float(center[0]),
        circle_y=float(center[1]),
        circle_radius_px=float(radius),
        circle_status="已测",
    )
    return result
