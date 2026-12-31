"""Identity bookkeeping for a hand-drawn track in an open-cohort review."""

from guvstudio.core.geometry import fixed_guv_id
from guvstudio.selection.cohort import eligible_manual_ids


def next_id(field):
    """Allocate in the same field namespace without recycling an undone ID."""
    last = field.get("manualIdLast", 0)
    for track in field.get("cohort", ()):
        last = max(last, int(track.rsplit("_G", 1)[1]))
    for entry in field.get("openIdentity", ()):
        last = max(last, entry["number"])
    for event in field.get("openEvents", ()):
        last = max(last, event.get("number") or 0)
    if not field.get("cohort"):
        # Older projects can have incomplete identity tables.
        for frame in field["frames"]:
            for row in frame["objects"]:
                last = max(last, int(row[0].rsplit("_G", 1)[1]))
    return fixed_guv_id(field["key"], last + 1)


def register(field, track, cohort, edits):
    """A new explicit inclusion must be measurable in the active cohort."""
    start = cohort["frames"].get(field["key"])
    if start is not None:
        observed = {edit["frame"] for edit in edits}
        if cohort["mode"] == "since":
            if max(observed) < start:
                raise ValueError(f"统计从第 {start} 帧开始。请在统计范围内补画，或恢复逐帧选球。")
        elif start not in observed:
            raise ValueError(f"新编号需要在入组帧（第 {start} 帧）有轮廓。请补画该帧或恢复逐帧选球。")
    field["manualIdLast"] = int(track.rsplit("_G", 1)[1])
    field.setdefault("manualTrackIds", []).append(track)
    field.setdefault("cohort", []).append(track)


def _births_and_returns(hits):
    previous = None
    for i in hits:
        if previous is None:
            yield i, "new"
        elif i > previous + 1:
            yield i, "reappeared"
        previous = i


def sync(field, track, before, after, cohort, added, removed, *, create):
    """Adjust only this track's contribution, leaving the automatic catalog intact."""
    key = field["key"]
    if track in field.get("manualTrackIds", ()):
        counts = field.get("openFrameCounts")
        if counts:
            for hits, delta in ((before, -1), (after, 1)):
                for index, metric in _births_and_returns(hits):
                    counts[index][metric] += delta
        if create:
            added[key] = sorted([*added.get(key, ()), track])
        if not after:
            for name in ("manualTrackIds", "cohort"):
                if track in field.get(name, ()):
                    field[name].remove(track)
    # Undoing the only observation inside a cohort invalidates an explicit
    # inclusion even when the same ID still exists outside the time window.
    eligible = eligible_manual_ids(field, cohort)
    if not after or (eligible is not None and track not in eligible):
        for mapping in (added,) if after else (added, removed):
            if track in mapping.get(key, ()):
                mapping[key].remove(track)
                if not mapping[key]:
                    del mapping[key]
