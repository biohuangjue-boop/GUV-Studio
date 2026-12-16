"""Migrate explicit decisions only across identical, unambiguous observations."""

import csv
from collections import defaultdict
from pathlib import Path

from guvstudio.selection.cohort import eligible_manual_ids
from guvstudio.selection.observation_filter import normalize as normalize_observations

REPORT = "手动修改核对.csv"


def _evidence(field, wanted, check):
    """A track signature consists of every (source frame, pixel-bound candidate key)."""
    signature = defaultdict(set)
    uncertain = {v["id"] for v in field.get("openIdentity", []) if v.get("provisional")}
    for fr in field["frames"]:
        check()
        keys = fr.get("candidateKeys", ())
        for i, row in enumerate(fr["objects"]):
            track = row[0]
            if wanted is not None and track not in wanted:
                continue
            if row[8] == "身份待定" or i >= len(keys) or not keys[i]:
                uncertain.add(track)
                continue
            signature[track].add((fr["sourceFrame"], keys[i]))
    return {k: frozenset(v) for k, v in signature.items() if v and k not in uncertain}


def transfer(previous, fields, config, stage, check):
    """Never match on ordinal alone, proximity alone or a subset of an old track."""
    if previous is None or previous.study.get("previewOnly") or config.get("stage") == "trial":
        return
    original = previous.study.get("simpleAnalysis") or {}
    groups = (("excludedIds", "移除整条"), ("includedIds", "加入整条"))
    old_masks = original.get("excludedObservations", {})
    if not old_masks and not any(original.get(k) for k, _ in groups):
        return
    prior = {f["key"]: f for f in previous.fields}
    current = {f["key"]: f for f in fields}
    logs = []
    assignments = {k: defaultdict(list) for k, _ in groups}
    for key, old in prior.items():
        decisions = [(k, name, x) for k, name in groups for x in original.get(k, {}).get(key, [])]
        if not decisions:
            continue
        new = current.get(key)
        if new:
            allowed = eligible_manual_ids(new, config["cohort"])
            source = _evidence(old, {x for _, _, x in decisions}, check)
            reverse = defaultdict(list)
            for track, signature in _evidence(new, None, check).items():
                reverse[signature].append(track)
        for action, name, track in decisions:
            candidates = reverse.get(source.get(track), []) if new else []
            target = ""
            if len(candidates) != 1:
                reason = "候选、轨迹或身份发生变化"
            elif action == "includedIds" and allowed is not None and candidates[0] not in allowed:
                reason = "未出现在新的入组范围内"
            else:
                target = candidates[0]
                assignments[action][key].append(target)
                reason = "全部观测的帧号与候选一致"
            logs.append((key, name, track, target, "已沿用" if target else "待核对", reason))
    for action, _ in groups:
        config[action] = {k: sorted(v) for k, v in assignments[action].items() if v}
    # A legacy raw ID is not a frame-bound observation key.
    saved = normalize_observations(
        old_masks,
        [
            f
            for f in fields
            if all(len(fr.get("candidateKeys", ())) == len(fr["objects"]) for fr in f["frames"])
        ],
        retain_only=True,
    )
    unmatched = {}
    for key, values in old_masks.items():
        kept = set(saved.get(key, ()))
        for code in values:
            ok = code in kept
            if not ok:
                unmatched.setdefault(key, []).append(code)
            logs.append(
                (
                    key,
                    "排除单帧",
                    code,
                    code if ok else "",
                    "已沿用" if ok else "待核对",
                    "原始帧与候选一致" if ok else "原始帧或候选发生变化",
                )
            )
    config["excludedObservations"] = saved
    config["unmatchedObservationExclusions"] = unmatched
    if logs:
        retained = sum(bool(row[3]) for row in logs)
        config["manualTransfer"] = dict(
            retained=retained,
            unresolved=len(logs) - retained,
            source=previous.study["study"],
            file="results/" + REPORT,
        )
        with (Path(stage) / "results" / REPORT).open("w", encoding="utf-8-sig", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(["视野", "操作", "原编号或观测", "新编号或观测", "状态", "依据"])
            out.writerows(logs)
