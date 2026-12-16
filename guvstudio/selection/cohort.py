"""Resolve per-field reference frames for post-tracking cohort selection."""


def normalize(cohort, fields=None, *, allow_extra=False):
    if cohort is None or cohort == {}:
        return {"mode": "all", "frames": {}}
    if (
        not isinstance(cohort, dict)
        or set(cohort) - {"mode", "frames"}
        or cohort.get("mode") not in ("all", "reference", "forward", "anchor", "since")
    ):
        raise ValueError("请选择逐帧全场或按对照帧固定编号")
    requested = cohort.get("frames", {})
    if not isinstance(requested, dict) or any(
        not isinstance(k, str) or not k or type(t) is not int or t < 1 for k, t in requested.items()
    ):
        raise ValueError("请为各视野选择从 1 开始的原始对照帧")
    if cohort["mode"] == "all":
        return {"mode": "all", "frames": {}}
    resolved = requested.copy()
    if fields is not None:
        if not allow_extra and requested.keys() - {f["key"] for f in fields}:
            raise ValueError("对照帧设置包含本次项目以外的视野")
        for f in fields:
            frames = [row["sourceFrame"] for row in f["frames"]]
            if not frames:
                raise ValueError(f"视野 {f['key']} 缺少可用的对照帧")
            t = resolved.setdefault(f["key"], frames[0])
            if t not in frames:
                raise ValueError(
                    f"视野 {f['key']} 的原始对照帧 {t} 未包含在本次范围，请选择已有帧、扩大试跑范围或运行全段。"
                )
    return {"mode": cohort["mode"], "frames": resolved}


def membership_frame(cohort, key):
    return None if cohort.get("mode") == "since" else cohort["frames"].get(key)


def eligible_manual_ids(field, cohort):
    """None means unrestricted. A time window admits IDs measured anywhere inside it."""
    start = cohort["frames"].get(field["key"])
    if start is None:
        return None
    frames = field["frames"]
    if cohort.get("mode") == "since":
        frames = (fr for fr in frames if fr["sourceFrame"] >= start)
    else:
        frames = (fr for fr in frames if fr["sourceFrame"] == start)
    return {o[0] for fr in frames for o in fr["objects"] if o[8] != "身份待定"}


def analysis_window(field, cohort):
    """A read-only cohort view. Acquisition frames and identities stay available for later review."""
    if cohort["mode"] not in ("anchor", "since"):
        return field
    start = cohort["frames"][field["key"]]
    frames = [fr for fr in field["frames"] if fr["sourceFrame"] >= start]
    if cohort["mode"] == "since":
        return dict(field, frames=frames, statisticsStartFrame=start)
    return dict(field, frames=frames, anchorFrame=start)
