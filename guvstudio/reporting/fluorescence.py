"""Shared fluorescence names and column order for the different CSV exporters."""

import math
from statistics import median

from guvstudio.measurement import region_signal
from guvstudio.measurement.validity import region_valid

CORE_RAW = "固定核心平均荧光（原始）"
CORE_NET = "固定核心平均荧光（扣背景）"
CORE_MEDIAN = "固定核心荧光中位数"
CORE_STATUS = ["固定核心达到编码上限(%)", "固定核心像素数", "固定核心定量状态"]
CORE_HEADERS = [CORE_RAW, CORE_MEDIAN, "背景P20", CORE_NET]
CORE_RATIO = "固定核心F/F₀"
CORE_MAIN_MEDIAN = "主通道" + CORE_RAW + "的中位数"
# Each region stores the raw and background-corrected mean, count, saturation and status.
ZONE_OFFSETS = (0, 5, 10)
REGION_MEANS = [i + j for i in ZONE_OFFSETS for j in (0, 1)]
REGION_MEDIAN_HEADERS = [
    region_signal.HEADERS[i] + suffix for i in REGION_MEANS for suffix in ("有效数", "的中位数")
]


def region_medians(readings):
    """Use a separate denominator per zone and reading. Keep valid zeroes."""
    result = []
    for index in REGION_MEANS:
        values = [
            row[index]
            for row in readings
            if region_valid(row, index // 5 * 5)
            and isinstance(row[index], (int, float))
            and math.isfinite(row[index])
        ]
        result.extend((len(values), median(values) if values else None))
    return result
