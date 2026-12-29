"""Shared ranking contract for review, the desktop handoff, Agent and the audit CSV."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from guvstudio.agent import compute, tools
from guvstudio.core.models import Source
from guvstudio.desktop.jobs import RunSettings
from guvstudio.review import drafts
from guvstudio.review.settings import LIVE_FILTERS, review_filters
from guvstudio.selection import best_tracks, ranking_rule
from guvstudio.selection.track_control import relink_settings
from test_ranking_v2 import sample


def node(body, data):
    script = """
    global.window=global;
    for(const f of ["clear_rules","quality_controls","ranking_rule","reliable_tracks","stability_review"])
      require("./viewer/"+f+".js");
    const data=JSON.parse(require("fs").readFileSync(0,"utf8"));
    """ + body
    return json.loads(subprocess.check_output(
        ["node", "-e", script], input=json.dumps(data).encode(),
        cwd=Path(__file__).resolve().parents[1], timeout=20,
    ))


def launch(rule):
    return RunSettings(
        inputs=(), destination=Path("results"), fit="recommended",
        strategy={"candidate_mode": "auto_select", "detection_policy": "balanced"},
        cohort={"mode": "all", "frames": {}}, relink=relink_settings(5),
        clear=False, strictness="standard", stability="off", ranges={"px": (0, 0)},
        top_n=rule, regions=(1.5, 1.5, 1.5),
    )


class SelectionContract(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js required for browser parity")
    def test_selection_and_audit_agree_after_manual_edits(self):
        # The ranking table, overlay and audit export must agree even with tied scores.
        tied = sample(n=1, scene=7, gap=(), jump=False)
        cutoff = best_tracks.rank(tied, top_n=1, clear_only=False)["rows"][0]["score"]
        sparse = sample(n=6, scene=7, gap=(1, 4), jump=False)
        zero = sample(n=1, scene=2, gap=(), jump=False)
        obj, pending = zero["frames"][0]["objects"]
        obj[19] = obj[20] = obj[23] = obj[24] = None
        pending[8] = "身份待定"
        missing_shape = sample(n=3, scene=1, gap=(), jump=False)
        missing_shape["frames"][1]["objects"][0][24] = None
        cases = [
            dict(field=tied, rule=2, remove=["S_G01"], add=["S_G05"]),
            dict(field=tied, rule=dict(mode="percent", value=33.3), remove=["S_G03"]),
            # G03 was removed at a previous cutoff. Changing the quota must not hide that choice.
            dict(field=tied, rule=dict(mode="percent", value=20), remove=["S_G03"]),
            dict(field=tied, rule=dict(mode="score", value=cutoff), remove=["S_G01"]),
            dict(field=tied, rule=dict(mode="score", value=cutoff + 1), add=["S_G07"]),
            dict(field=zero, rule=dict(mode="score", value=0)),
            dict(field=sparse, rule=dict(mode="percent", value=50), reference=1),
            dict(field=sparse, rule=dict(mode="percent", value=0.1), bounds=[25, 45]),
            dict(field=sparse, rule=dict(mode="score", value=1000)),
            dict(field=missing_shape, rule=dict(mode="score", value=0), clear=True, stability="trajectory"),
        ]
        actual = node("""
        console.log(JSON.stringify(data.map(({field:f,rule,remove=[],add=[],reference=null,bounds=[0,0],
                                               clear=false,stability="off"})=>{
          const s=GUVStability.select(f,GUVReliable.idsFrom(f),bounds,clear,"standard",stability,
            reference,rule,remove,add);
          const r=s.ranking;
          return {decision:r.selectionRule, rows:r.rows.map(x=>[x.id,x.rank,x.score,x.selected]),
            removed:r.rows.filter(x=>x.manuallyRemoved).map(x=>x.id),
            final:r.selected, counts:s.sizes.map(x=>x.count)};
        })));
        """, cases)
        for case, got in zip(cases, actual, strict=True):
            field, rule = case["field"], case["rule"]
            low_high, ref = case.get("bounds", [0, 0]), case.get("reference")
            remove, add = case.get("remove", []), case.get("add", [])
            clear, stability = case.get("clear", False), case.get("stability", "off")
            with self.subTest(rule=rule, ref=ref, auto=got["decision"]["automatic"]):
                result = best_tracks.rank(
                    field, top_n=rule, clear_only=clear, size_range=low_high,
                    reference_frame=ref, stability=stability,
                )
                rows = [
                    dict(zip(best_tracks.AUDIT_HEADERS, line, strict=True))
                    for line in best_tracks.audit_rows(
                        field, result, clear, low_high, ref, stability=stability, excluded=remove, included=add,
                    )
                ]
                self.assertEqual(got["decision"], result["selectionRule"])
                self.assertEqual(got["removed"], [
                    int(x["GUV编号"].split("_G")[1]) for x in rows if x["判定"] == "复核时手动移除"
                ])
                self.assertEqual(got["rows"], [
                    [int(x["GUV编号"].split("_G")[1]), x["名次"], x["综合分(千分)"], x["入选"] == "是"]
                    for x in rows
                ])
                final = {x["GUV编号"] for x in rows if x["入选"] == "是"}
                self.assertEqual({f"S_G{i:02d}" for i in got["final"]}, final)
                self.assertEqual(got["counts"], [
                    sum((i in indices and o[0] not in remove) or o[0] in add for i, o in enumerate(fr["objects"]))
                    for fr, indices in zip(field["frames"], result["kept"], strict=True)
                ])
                for x in rows:
                    self.assertEqual(x["自动入选编号数"], got["decision"]["automatic"])
                    self.assertEqual(x["实际入选编号数"], len(final))
                    self.assertEqual(x["每视野目标数"], got["decision"]["target"])
                    self.assertEqual(x["自动入选最低分(千分)"], got["decision"]["lowestSelectedScore"])
                    self.assertEqual(x["名额处同分"] == "是", got["decision"]["boundaryTie"])

    @unittest.skipUnless(shutil.which("node"), "Node.js required for browser parity")
    def test_decimal_precision_and_no_count_cap_for_other_rules(self):
        rules = [dict(mode="percent", value=p) for p in (0.1, 2.3, 50.1, 100)] + [dict(mode="score", value=0)]
        field = sample(n=1, scene=1000, gap=(), jump=False)
        results = node("""
        const {field:f,rules}=data,ids=GUVReliable.idsFrom(f);
        console.log(JSON.stringify(rules.map(n=>GUVReliable.rank(f,ids,[0,0],false,null,n).selectionRule)));
        """, dict(field=field, rules=rules))
        for rule, got, count in zip(rules, results, (1, 23, 501, 1000, 1000), strict=True):
            with self.subTest(rule=rule):
                self.assertEqual(got["automatic"], count)
                self.assertEqual(got, best_tracks.rank(field, top_n=rule, clear_only=False)["selectionRule"])

    @unittest.skipUnless(shutil.which("node"), "Node.js required for desktop URL parsing")
    def test_trial_url_and_saved_draft_restore_the_exact_rule(self):
        rules = [None, 70, dict(mode="percent", value=2.3), dict(mode="score", value=0)]
        urls = [urlencode(launch(r).query({"key": "S", "spatialUnit": "px"}, 1, 1, 3)) for r in rules]
        parsed = node("""
        console.log(JSON.stringify(data.map(u=>GUVReliable.parse(new URLSearchParams(u).get("topN")))));
        """, urls)
        self.assertEqual(parsed, rules)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            root = Path(temp) / "synthetic"
            (root / "data").mkdir(parents=True)
            (root / "data/study.js").write_text("{}", encoding="utf8")
            for rule in parsed:
                with self.subTest(rule=rule):
                    cfg = launch(rule).payload()
                    draft = {k: cfg[k] for k in LIVE_FILTERS | {"trackingFit", "quality"}}
                    saved = {"draft": draft, "qualityVersion": 4}
                    drafts.save(root, dict(drafts.snapshot(root), value=saved))
                    restored = drafts.read_draft(root)["draft"]
                    self.assertEqual(launch(1).with_web_draft(restored).top_n, rule)
                    self.assertEqual(review_filters({k: restored[k] for k in LIVE_FILTERS})["topN"], rule)

    def test_agent_contract_reaches_the_same_pipeline_rule(self):
        scope = SimpleNamespace(inputs=Path("."), projects=Path("results"), only_projects=False,
                                allow_run=True, max_workers=1)
        source = SimpleNamespace(source=Source("synthetic", 0, None, 0, None), channels=[0], z=[0])
        args = dict(source="synthetic", request_id="contract")
        with patch.object(compute, "_inspect", return_value=source), patch("guvstudio.pipeline.smart.run") as run:
            for request, expected in [
                ({}, None), (dict(top_n=70), 70),
                (dict(top_percent=2.3), dict(mode="percent", value=2.3)),
                (dict(min_score=0), dict(mode="score", value=0)),
            ]:
                with self.subTest(request=request):
                    params = dict(args, **request)
                    tools.validate(scope, "guv_analyze", params)
                    compute.execute(scope, "guv_analyze", params, lambda *_: None, lambda: False)
                    self.assertEqual(run.call_args.kwargs["top_n"], expected)
        for request in [
            dict(top_n=1, top_percent=5), dict(top_percent=25, min_score=0), dict(top_n=2, min_score=0),
            dict(top_percent=1.01), dict(min_score=0.5), dict(top_percent=0), dict(min_score=1001),
        ]:
            with self.subTest(request=request):
                with self.assertRaises(ValueError):
                    tools.validate(scope, "guv_analyze", dict(args, **request))
                with self.assertRaises(ValueError):
                    ranking_rule.from_agent(request)
