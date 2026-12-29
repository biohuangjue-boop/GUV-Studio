"""Reproducible fixed-ID ranking. Keep user weights independent of identity evidence."""

from statistics import median

RANKING_VERSION = 4

DEFAULT = dict(tracking=60, edge=32, measurement=8, minimumCoverage=0, minimumMeasured=0)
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


def from_config(config):
    """Preview old presets without their bundled gates. Keep user-defined limits and original files."""
    profile = normalize(config.get("quality"))
    version = config.get("qualityVersion") or config.get("rankingVersion") or 0
    if version < RANKING_VERSION and tuple(profile.values()) in (
        (60, 32, 8, 50, 0), (85, 12, 3, 80, 0), (25, 65, 10, 50, 0), (25, 25, 50, 50, 90)
    ):
        profile.update(minimumCoverage=0, minimumMeasured=0)
    return profile


def minimum_frames(profile, count):
    # One actual observation defines a rankable ID. No default continuity gate.
    return max(1, (count * profile["minimumCoverage"] + 99) // 100)


def rounded(num, den):
    return (2 * num + den) // (2 * den) if den else 0


def tracking_score(good, pairs, run, total):
    return rounded(
        50 * rounded(1000 * good, total)
        + 30 * rounded(1000 * pairs, max(total - 1, 0))
        + 20 * rounded(1000 * run, total),
        100,
    )


def identity_risk(rates, reversals):
    """Use only direct transitions. A sustained regular speed is not a jump."""
    jumps = 0
    if len(rates) >= 3 and max(rates) > 550:
        cutoff = max(550, 3 * median(rates))
        jumps = sum(rate > cutoff for rate in rates)
    return jumps, min(500, 160 * jumps + 80 * reversals)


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
        version=RANKING_VERSION,
        quality=p,
        compositeWeights={"identity": t, "boundary": e + m},
        boundaryWeights={
            "meanEdgeCoverage": 3 * ew,
            "oneMinusMeanLargestEdgeGap": ew,
            "measuredSizeFraction": 4 * mw,
        },
        normalization="每组权重除以本组权重之和。边界总权重为零时，仍按默认比例显示边界分以处理同分。",
        minimumFrames=(
            f"至少有一帧通过当前筛选。用户指定的最低可用帧比例为 {p['minimumCoverage']}%，"
            f"最低尺寸实测比例为 {p['minimumMeasured']}%。0 表示不限。"
        ),
    )


def describe(raw=None):
    p = normalize(raw)
    limits = []
    if p["minimumCoverage"]:
        limits.append(f"可用帧数占统计时段至少 {p['minimumCoverage']}%")
    if p["minimumMeasured"]:
        limits.append(f"其中有尺寸实测的帧至少占 {p['minimumMeasured']}%")
    screening = "，".join(limits) if limits else "无最低分、帧数比例或连续帧要求"
    return (
        f"追踪、边缘和尺寸实测的权重为 {p['tracking']} ∶ {p['edge']} ∶ {p['measurement']}。"
        f"优选 v4 在当前筛选后按分数从高到低取前 N 个明确编号。{screening}。"
        "位置跳变与折返只扣分。仅一帧时按边界分排名，无法评价追踪。"
    )
