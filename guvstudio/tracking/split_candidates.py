"""Non-destructive split review over all observations, before any selection."""

from functools import lru_cache

from guvstudio.tracking.motion_review import Parameters, associate, find_splits, observations

NO_CHANNEL = "未指定膜通道，仅检查轮廓变化。"
NO_IMAGE = "膜通道原图不可用，仅检查轮廓变化。"
TOO_SHORT = "时序过短，无法检查分裂。"


def analyze(field, check, read=None):
    """Report hypotheses in *stored* IDs, never relabel observations or infer lineage."""
    membrane = bool(field.get("hasMembrane") and field.get("membraneChannel") is not None)
    report = dict(version=1, membrane=membrane, note="" if membrane else NO_CHANNEL, candidates=[])
    if len(field["frames"]) < 6:
        report["note"] = TOO_SHORT
        return report
    check()
    rows = observations(field)
    limits = Parameters()
    path = associate(rows, limits, check=check)
    check()

    loaded = missing = False

    @lru_cache(maxsize=2)
    def plane(frame):
        nonlocal loaded, missing
        check()
        image = read(frame) if read else None
        if image is None or getattr(image, "ndim", 0) != 2:
            missing = True
            return None
        loaded = True
        return image

    if membrane and read is None:
        report.update(membrane=False, note=NO_IMAGE)
    found = find_splits(path, limits, read_membrane=plane if membrane and read else None, check=check)
    if missing:
        report.update(membrane=loaded, note="部分膜图像缺失，仅核对可用帧。" if loaded else NO_IMAGE)
    check()
    for c in found:
        parents = path.tracks[c.parent]
        a = path.tracks[c.first]
        b = path.tracks[c.second]
        pair = c.first_pair
        labels = [(a[n].label, b[n].label) for n in range(pair, pair + limits.after)]
        changed = len(set(labels)) > 1 or parents[c.reference].label != parents[c.last_single].label
        report["candidates"].append(
            dict(
                labelsByFrame={
                    **{str(n): [o.label] for n, o in parents.items() if c.reference <= n <= c.last_single},
                    **{str(n): [a[n].label, b[n].label] for n in range(pair, c.last_pair + 1)},
                },
                parent=parents[c.reference].label,
                first=a[pair].label,
                second=b[pair].label,
                reference=c.reference,
                lastSingle=c.last_single,
                firstPair=pair,
                lastPair=c.last_pair,
                gapFrame=c.gap_frame,
                areaRatio=round(c.area_ratio, 5),
                centroidError=round(c.centroid_error, 5),
                ambiguous=bool(c.ambiguous_link or c.provisional or changed),
                provisional=bool(c.provisional),
                profiles=[list(row) for row in c.profiles],
            )
        )
    return report


def with_plan(field, plan, check):
    from guvstudio.core.runtime import tracking_plane

    indices = {t + 1: i for i, t in enumerate(plan["times"])}
    channel = field.get("membraneChannel")

    def read(frame):
        index = indices[frame]
        if plan["availability"][index].get(channel):
            return None
        try:
            return tracking_plane(plan, index, channel)
        except (OSError, ValueError, KeyError, IndexError):
            return None

    field["splitReview"] = analyze(field, check, read)


def refresh(project, enabled, progress, check, sources=None):
    """A split-only change never resegments. Read raw pixels only at candidate times."""
    from guvstudio.core.runtime import tracking_plane
    from guvstudio.project.originals import _attach, _restore_plan

    registered = {}
    if enabled and any(f.get("hasMembrane") for f in project.fields):
        try:
            restored = _attach(project, sources)
            registered = dict(zip(dict.fromkeys(f["file"] for f in project.fields), restored, strict=True))
        except (ValueError, OSError, KeyError, IndexError):
            pass

    def review(field):
        indices = {fr["sourceFrame"]: i for i, fr in enumerate(field["frames"])}
        channel = field.get("membraneChannel")
        src = registered.get(field["file"])

        def read(frame):
            t = indices[frame]
            try:
                plan = _restore_plan(project, field, src, check, verify_index=t)
                if not plan["availability"][t].get(channel):
                    return tracking_plane(plan, t, channel)
            except (ValueError, OSError, KeyError, IndexError):
                pass
            return None

        return analyze(field, check, read if src else None)

    for i, field in enumerate(project.fields, 1):
        check()
        if enabled:
            progress(i, len(project.fields), f"核对分裂候选 · 视野 {i}/{len(project.fields)}")
            field["splitReview"] = review(field)
        else:
            field.pop("splitReview", None)


def from_run(fields, sources, progress, check):
    """Use the current analysis's registered source, never the displayed web preview."""
    from guvstudio.imaging.sources import source_data

    def review(field):
        src = sources[int(field["file"]) - 1]
        ordinal = int(field["key"].split("_")[-1])
        channel = field.get("membraneChannel")

        def read(frame):
            try:
                data = source_data(src)
                return data.plane(data.scenes[ordinal], src.z, frame - 1, channel)
            except (OSError, ValueError, KeyError, IndexError):
                return None

        return analyze(field, check, read)

    for i, field in enumerate(fields, 1):
        check()
        progress(i, len(fields), f"核对分裂候选 · 视野 {i}/{len(fields)}")
        field["splitReview"] = review(field)
