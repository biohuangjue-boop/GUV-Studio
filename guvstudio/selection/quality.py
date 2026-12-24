"""Reproducible fixed-ID ranking. The default is the original 60:40 calculation, bit for bit."""

DEFAULT = dict(tracking=60, edge=32, measurement=8, minimumCoverage=50, minimumMeasured=0)
WEIGHTS = ("tracking", "edge", "measurement")


def normalize(raw=None):
    """Weights are points, not percentages. Reject incomplete/new profiles, never silently rescale a limit."""
    if raw is None:
        return dict(DEFAULT)
    if not isinstance(raw, dict) or raw.keys() != DEFAULT.keys():
        raise ValueError("请提供追踪、边缘、尺寸实测三项权重和两项最低帧比例")
    if any(type(v) is not int or not 0 <= v <= 100 for v in raw.values()):
        raise ValueError("质量权重和最低帧比例须为 0 到 100 的整数")
    if not any(raw[k] for k in WEIGHTS):
        raise ValueError("请给至少一项质量指标分配权重")
    return {k: raw[k] for k in DEFAULT}


def minimum_frames(profile, count):
    return max(2, (count * profile["minimumCoverage"] + 99) // 100)


def rounded(num, den):
    return (2 * num + den) // (2 * den) if den else 0


def scores(profile, tracking, edge, gap, measured, good):
    """Keep the two rounded stages. A zero-weight component is still reported for tie breaks."""
    t, e, m = (profile[key] for key in WEIGHTS)
    ew, mw = (e, m) if e + m else (DEFAULT["edge"], DEFAULT["measurement"])
    boundary = (
        rounded(ew * (3 * edge + 1000 - gap) + 4 * mw * rounded(1000 * measured, good), 4 * (ew + mw))
        if good
        else 0
    )
    return boundary, rounded(t * tracking + (e + m) * boundary, t + e + m)


def method(base, raw=None):
    p = normalize(raw)
    if p == DEFAULT:
        return dict(base)
    t, e, m = (p[key] for key in WEIGHTS)
    ew, mw = (e, m) if e + m else (DEFAULT["edge"], DEFAULT["measurement"])
    return dict(
        base,
        version=2,
        quality=p,
        compositeWeights={"identity": t, "boundary": e + m},
        boundaryWeights={"meanEdgeCoverage": 3 * ew, "oneMinusMeanLargestEdgeGap": ew, "measuredSizeFraction": 4 * mw},
        normalization="每组权重除以本组权重之和。边界总权重为零时，仍按默认比例显示边界分以处理同分。",
        minimumFrames=(
            f"窗口内至少 max(2, ceil(采集帧数 × {p['minimumCoverage']}%)) 个合格观测，"
            f"且至少一对原始帧号相邻。尺寸实测帧占合格帧至少 {p['minimumMeasured']}%。"
        ),
    )


def describe(raw=None):
    p = normalize(raw)
    return (
        f"追踪、边缘和尺寸实测的权重为 {p['tracking']} ∶ {p['edge']} ∶ {p['measurement']}。"
        f"合格帧至少占窗口的 {p['minimumCoverage']}%，且至少有一对相邻原始帧。"
        f"尺寸实测帧至少占合格帧的 {p['minimumMeasured']}%。"
    )
