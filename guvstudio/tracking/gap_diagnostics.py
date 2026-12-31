"""Compact, per-ID reasons for missing measurements between observed endpoints.

This explains the saved search, independently of selection. Do not turn a
failed check into a claim that the biological object disappeared.
"""

from guvstudio.core.geometry import fixed_guv_id

LABELS = {
    "gap_limit": "缺口超过同号补找上限",
    "timeline": "输入帧序有间断",
    "missing_frame": "缺少本帧定位图像",
    "unverified": "两端的身份或图像不足以核对",
    "joined_endpoint": "端点是接回片段，不能再据此延长搜索",
    "small": "端点半径不足 8 个原图像素",
    "size": "两端半径变化超过限制",
    "shift": "扣除视野漂移后，两端位移仍过大",
    "stationary": "长缺口的尺寸、位置或图像证据不足",
    "anchor_conflict": "端点与另一候选重叠，身份不确定",
    "anchor_edge": "至少一端缺少足够清楚的圆弧",
    "anchor_size": "按原图重定位后，两端半径不一致",
    "occupied": "预计位置已有相互冲突的候选",
    "edge": "本帧看不清足够长的圆弧",
    "contact_arc": "邻球接触，独立边界证据不足",
    "motion": "本帧圆心或半径偏离两端预期",
    "profile": "本帧膜边强度分布与端点不符",
    "context": "球周局部纹理与端点不符",
    "surroundings": "周围结构与端点不符",
    "competing": "多条轨迹竞争同一位置",
    "long_support": "长缺口内可独立核实的帧不够连续",
}


class GapDiagnostics:
    """Keep only unresolved requests, then coalesce consecutive equal reasons."""

    def __init__(self, times):
        self.times = times
        self.pending = {}

    def record(self, gap, positions, reason):
        # Record proposals tentatively, then remove only the actual measurements.
        if reason == "offered":
            reason = "competing"
        value = (gap.a, gap.b, reason)
        for t in positions:
            self.pending[gap.track.number, t] = value

    def continuous_veto(self, n, t):
        a, b, _ = self.pending[n, t]
        self.pending[n, t] = (a, b, "long_support")

    def measured(self, n, t):
        self.pending.pop((n, t), None)

    def compact(self):
        records, names = {}, {}
        for (n, t), (a, b, code) in sorted(self.pending.items()):
            start, end, frame = self.times[a] + 1, self.times[b] + 1, self.times[t] + 1
            names[code] = LABELS[code]
            runs = records.setdefault(str(n), [])
            if runs and runs[-1][1] + 1 == frame and runs[-1][2:] == [start, end, code]:
                runs[-1][1] = frame
            else:
                runs.append([frame, frame, start, end, code])
        return dict(version=1, labels=names, byNumber=records)


def export_missing(fields, writer):
    """Omit manually restored frames. Old projects without this evidence stay unchanged."""
    if not any((f.get("gapDiagnostics") or {}).get("byNumber") for f in fields):
        return
    out = writer("同号缺口明细.csv")
    out.writerow([
        "视野编号", "GUV编号", "缺测起始原始帧", "缺测结束原始帧", "连续缺测帧数(同原因)",
        "核查左端原始帧", "核查右端原始帧", "自动补找未通过原因", "原因代码",
    ])
    for field in fields:
        details = field.get("gapDiagnostics") or {}
        if details.get("version") != 1:
            continue
        found = {
            f["sourceFrame"]: {o[0] for o in f["objects"] if o is not None}
            for f in field["frames"]
        }
        for n, rows in details["byNumber"].items():
            uid = fixed_guv_id(field["key"], int(n))
            for first, last, left, right, code in rows:
                if uid not in found.get(left, ()) or uid not in found.get(right, ()):
                    continue
                start = None
                for t in range(first, last + 2):
                    if t <= last and t in found and uid not in found[t]:
                        if start is None:
                            start = t
                    elif start is not None:
                        out.writerow([
                            field["key"], uid, start, t - 1, t - start, left, right,
                            details["labels"].get(code, code), code,
                        ])
                        start = None
