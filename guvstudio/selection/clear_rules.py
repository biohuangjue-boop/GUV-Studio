"""Screen saved per-observation shape evidence, preserving the original standard decision."""

import math

LABELS = {"relaxed": "宽松", "standard": "标准", "strict": "严格"}
LIMITS = {"relaxed": (0.667, 0.25, 0.24), "strict": (0.875, 0.105, 0.18)}
CONTACT = {
    "relaxed": (0.75, 0.167, 0.22, 0.5),
    "standard": (0.833, 0.125, 0.20, 0.625),
    "strict": (0.917, 0.083, 0.15, 0.75),
}


def contact_failed(evidence, level):
    if evidence.get("contactVersion") != 2:
        return False
    low, gap, spread, side = CONTACT[level]
    facing = evidence.get("contactSupport", 1)
    return (
        evidence["edgeCoverage"] < low
        or evidence["gapFraction"] > gap
        or evidence["radialSpread"] > spread
        or type(facing) not in (int, float)
        or not side <= facing <= 1
    )


def validate(level):
    if not isinstance(level, str) or level not in LABELS:
        raise ValueError("清晰度请选择宽松、标准或严格")
    return level


def saved(study):
    simple = study.get("simpleAnalysis") or {}
    return validate(
        (study.get("smartAnalysis") or {}).get("clearStrictness", simple.get("clearStrictness", "standard"))
    )


def evaluate(evidence, level="standard"):
    """Return the screen decision; do not replace any stored native evidence."""
    validate(level)
    if not isinstance(evidence, dict) or type(evidence.get("keep")) is not bool:
        return {"keep": False, "reasons": ["missing_evidence"]}
    keep = evidence["keep"]
    reasons = evidence.get("reasons")
    if not isinstance(reasons, list):
        return {"keep": keep, "reasons": [] if keep else ["shape_rejected"]}
    original = {"keep": keep, "reasons": reasons}
    if level == "standard" or (not keep and not reasons):
        return original
    values = [evidence.get(k) for k in ("edgeCoverage", "gapFraction", "radialSpread")]
    if (
        any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values)
        or values[0] > 1
        or values[1] > 1
    ):
        return original
    rejected = [code for code in reasons if level == "strict" or code not in ("weak_edge", "open_arc", "crossing_edge", "unresolved_spot")]
    if level == "strict" and evidence.get("crossingEdge") and "crossing_edge" not in rejected:
        rejected.append("crossing_edge")
    if level == "relaxed" and evidence.get("contactVersion") == 2:
        rejected = [code for code in rejected if code != "contact_boundary"]
    coverage, gap, spread = values
    low, largest, widest = LIMITS[level]
    for failed, code in (
        (coverage < low, "weak_edge"),
        (gap > largest, "open_arc"),
        (spread > widest, "nonround"),
        (contact_failed(evidence, level), "contact_boundary"),
    ):
        if failed and code not in rejected:
            rejected.append(code)
    return {"keep": not rejected, "reasons": rejected}
