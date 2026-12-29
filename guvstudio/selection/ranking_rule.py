"""Apply a single sampling rule to sorted, eligible tracks from one field.

The wire key topN remains an integer for existing projects, or null for off.
A discriminated object represents the two new rules. It is never a frame count.
"""

Rule = int | dict | None
LABELS = {"count": "数量", "percent": "比例", "score": "最低分"}
DEFAULTS = {"count": 70, "percent": 20, "score": 700}
RANGES = {"count": (1, 500, 1), "percent": (0.1, 100, 0.1), "score": (0, 1000, 1)}


def normalize(raw: Rule) -> Rule:
    if raw is None:
        return None
    if type(raw) is int:
        if 1 <= raw <= 500:
            return raw
        raise ValueError("数量须为 1–500 的整数。")
    if not isinstance(raw, dict) or set(raw) != {"mode", "value"}:
        raise ValueError("请选择一种优选方式，并填写数值。")
    mode, v = raw["mode"], raw["value"]
    if mode == "score":
        if type(v) is not int or not 0 <= v <= 1000:
            raise ValueError("最低分须为 0–1000 的整数。")
        return {"mode": mode, "value": v}
    if mode == "percent":
        if type(v) not in (int, float) or not 0.1 <= v <= 100 or round(v, 1) != v:
            raise ValueError("比例须在 0.1%–100% 之间，最多一位小数。")
        return {"mode": mode, "value": int(v) if v == int(v) else v}
    raise ValueError("未知的优选方式。")


def make(mode, value):
    return normalize(value if mode == "count" else {"mode": mode, "value": value})


def parts(rule):
    rule = normalize(rule)
    if isinstance(rule, dict):
        return rule["mode"], rule["value"]
    return ("count", rule) if rule is not None else ("off", None)


def from_text(mode, text):
    try:
        v = float(text.strip()) if mode == "percent" else int(text.strip())
    except (TypeError, ValueError):
        raise ValueError("请填写有效的优选数值。") from None
    return make(mode, v)


def from_agent(params):
    keys = [(mode, params[k]) for mode, k in (
        ("count", "top_n"), ("percent", "top_percent"), ("score", "min_score")
    ) if k in params]
    if len(keys) > 1:
        raise ValueError("一次只能选择数量、比例或最低分中的一项。")
    return make(*keys[0]) if keys else None


def label(rule):
    mode, v = parts(rule)
    if mode == "score":
        return f"综合分 ≥ {v} 分"
    if mode == "percent":
        return f"前 {v}%"
    return f"前 {v} 条" if mode == "count" else "不优选"


def decide(rule, candidates):
    """No hidden cap on percentages or scores. Use tenths of a percent as integers."""
    mode, v = parts(rule)
    eligible = len(candidates)
    if mode == "off":
        raise ValueError("请先启用质量优选。")
    if mode == "score":
        target = None
        automatic = sum(r["score"] >= v for r in candidates)
    else:
        target = v if mode == "count" else (eligible * round(v * 10) + 999) // 1000
        automatic = min(target, eligible)
    low = candidates[automatic - 1]["score"] if automatic else None
    tied = bool(0 < automatic < eligible and candidates[automatic]["score"] == low)
    return dict(
        mode=mode, value=v, eligible=eligible, target=target, automatic=automatic,
        lowestSelectedScore=low, boundaryTie=tied,
    )


def note(rule):
    mode, _ = parts(rule)
    return {
        "count": "按名次取前 N 条。可排名轨迹不足时全部保留。",
        "percent": "每个视野的可排名轨迹数乘比例，向上取整。按名次取足，不扩大同分组。",
        "score": "比较显示的整数综合分，达到最低分的轨迹全部入选，包括同分轨迹。",
        "off": "不按质量优选。",
    }[mode]
