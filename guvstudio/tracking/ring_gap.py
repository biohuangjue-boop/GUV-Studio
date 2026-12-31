"""Recover bracketed gaps from independently visible native rims.

This pass runs after association. It cannot assign an existing detection to
another identity or use a recovered frame as the endpoint of another gap.
"""

from collections import defaultdict
from functools import lru_cache

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.segmentation.edge_circle import DIRECTIONS
from guvstudio.tracking.bracket_recovery import (
    _anchor,
    _attach,
    _continuity,
    _global_times,
    _validated_relinks,
)
from guvstudio.tracking.open_recovery import _exclude_background, _Index
from guvstudio.tracking.scale_tracking import _observed_edge, _xy

VERSION = 4
# Gap length, maximum endpoint shift (radii), maximum fractional endpoint
# size change, and maximum residual local displacement (radii).
_SEARCH_BOUNDS = (
    (1, 0.40, 0.15, 0.22),
    (2, 0.60, 0.25, 0.32),
    (3, 0.80, 0.35, 0.36),
    (6, 1.00, 0.40, 0.40),
    (12, 1.20, 0.45, 0.45),
)
MAX_GAP = _SEARCH_BOUNDS[-1][0]


def gap_limit(settings):
    return max(0, min(MAX_GAP, settings.get("max_gap", 0))) if settings.get("enabled") else 0


def search_limit(settings):
    """An explicit extension affects local evidence only, never ID matching."""
    return max(gap_limit(settings), settings.get("same_id_gap", 0)) if settings.get("enabled") else 0


def enabled(plan, options):
    return (
        "localRecovery" in plan
        and "relinkSettings" in plan
        and getattr(options, "local_tracking", False)
        and getattr(options, "candidate_mode", None) != "free_outline"
        and search_limit(plan["relinkSettings"]) > 0
    )


def _blocked(index, point, r, skip=None, *, peripheral=False):
    # Do not mistake a small, fully enclosed bright punctum for the outer rim.
    # A large inner ring, any comparable neighbor or a crossing core still vetoes.
    for i in index.tree.query_ball_point(point, 0.85 * (r + index.maximum) + 1):
        if i == skip:
            continue
        d = np.linalg.norm(point - index.xy[i])
        other = index.r[i]
        if other < 0.30 * r and d + other < 0.90 * r:
            continue
        # An external small contact can clip a small arc of a real rim.
        # This exception is used only for an independently confirmed single gap.
        if peripheral and other < 0.65 * r and d >= max(1.07 * r, 0.78 * (r + other)):
            continue
        if d < 0.85 * (r + other) + 1:
            return True
    return False


def _rim(raw, seed, radius, membrane, sign=None):
    if raw is None:
        return None
    # Suppress independent photon noise on sparse fluorescence rings.
    sigma = max(0.85, min(2.75, 0.07 * radius)) if membrane else 0
    edge = _observed_edge(raw, seed, radius, sign, blur_sigma=sigma)
    if edge is None:
        return None
    center, r, poly, polarity, support = edge
    if (
        support < 0.84
        or np.linalg.norm(center - seed) > max(1.5, 0.16 * radius)
        or abs(r / radius - 1) > 0.15
    ):
        return None
    # Compare the membrane neighborhood, not a whole disk dominated by
    # changing lumen brightness. Each signature uses its own measured rim.
    grid = center + (r * np.linspace(0.78, 1.22, 17)[:, None, None]) * DIRECTIONS
    samples = cv2.remap(raw, grid.astype("float32"), None, cv2.INTER_LINEAR).astype("float32")
    patch = cv2.GaussianBlur(samples, (3, 3), 0.8)
    if membrane:
        patch = cv2.GaussianBlur(patch, (13, 3), 3.0)
    patch -= patch.mean()
    length = np.linalg.norm(patch)
    if length <= 0:
        return None
    return center, r, poly, polarity, support, patch / length


def _panel(image, xy, radius, pad=0):
    # Bounded, scale-normalized search window. Its pixels only locate the
    # second search seed; all measurements come from native edges in _rim.
    half = 25 + pad
    axis = np.arange(-half, half + 1, dtype=np.float32) * (radius / 20)
    # A NumPy float64 radius promotes the coordinates even with float32 axes.
    grid = (np.stack(np.meshgrid(axis, axis), axis=-1) + xy).astype(np.float32, copy=False)
    patch = cv2.remap(image, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    patch = patch.astype("float32")
    return patch - cv2.GaussianBlur(patch, (0, 0), 2.5)


def _refind(image, seed, radius, panels, allowance):
    """Require the earlier and later image templates to point to the same local shift."""
    pad = int(np.ceil(20 * allowance))
    window = _panel(image, seed, radius, pad)
    if not np.any(window):
        return None
    shifts = []
    for template in panels:
        if template is None or not np.any(template):
            return None
        score = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
        _, peak, _, xy = cv2.minMaxLoc(score)
        if peak < 0.55:
            return None
        shifts.append(np.array(xy) - pad)
    if np.linalg.norm(shifts[0] - shifts[1]) > 2.5:
        return None
    shift = np.mean(shifts, axis=0) / 20
    if np.linalg.norm(shift) > allowance + 0.03:
        return None
    return seed + radius * shift


class _Search:
    """Field-local, memory-bounded caches; no images survive the recovery pass."""

    def __init__(self, frames, plan, allowance):
        from guvstudio.core.runtime import tracking_plane
        from guvstudio.imaging.sources import spatial_scale

        self.scale = plan["size"] / SIDE
        self.unit = spatial_scale(plan["source"])
        self.membrane = membrane = plan["source"].membrane == plan["locator"]
        self.times = plan["times"]
        self.allowance = allowance

        @lru_cache(maxsize=4)
        def raw(t):
            return tracking_plane(plan, t, plan["locator"])

        @lru_cache(maxsize=4)
        def index(t):
            return _Index(frames[t]["objects"])

        @lru_cache(maxsize=512)
        def reference(t, x, y, radius, sign):
            return _rim(raw(t), np.array([x, y]), radius, membrane, sign)

        @lru_cache(maxsize=128)
        def panel(t, x, y, radius):
            image = raw(t)
            return _panel(image, np.array([x, y]), radius) if image is not None else None

        self.raw, self.index = raw, index
        self.reference, self.panel = reference, panel

    def measure(self, t, a, b, left, right, polarity, *, peripheral=False):
        scale, unit = self.scale, self.unit
        # A predicted center and size are search hints only, never measurements.
        fraction = (t - a) / (b - a)
        p = (_xy(left) + 0.5) * scale - 0.5
        q = (_xy(right) + 0.5) * scale - 0.5
        seed = p + (q - p) * fraction
        radius = (left["r"] * (1 - fraction) + right["r"] * fraction) * scale
        point = (seed + 0.5) / scale - 0.5
        if _blocked(self.index(t), point, radius / scale):
            peripheral = True
        if peripheral and (
            b - a != 2 or np.linalg.norm(p - q) > 0.26 * radius
            or abs(left["r"] - right["r"]) > 0.12 * radius / scale
            or _blocked(self.index(t), point, radius / scale, peripheral=True)
        ):
            return None
        image = self.raw(t)
        if image is None:
            return None
        refs = ((a, *p, left["r"] * scale), (b, *q, right["r"] * scale))
        target = _rim(image, seed, radius, self.membrane, polarity)
        shifted = target is None
        if shifted:
            # One cheap second look for lateral jitter. No radius/position grid
            # or recursive use of recovered frames, even for long gaps.
            retry = _refind(image, seed, radius, (self.panel(*ref) for ref in refs), self.allowance)
            if retry is None:
                return None
            target = _rim(image, retry, radius, self.membrane, polarity)
            if target is None:
                return None
        center, r, poly, sign, support, signature = target
        pos = (center + 0.5) / scale - 0.5
        if _blocked(self.index(t), pos, r / scale):
            if b - a != 2 or _blocked(self.index(t), pos, r / scale, peripheral=True):
                return None
            peripheral = True
        similarities, supports = [], []
        expected = np.zeros(2)
        expected_size = 0
        for args, weight in zip(refs, (1 - fraction, fraction), strict=True):
            endpoint = self.reference(*args, sign)
            if endpoint is None:
                return None
            origin, size, _, _, coverage, pattern = endpoint
            similarity = float(np.clip(np.sum(pattern * signature), 0, 1))
            if not np.isfinite(similarity) or similarity < 0.75:
                return None
            similarities.append(similarity)
            supports.append(coverage)
            expected += weight * origin
            expected_size += weight * size
        residual = np.linalg.norm(center - expected)
        if abs(r / expected_size - 1) > 0.11 or residual > max(2.0, self.allowance * expected_size):
            return None
        if peripheral and (
            shifted or min(similarities) < 0.89 or min(support, *supports) < 0.86
            or abs(r / expected_size - 1) > 0.07 or residual > max(1.5, 0.10 * expected_size)
            or np.linalg.norm(p - q) > 0.26 * radius
            or abs(left["r"] - right["r"]) > 0.12 * radius / scale
        ):
            return None
        return dict(
            x=float(pos[0]),
            y=float(pos[1]),
            r=float(r / scale),
            d=float(2 * r * unit),
            area=float(cv2.contourArea(poly) * unit**2),
            poly=((poly + 0.5) / scale - 0.5).astype("float32"),
            quality=100 * min(similarities),
            source="原图局部补找",
            recovery_evidence=dict(
                method="bracketed_native_edges",
                ringGapVersion=VERSION,
                peripheralContact=peripheral,
                templateRefined=shifted,
                centerResidualPx=float(residual),
                radiusResidual=float(abs(r / expected_size - 1)),
                gradientPolarity=int(sign),
                edgeSupport=support,
                leftRimSimilarity=similarities[0],
                rightRimSimilarity=similarities[1],
                leftEdgeSupport=supports[0],
                rightEdgeSupport=supports[1],
                anchorFrame=self.times[a] + 1,
                anchorCandidate=left["_review_index"] + 1,
                anchorX=float(p[0]),
                anchorY=float(p[1]),
                rightAnchorFrame=self.times[b] + 1,
                rightAnchorCandidate=right["_review_index"] + 1,
                rightAnchorX=float(q[0]),
                rightAnchorY=float(q[1]),
            ),
        )


class _Sites:
    """Proposals in one exposure. Coexistence requires two independent rims."""

    def __init__(self, claims, frame, search):
        self.frame, self.search = frame, search
        self.objects = [row[3] for row in claims]
        self.index = _Index(self.objects)
        self.pairs = {}

    def conflict(self, obj, skip=None):
        from guvstudio.tracking.adjacent_rims import distinct

        point, r = _xy(obj), obj["r"]
        index = self.index
        for j in index.tree.query_ball_point(point, 0.85 * (r + index.maximum) + 1):
            if j == skip:
                continue
            distance = np.linalg.norm(point - index.xy[j])
            if distance >= 0.85 * (r + index.r[j]) + 1:
                continue
            if self.search is None:
                return True
            other = self.objects[j]
            key = tuple(sorted((id(obj), id(other))))
            if key not in self.pairs:
                self.pairs[key] = distinct(obj, other, distance, self.frame, self.search)
            if not self.pairs[key]:
                return True
        return False


def _prioritize(claims, limit, audit, *, frame=None, search=None):
    """Protect the normal search from competing *optional* longer claims.

    A tie in a tier is still resolved by the symmetric veto below. An earlier
    tier reserves a site even if that tier itself could not disambiguate it.
    Never choose a winner by ID, insertion order or current brightness.
    """
    tiers = tuple([] for _ in range(8))
    for claim in claims:
        _, a, b, _ = claim
        length = b - a - 1
        level = 0 if length <= limit else 1 if length <= 6 else 2 if length <= MAX_GAP else 3
        proof = claim[3].get("recovery_evidence", {})
        extra = bool(proof.get("rimPunctum") or proof.get("arcRidge"))
        tiers[2 * level + int(extra)].append(claim)
    kept = tiers[0]
    reserved = list(kept)
    for tier in tiers[1:]:
        if not tier:
            continue
        sites = _Sites(reserved, frame, search) if reserved else None
        for claim in tier:
            obj = claim[3]
            if sites is None or not sites.conflict(obj):
                kept.append(claim)
            else:
                audit["competing"] += 1
                audit["arcs"]["shorterReserved"] += 1
        reserved.extend(tier)
    return kept


def _continuous_sites(a, b, tested):
    """Only accept a long gap supported along its length, after resolving conflicts.

    Previously recovered locations, guessed positions and disputed claims
    cannot provide the temporal support. Never fill an unmeasured exposure.
    """
    kept = {t for t in tested if t - 1 in tested or t + 1 in tested}
    if 3 * len(kept) < 2 * (b - a - 1):
        return set()
    points = [a, *sorted(kept), b]
    if any(v - u > 5 for u, v in zip(points, points[1:])):
        return set()
    return kept


def _verified_claims(competing, limit, audit, cancel, *, search=None, diagnostics=None):
    claims = defaultdict(list)
    series = defaultdict(set)
    for t in sorted(competing):
        cancel()
        row = _prioritize(competing[t], limit, audit, frame=t, search=search)
        neighbors = _Sites(row, t, search) if len(row) > 1 else None
        for i, (tr, a, b, obj) in enumerate(row):
            if neighbors is not None and neighbors.conflict(obj, skip=i):
                audit["competing"] += 1
                continue
            if b - a - 1 > MAX_GAP:
                series[tr.number, a, b].add(t)
            claims[t].append((tr, a, b, obj))
    approved = {key: _continuous_sites(key[1], key[2], pts) for key, pts in series.items()}
    for t in claims:
        cancel()
        accepted = []
        for tr, a, b, obj in claims[t]:
            if b - a - 1 > MAX_GAP:
                sites = approved[tr.number, a, b]
                if t not in sites:
                    audit["arcs"]["longUnsupported"] += 1
                    if diagnostics is not None:
                        diagnostics.continuous_veto(tr.number, t)
                    continue
                obj["recovery_evidence"]["longSupportedFrames"] = len(sites)
            accepted.append((tr, a, b, obj))
        yield t, accepted


def add_ring_gaps(frames, plan, tracks, channel, cancel, progress=None, *, drifts=None):
    """Search each missing exposure independently between two verified detections."""
    limit = gap_limit(plan["relinkSettings"])
    times = plan["times"]
    audit = dict(
        version=VERSION,
        maxGap=limit,
        searchMaxGap=search_limit(plan["relinkSettings"]),
        considered=0,
        measured=0,
        competing=0,
        added=0,
        partialGaps=0,
        completeGaps=0,
        relinkAnchors=0,
        templateRefined=0,
        peripheralRecovered=0,
    )
    plan.pop("gapDiagnostics", None)
    plan["localRecovery"]["ringGap"] = audit
    if not audit["searchMaxGap"] or len(times) < 3:
        return 0
    # The original template pass depends only on the maximum fragment gap.
    # Arc evidence has its own gates and never loosens this pass.
    _, shift, change, allowance = next(row for row in _SEARCH_BOUNDS if limit <= row[0])
    search = _Search(frames, plan, allowance)
    scale = search.scale

    relinks = _validated_relinks(plan)
    requests = defaultdict(list)
    for tr in tracks:
        cancel()
        if tr.tentative:
            continue
        observed = _global_times(tr)
        for a, b in zip(observed, observed[1:]):
            if not 1 <= b - a - 1 <= limit:
                continue
            if all(t in tr.hits for t in range(a + 1, b)):
                continue
            if any(times[t] != times[a] + t - a for t in range(a + 1, b + 1)):
                continue
            left, right = tr.hits[a], tr.hits[b]
            if not all(
                _anchor(o, tr, relinks) and frames[t].get("reg") is not None
                for t, o in ((a, left), (b, right))
            ):
                continue
            r = min(left["r"], right["r"])
            if r * scale < 7 or r < (1 - change) * max(left["r"], right["r"]):
                continue
            if np.linalg.norm(_xy(left) - _xy(right)) > shift * r:
                continue
            requests[a, b].append((tr, left, right))

    # Process one plane per gap group; cache tiny endpoint signatures instead
    # of retaining a whole long sequence of original images in memory.
    competing = defaultdict(list)
    for a, b in sorted(requests):
        cancel()
        group = []
        for tr, left, right in requests[a, b]:
            endpoints = ((a, left), (b, right))
            contact = any(
                _blocked(search.index(t), _xy(o), o["r"], o["_review_index"]) for t, o in endpoints
            )
            if contact and (b - a != 2 or any(
                _blocked(search.index(t), _xy(o), o["r"], o["_review_index"], peripheral=True)
                for t, o in endpoints
            )):
                continue
            group.append((tr, left, right, contact))
        signs = {}
        for t in range(a + 1, b):
            cancel()
            if not group or frames[t].get("reg") is None:
                continue
            if progress:
                progress(times[t] + 1)
            for tr, left, right, contact in group:
                cancel()
                if t in tr.hits:
                    continue
                audit["considered"] += 1
                obj = search.measure(t, a, b, left, right, signs.get(tr.number), peripheral=contact)
                if obj is not None:
                    signs[tr.number] = obj["recovery_evidence"]["gradientPolarity"]
                    competing[t].append((tr, a, b, obj))
                    audit["measured"] += 1

    from guvstudio.tracking.arc_recovery import supplement

    from guvstudio.tracking.gap_diagnostics import GapDiagnostics

    diagnostics = GapDiagnostics(times)
    supplement(frames, plan, tracks, search, competing, drifts, audit, cancel, progress, diagnostics=diagnostics)
    audit["templateAttempts"] = audit["considered"]
    audit["considered"] += audit["arcs"]["tested"]
    audit["measured"] += audit["arcs"]["proposed"]
    # Veto both claims to the same site in this exposure. A blank or
    # contested exposure must not erase valid measurements in other frames.
    changed = {}
    starts = {}
    for t, claims in _verified_claims(competing, limit, audit, cancel, search=search, diagnostics=diagnostics):
        for tr, a, b, obj in claims:
            diagnostics.measured(tr.number, t)
            pool = frames[t]["objects"]
            j = len(pool)
            obj["_review_index"] = j
            pool.append(obj)
            _exclude_background(frames[t].get("exterior"), obj, scale)
            _attach(t, j, obj, tr, plan, channel)
            audit["added"] += 1
            audit["templateRefined"] += int(obj["recovery_evidence"]["templateRefined"])
            audit["peripheralRecovered"] += int(obj["recovery_evidence"]["peripheralContact"])
            if obj["recovery_evidence"].get("arcVersion"):
                arcs = audit["arcs"]
                arcs["added"] += 1
                arcs["separated"] += int(bool(obj["recovery_evidence"].get("separatorLines")))
                arcs["longAdded"] += int(bool(obj["recovery_evidence"].get("longStationary")))
                arcs["ridgeAdded"] += int(bool(obj["recovery_evidence"].get("arcRidge")))
                arcs["spotAdded"] += int(bool(obj["recovery_evidence"].get("rimPunctum")))
                arcs["adjacent"] += int(obj["recovery_evidence"]["peripheralContact"])
                arcs["multiFrame"] += int(b - a > 2)
                arcs["extended"] += int(b - a - 1 > limit)
            if any("original_open_number" in tr.hits[end] for end in (a, b)):
                audit["relinkAnchors"] += 1
            changed[tr.number, b] = tr
            starts[tr.number, b] = a
    if changed:
        for key, tr in changed.items():
            complete = all(t in tr.hits for t in range(starts[key] + 1, key[1]))
            audit["completeGaps" if complete else "partialGaps"] += 1
        _continuity(plan, changed, channel)
    if diagnostics.pending:
        plan["gapDiagnostics"] = diagnostics.compact()
    arc_stats = audit["arcs"]
    arc_stats["competing"] = arc_stats["proposed"] - arc_stats["added"] - arc_stats.get("longUnsupported", 0)
    plan["localRecovery"]["added"] += audit["added"]
    return audit["added"]
