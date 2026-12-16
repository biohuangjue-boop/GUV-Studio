"""Calibration dependencies shared by full analysis and interactive review."""

DETECTION_KEYS = ("keyframes", "sensitivity", "candidate_mode", "segmentation_strategy")


def same_detection(first, second):
    return all(first.get(k) == second.get(k) for k in DETECTION_KEYS)


def adjusted_calibration(audit, strategy):
    selected = dict(audit["selected"])
    for key in ("core", "smart_bridge", "center_method"):
        selected.pop(key, None)
        if key in strategy:
            selected[key] = strategy[key]
    if selected.get("candidate_mode") == "free_outline":
        selected.setdefault("center_method", "centroid")
    selected["area_boundary"] = strategy.get("area_boundary", "follow")
    return dict(audit, selected=selected, manual_overrides=strategy)
