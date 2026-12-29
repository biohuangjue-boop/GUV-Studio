"""Independent project tables for optional motion links and 1→2 candidates."""

import csv

LINKS = "漂移接回.csv"
SPLITS = "疑似分裂.csv"


def _table(root, filename, headers, rows, check):
    path = root / "results" / filename
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            check()
            writer.writerow(row)


def _links(fields):
    for field in fields:
        for link in field.get("motionAudit", {}).get("links", ()):
            yield [
                field["key"],
                link["old"],
                link["fragment"],
                link["target"],
                link["from"],
                link["to"],
                link["gap"],
                link["measurements"],
                link["distancePx"],
                link["residual"],
                link["sizeChange"],
                link["similarity"],
                link["supportBefore"],
                link["supportAfter"],
                {"continuous_rim": "同尺度连续圆边", "fixed_scale": "同尺度端点", "endpoint": "端点局部图像"}[
                    link["method"]
                ],
                ",".join(map(str, link["verifiedFrames"])),
                link.get("rimSupport"),
            ]


def _splits(fields):
    for field in fields:
        report = field.get("splitReview", {})
        for candidate in report.get("candidates", ()):
            gap = candidate["gapFrame"]
            yield [
                field["key"],
                candidate["parent"],
                candidate["first"],
                candidate["second"],
                candidate["reference"],
                candidate["lastSingle"],
                candidate["firstPair"],
                candidate["lastPair"],
                gap,
                candidate["areaRatio"],
                candidate["centroidError"],
                "是" if candidate["ambiguous"] else "否",
                "连续两帧可见膜双峰间隔" if gap is not None else "仅几何候选",
                report.get("note", ""),
                "待核对，二维影像不能确认膜断裂",
            ]


def write(root, fields, check):
    if any("motionAudit" in f for f in fields):
        _table(
            root,
            LINKS,
            [
                "视野编号",
                "前段编号",
                "后段原编号",
                "接回后编号",
                "前段末帧",
                "后段首帧",
                "缺测帧数",
                "后段实测点数",
                "端点距离(px)",
                "运动预测误差(直径倍数)",
                "端点直径相对差",
                "局部图像相关系数(连续圆边取相邻核对帧最低值)",
                "前向支持帧数",
                "反向支持帧数",
                "核对方法",
                "通过原图核对的帧号",
                "连续圆边最小覆盖比例",
            ],
            _links(fields),
            check,
        )
    if any("splitReview" in f for f in fields):
        _table(
            root,
            SPLITS,
            [
                "视野编号",
                "单轮廓参考编号",
                "双轮廓编号A",
                "双轮廓编号B",
                "参考帧",
                "最后单轮廓帧",
                "首次双轮廓帧",
                "连续双轮廓末帧",
                "首次持续膜双峰间隔帧",
                "分开后与分开前投影面积比",
                "面积加权中心偏差(原直径倍数)",
                "编号存疑",
                "图像证据",
                "膜通道说明",
                "结论",
            ],
            _splits(fields),
            check,
        )
