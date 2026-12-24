"""Named choices for independent gap closing and observation stability controls."""

from guvstudio.selection.relink_settings import DEFAULTS, normalize

PRESETS = {
    "cautious": dict(enabled=True, max_gap=1, max_shift=0.40, max_size_change=0.15, min_similarity=0.85),
    "balanced": dict(DEFAULTS),
    "flexible": dict(enabled=True, max_gap=3, max_shift=0.80, max_size_change=0.35, min_similarity=0.68),
    "extended": dict(enabled=True, max_gap=6, max_shift=1.00, max_size_change=0.40, min_similarity=0.63),
    "long_gap": dict(enabled=True, max_gap=12, max_shift=1.20, max_size_change=0.45, min_similarity=0.60),
    "off": dict(DEFAULTS, enabled=False),
}
STABILITY_LABELS = {"cautious": "谨慎", "balanced": "均衡", "flexible": "积极", "off": "关闭", "trajectory": "按轨迹保留"}


def preset(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise ValueError("请选择有效的断轨接回档位")
    return dict(PRESETS[name])


def name_for(relink):
    value = normalize(relink)
    if not value["enabled"]:
        return "off"
    return next((name for name, config in PRESETS.items() if config == value), "custom")


def relink_settings(level):
    """Map the numeric recovery control to gap, distance, size and similarity gates."""
    if type(level) is not int or not 0 <= level <= 12:
        raise ValueError("追踪力度须为 0 至 12 的整数")
    if level == 0:
        return preset("off")
    if level > 10:
        return preset("extended" if level == 11 else "long_gap")
    stability = "cautious" if level <= 2 else "balanced" if level <= 7 else "flexible"
    if level <= 5:
        start, end, steps, offset = PRESETS["cautious"], PRESETS["balanced"], 4, level - 1
    else:
        start, end, steps, offset = PRESETS["balanced"], PRESETS["flexible"], 5, level - 5
    relink = dict(enabled=True, max_gap=PRESETS[stability]["max_gap"])
    for key in ("max_shift", "max_size_change", "min_similarity"):
        relink[key] = round(start[key] + (end[key] - start[key]) * offset / steps, 3)
    return relink


def strength_settings(level):
    """Historical paired preset retained for callers importing older settings."""
    settings = relink_settings(level)
    mode = "off" if level == 0 else "cautious" if level <= 2 else "balanced" if level <= 7 else "flexible"
    return mode, settings


def strength_for(stability, relink):
    """Recognize an original paired preset without altering custom settings."""
    level = relink_level(relink)
    return level if level is not None and strength_settings(level)[0] == stability else None


def relink_level(relink):
    """Identify a saved setting without snapping a user's custom thresholds."""
    settings = normalize(relink)
    if not settings["enabled"]:
        return 0
    for level in range(1, 13):
        candidate = relink_settings(level)
        if all(abs(settings[k] - candidate[k]) <= 1e-10 for k in candidate):
            return level
    return None


def bracket_enabled(relink):
    """Retain two-sided single-frame recovery at both extended levels."""
    return relink_level(relink) in (10, 11, 12)


def validate_stability(value):
    if not isinstance(value, str) or value not in STABILITY_LABELS:
        raise ValueError("轨迹稳定性请选择谨慎、均衡、积极、按轨迹保留或关闭")
    return value


def saved_stability(study):
    return validate_stability((study.get("simpleAnalysis") or {}).get("stability", "off"))
