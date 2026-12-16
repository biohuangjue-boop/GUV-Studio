"""Stable per-frame observation exclusions, independent of the assigned track number."""


def key(frame, index):
    keys = frame.get("candidateKeys")
    candidate = keys[index] if keys else frame["objects"][index][0]
    return f"{frame['sourceFrame']}:{candidate}"


def normalize(value, fields, *, retain_only=False):
    if not isinstance(value, dict):
        raise ValueError("单帧排除记录需要按视野保存")
    known = {f["key"] for f in fields}
    if not retain_only and value.keys() - known:
        raise ValueError("单帧排除包含未知视野")
    result = {}
    for field in fields:
        codes = value.get(field["key"], [])
        if not isinstance(codes, list) or any(not isinstance(k, str) for k in codes):
            raise ValueError("单帧排除记录格式无效")
        if not codes:
            continue
        valid = {key(fr, j) for fr in field["frames"] for j in range(len(fr["objects"]))}
        selected = set(codes)
        if not retain_only and selected - valid:
            raise ValueError("所选帧观测与复核版本不匹配")
        if selected & valid:
            result[field["key"]] = sorted(selected & valid)
    return result
