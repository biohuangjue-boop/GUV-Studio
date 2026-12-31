"""Conservative evidence check for links outside the balanced envelope.

A small bright spot can match another very well even when neither image
resolves a membrane. Only inspect proposals that would otherwise remain
selectable, so review of a cached project can vary the level consistently.
"""
from collections import defaultdict

from guvstudio.core.geometry import SIDE
from guvstudio.core.runtime import tracking_plane
from guvstudio.segmentation.rim_signature import sample
from guvstudio.selection.relink_settings import DEFAULTS
from guvstudio.tracking import track_relink as prev


def unresolved(radius, support, drop, membrane):
    """Native-pixel sampling limits. A single unambiguous end is sufficient."""
    if membrane:
        return (radius < 12 and support < 0.35) or (radius < 18 and drop < 0.35 and support < 0.60)
    # Cytosolic signal may legitimately be a solid disk at larger sizes.
    return radius < 6 and support < 0.15


def screen(proposals, by_number, plan, check):
    source, channel = plan.get("source"), plan.get("locator")
    if (
        source is None or channel is None or getattr(source, "brightfield", None) == channel
        or plan.get("candidateMode") == "free_outline"
    ):
        return
    membrane = getattr(source, "membrane", None) == channel
    scale = plan["size"] / SIDE
    planes, requests = defaultdict(dict), []
    for p in proposals:
        if p["blocked"] is not None or prev.passes(p, DEFAULTS):
            continue
        owner, frag = by_number[p["old"]], by_number[p["fragment"]]
        for a, b in prev._anchors(owner, frag, plan["times"])[0]:
            left, right = owner.hits[a], frag.hits[b]
            r = min(left["r"], right["r"]) * scale
            if r >= (18 if membrane else 6) or left.get("freeOutline") or right.get("freeOutline"):
                continue
            planes[a][id(left)], planes[b][id(right)] = left, right
            requests.append((p, a, b, id(left), id(right), r))

    signatures = {}
    for t in sorted(planes):
        check()
        if plan["availability"][t].get(channel):
            continue
        try:
            image = tracking_plane(plan, t, channel)
        except (OSError, ValueError, KeyError, IndexError):
            continue
        for key, o in planes[t].items():
            center = (prev._xy(o) + 0.5) * scale - 0.5
            signatures[t, key] = sample(image, center, o["r"] * scale)

    for p, a, b, u, v, r in requests:
        if p["blocked"] is not None:
            continue
        ends = signatures.get((a, u)), signatures.get((b, v))
        if not all(ends):
            p["blocked"] = "missing_image"
            continue
        support = max(max(e["band"], e["ridge"]) for e in ends)
        drop = max(e["drop"] for e in ends)
        if unresolved(r, support, drop, membrane):
            p["blocked"] = "unresolved_feature"
            p["rimCheck"] = dict(
                frames=[plan["times"][a] + 1, plan["times"][b] + 1],
                minimumRadiusPx=round(float(r), 3), peakSupport=round(support, 3),
                dropSupport=round(drop, 3), membrane=bool(membrane),
            )
