"""End-to-end contracts for the opt-in tracking extension and split tables."""

import csv
import math
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import numpy as np

from guvstudio.pipeline.smart_overrides import normalize
from guvstudio.reporting.motion_audit import LINKS, SPLITS, write
from guvstudio.review.plan import same_associations
from guvstudio.selection.track_control import relink_settings
from guvstudio.tracking.motion_join import reconnect
from guvstudio.tracking.open_tracking import Identity
from guvstudio.tracking.split_candidates import NO_CHANNEL, NO_IMAGE, TOO_SHORT, analyze


def noop():
    pass


def synthetic_tracks(*, groups=((0, 1, 2, 3), (6, 7, 8, 9)), speed=6, level=11):
    end = max(max(g) for g in groups) + 1
    drifts = [np.zeros(2) for _ in range(end)]
    plan = dict(
        key="01_01",
        size=976,
        times=list(range(10, 10 + end)),
        locator=0,
        availability=[{} for _ in drifts],
        relinkSettings=relink_settings(level),
        open_events=[],
        open_frame_counts=[dict(provisional=0, new=0, reappeared=0, relinked=0) for _ in drifts],
    )
    tracks = []
    for i, group in enumerate(groups, 1):
        track = Identity(i)
        for t in group:
            status = "linked" if track.hits else "new"
            plan["open_frame_counts"][t]["new"] += int(status == "new")
            track.observe(
                t,
                dict(x=70 + t * speed, y=95, r=20, d=40, _review_index=i),
                drifts[t],
                status,
                (),
                "定位",
            )
        tracks.append(track)
    return tracks, plan, drifts


def run(tracks, plan, drifts, raw=True, speed=6):
    def read(item, t, channel):
        if not raw:
            return np.zeros((200, 300), dtype="float32")
        yy, xx = np.ogrid[:200, :360]
        return np.exp(-0.5 * ((np.hypot(xx - 70 - t * speed, yy - 95) - 20) / 1.6) ** 2).astype("float32")

    with (
        patch("guvstudio.core.runtime.tracking_plane", read),
        patch("guvstudio.tracking.motion_rim.tracking_plane", read),
    ):
        return reconnect(tracks, plan, drifts, "定位", noop)


def field_with_daughters():
    def obj(k, x, d):
        row = [None] * 24
        row[0:3] = [f"01_01_G{k:02}", x, 80]
        row[19:21] = [math.pi * (d / 2) ** 2, d]
        return row

    frames = []
    for t in range(10, 24):
        x = 95 + t
        rows = [obj(1, x, 48)] if t < 16 else [obj(2, x - 21, 34), obj(3 if t < 18 else 4, x + 21, 34)]
        frames.append(dict(sourceFrame=t, objects=rows))
    return dict(key="01_01", pixelScale=1, frames=frames, hasMembrane=True, membraneChannel=0)


class MotionOptions(unittest.TestCase):
    def test_sparse_flags_are_independent(self):
        off = dict(drift_tracking=False, split_detection=False)
        self.assertEqual(normalize(off), {})
        self.assertEqual(normalize(dict(off, smart_bridge=False)), dict(smart_bridge=False))
        for flag in off:
            self.assertEqual(normalize({**off, flag: True}), {flag: True})
            for value in (1, 0, "false", {}, []):
                with self.assertRaises(ValueError):
                    normalize({flag: value})

    def test_merge_whole_disjoint_segments_without_synthetic_rows(self):
        tracks, plan, drifts = synthetic_tracks()
        kept = run(tracks, plan, drifts)
        self.assertEqual(len(kept), 1)
        self.assertEqual(sorted(kept[0].hits), [0, 1, 2, 3, 6, 7, 8, 9])
        self.assertEqual(kept[0].last, 9)
        audit = plan["motionAudit"]
        self.assertEqual(audit["accepted"], 1)
        p = audit["links"][0]
        self.assertEqual((p["from"], p["to"], p["gap"]), (14, 17, 2))
        self.assertEqual((p["target"], p["fragment"]), ("01_01_G01", "01_01_G02"))
        self.assertEqual(plan["open_frame_counts"][6]["new"], 0)
        self.assertEqual(plan["open_frame_counts"][6]["reappeared"], 1)
        self.assertTrue(all(e["motionJoin"] for e in plan["open_events"]))
        self.assertTrue(all(e["sourceFrame"] >= 17 for e in plan["open_events"]))

    def test_fast_multiple_fragment_chain_retains_first_id(self):
        tracks, plan, drifts = synthetic_tracks(groups=((0, 1, 2), (3, 4, 5), (6, 7, 8)), speed=19)
        kept = run(tracks, plan, drifts, speed=19)
        self.assertEqual([tr.number for tr in kept], [1])
        self.assertEqual([p["target"] for p in plan["motionAudit"]["links"]], ["01_01_G01"] * 2)
        self.assertEqual(len(kept[0].hits), 9)

    def test_unavailable_evidence_competing_owner_or_disabled_gap_does_not_join(self):
        for why in ("raw", "gap", "neighbor", "late", "short", "evidence", "fixed", "collision"):
            with self.subTest(why=why):
                tr, p, d = synthetic_tracks(level=0 if why == "gap" else 11)
                if why == "neighbor":
                    tr[1].tentative = True
                    tr[1].possible = {1, 3}
                if why == "late":
                    tr[0].tentative = True
                if why == "short":
                    tr, p, d = synthetic_tracks(groups=((0,), (1, 2)))
                if why == "evidence":
                    tr[0].hits[3]["recovery_evidence"] = {"anchors": [2, 4]}
                if why == "fixed":
                    p["trackingStartFrame"] = 11
                if why == "collision":
                    rival = Identity(3)
                    rival.observe(4, dict(x=94, y=96, r=20, d=40, _review_index=3), d[4], "new", (), "定位")
                    tr.append(rival)
                kept = run(tr, p, d, raw=why != "raw")
                self.assertEqual(len(kept), len(tr))
                self.assertEqual(p["motionAudit"]["accepted"], 0)

    def test_toggling_legacy_relink_thresholds_never_replays_motion(self):
        f = {
            "motionAudit": {"version": 1},
            "relinkAudit": {"settings": relink_settings(5), "version": 2, "proposals": []},
        }
        self.assertTrue(same_associations(f, relink_settings(5), relink_settings(5)))
        self.assertFalse(same_associations(f, relink_settings(5), relink_settings(4)))

    def test_split_preserves_measurements_and_uses_real_ids_even_when_they_change(self):
        f = field_with_daughters()
        copy = deepcopy(f)
        read = []

        def image(n):
            read.append(n)
            y, x = np.ogrid[:180, :200]
            return sum(
                np.exp(-0.5 * ((np.hypot(x - x0, y - 80) - 17) / 1.1) ** 2)
                for x0 in (95 + n - 21, 95 + n + 21)
            )

        result = analyze(f, noop, image)
        self.assertEqual(f, copy)
        self.assertEqual(len(result["candidates"]), 1)
        c = result["candidates"][0]
        self.assertEqual((c["lastSingle"], c["firstPair"], c["gapFrame"]), (15, 16, 16))
        self.assertEqual(c["labelsByFrame"]["16"], ["01_01_G02", "01_01_G03"])
        self.assertEqual(c["labelsByFrame"]["19"], ["01_01_G02", "01_01_G04"])
        self.assertTrue(c["ambiguous"])
        self.assertTrue(set(read).issubset(range(16, 22)))

    def test_no_fallback_from_internal_signal_to_membrane(self):
        f = field_with_daughters()
        missing = analyze(f, noop)
        self.assertEqual(missing["note"], NO_IMAGE)
        self.assertIsNone(missing["candidates"][0]["gapFrame"])
        f["hasMembrane"] = False
        f["membraneChannel"] = None
        no_membrane = analyze(f, noop, lambda _: self.fail("No membrane source"))
        self.assertEqual(no_membrane["note"], NO_CHANNEL)
        self.assertIsNone(no_membrane["candidates"][0]["gapFrame"])
        f["frames"] = f["frames"][:5]
        self.assertEqual(analyze(f, noop)["note"], TOO_SHORT)

    def test_disabled_tables_absent_and_empty_audit_has_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "results"
            folder.mkdir()
            f = field_with_daughters()
            write(root, [f], noop)
            self.assertEqual(list(folder.iterdir()), [])
            f["motionAudit"] = dict(version=1, accepted=0, links=[])
            f["splitReview"] = analyze(f, noop)
            write(root, [f], noop)
            for name, n in ((LINKS, 1), (SPLITS, 2)):
                with (folder / name).open(encoding="utf-8-sig", newline="") as fd:
                    rows = list(csv.reader(fd))
                    self.assertEqual(len(rows), n)
                    self.assertEqual(len({len(row) for row in rows}), 1)

    def test_one_fixed_scale_resolves_noisy_detected_radius_without_inserting_any_frame(self):
        tr, p, d = synthetic_tracks()
        for o in tr[0].hits.values():
            o.update(r=17.5, d=35)
        for o in tr[1].hits.values():
            o.update(r=22, d=44)
        kept = run(tr, p, d)
        self.assertEqual(len(kept), 1)
        link = p["motionAudit"]["links"][0]
        self.assertIn(link["method"], {"fixed_scale", "continuous_rim"})
        self.assertEqual(link["verifiedFrames"][0], 14)
        self.assertEqual(link["verifiedFrames"][-1], 17)
        self.assertEqual(len(kept[0].hits), 8)

    def test_agent_honors_status_and_paginates_saved_candidates(self):
        from types import SimpleNamespace

        from guvstudio.agent.access import RequestError
        from guvstudio.agent.diagnostics import motion

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "results").mkdir()
            cfg = {"simple_analysis": {"strategy": dict(drift_tracking=True, split_detection=True)}}
            scope = SimpleNamespace(project=lambda _: SimpleNamespace(root=root))
            f = field_with_daughters()
            tr, p, d = synthetic_tracks(groups=((0, 1, 2), (3, 4, 5), (6, 7, 8)))
            run(tr, p, d)
            f.update(motionAudit=p["motionAudit"], splitReview=analyze(f, noop))
            with (
                patch("guvstudio.agent.diagnostics.read_manifest", return_value=cfg),
                patch("guvstudio.agent.diagnostics._fields", return_value=[dict(field="01_01", frames=14)]),
            ):
                self.assertFalse(motion(scope, "demo", "splits")["available"])
                write(root, [f], noop)
                row = motion(scope, "demo", "splits")
                self.assertTrue(row["available"])
                self.assertEqual(row["items"][0]["status"], "candidate")
                self.assertIsNone(row["items"][0]["gap_frame"])
                self.assertEqual(row["items"][0]["first_pair"], 16)
                first = motion(scope, "demo", "links", field="01_01", limit=1)
                self.assertEqual((first["total"], first["next_offset"]), (2, 1))
                second = motion(scope, "demo", "links", offset=1, limit=1)
                self.assertIsNone(second["next_offset"])
                self.assertEqual(second["items"][0]["target"], "01_01_G01")
                with self.assertRaises(RequestError):
                    motion(scope, "demo", "links", field="02_99")
