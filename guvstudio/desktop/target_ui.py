"""Short target-oriented names for the existing detection configuration."""

from guvstudio.pipeline.smart_overrides import CHOICES

TARGETS = ("圆球为主（自动）", "含杆状或异形")


def target_choices(mode):
    if mode and mode != "free_outline":
        return (*TARGETS, CHOICES["candidate_mode"][mode])
    return TARGETS


def target_note(strategy, clear):
    mode = strategy.get("candidate_mode")
    edge = strategy.get("segmentation_strategy")
    if mode == "free_outline":
        if clear:
            return "「只选清晰单球」可能排除杆状和异形。"
        if edge and edge not in ("auto", "free_outline"):
            return f"含异形，仍按「{CHOICES['segmentation_strategy'][edge]}」描边。"
        if (strategy.get("area_boundary") or "follow") != "follow":
            return "按闭合轮廓找异形，面积按另选边界测量。"
        return "按闭合轮廓找目标。复核时可导出长度、长宽比和分类。"
    if edge == "free_outline":
        return "要补找杆状目标，请把分析对象改为「含杆状或异形」。"
    if edge == "best_circle":
        return "按拟合圆测量尺寸，适合接近圆形的目标。"
    if mode or edge:
        return "使用指定的方法。可在「更多设置」调整边界。"
    return "每个视野自动选方法。复核时再筛大小和清晰度。"
