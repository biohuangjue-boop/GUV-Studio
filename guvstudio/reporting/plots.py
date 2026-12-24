import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import SymLogNorm

from guvstudio.reporting import fluorescence as fluor
from guvstudio.reporting.fonts import report_fonts
from guvstudio.reporting.plot_lock import serialize_plots


def vectors(field, column):
    series = {key: np.full(len(field["frames"]), np.nan) for key in field["cohort"]}
    for t, frame in enumerate(field["frames"]):
        for obj in frame["objects"]:
            if obj[column] is not None:
                series[obj[0]][t] = obj[column]
    return np.array(list(series.values())).reshape(-1, len(field["frames"]))


def x_axis(field):
    frames = field["frames"]
    if all(frame["minute"] is not None for frame in frames):
        minutes = np.array([f["minute"] for f in frames])
        if minutes[-1] < 2:
            return minutes * 60, "相对时间（秒）"
        if minutes[-1] < 60:
            return minutes, "相对时间（分钟）"
        return minutes / 60, "相对时间（小时）"
    return np.array([f["sourceFrame"] for f in frames]), original_frame_label(field)


def original_frame_label(field):
    return "CZI 原始帧" if field.get("format", "CZI") == "CZI" else "原始帧"


def panel(out, fields, column, title, y_label, filename):
    per_page = 15
    pages = []
    for offset in range(0, len(fields), per_page):
        page = fields[offset : offset + per_page]
        columns = min(3, len(page))
        rows = math.ceil(len(page) / columns)
        fig, axs = plt.subplots(
            rows,
            columns,
            squeeze=False,
            sharey=True,
            figsize=(4.4 * columns, 2.8 * rows + 0.4),
            layout="constrained",
        )
        fig.suptitle(title, ha="left", x=0.035, fontweight="bold")
        for ax, field in zip(axs.flat, page):
            a = vectors(field, column)
            x, unit = x_axis(field)
            med = [np.nanmedian(v) if np.any(np.isfinite(v)) else np.nan for v in a.T]
            ax.plot(x, med, "o-" if len(x) < 5 else "-", lw=2, color="#087d86", markersize=4)
            ax.set_ylim(bottom=0)
            channel = f" · {field['egfpLabel']}" if column == 5 else ""
            ax.set_title(f"{field['file']} / {field['label']}{channel}", loc="left", fontsize=10)
            ax.set_xlabel(unit, fontsize=8)
            ax.grid(axis="y", color="#dce6e9", lw=0.55)
        for ax in list(axs.flat)[len(page) :]:
            ax.set_visible(False)
        fig.supylabel(y_label, fontsize=10)
        caption = title if len(fields) <= per_page else f"{title} · {offset // per_page + 1}"
        path = f"{filename}{'-' + str(offset // per_page + 1) if len(fields) > per_page else ''}.png"
        fig.savefig(out / path, dpi=155, facecolor="white")
        plt.close(fig)
        pages.append([caption, path])
    return pages


def heatmap(out, fields, unit, suffix):
    arrays = [vectors(f, 5) for f in fields]
    valid = [a[np.isfinite(a)] for a in arrays]
    if not any(v.size for v in valid):
        return []
    high = max(float(v.max()) for v in valid if v.size)
    norm = SymLogNorm(linthresh=1, vmin=0, vmax=max(1, high))
    cmap = plt.get_cmap("viridis").copy()
    cmap.set_bad("#d4d7dc")
    results = []
    for offset in range(0, len(fields), 15):
        page = fields[offset : offset + 15]
        columns = min(5, len(page))
        rows = math.ceil(len(page) / columns)
        fig, axs = plt.subplots(
            rows, columns, squeeze=False, figsize=(3.2 * columns + 1, 2.6 * rows + 0.5), layout="constrained"
        )
        cohort_name = "各编号" if fields[0].get("cohortMode") == "all_frames" else "固定队列"
        title = f"{cohort_name}的逐球主通道固定核心平均荧光（原始，{unit}）"
        fig.suptitle(title, ha="left", x=0.035, fontweight="bold")
        for ax, field, matrix in zip(axs.flat, page, arrays[offset:]):
            if matrix.shape[0]:
                ax.imshow(
                    np.ma.masked_invalid(matrix), aspect="auto", interpolation="nearest", cmap=cmap, norm=norm
                )
                ax.set_ylabel("固定 GUV 编号", fontsize=8)
                ax.set_xticks(np.unique([0, len(field["frames"]) // 2, len(field["frames"]) - 1]))
                ax.set_xticklabels([field["frames"][round(v)]["sourceFrame"] for v in ax.get_xticks()])
                ax.set_yticks(np.unique([0, matrix.shape[0] - 1]))
                ax.set_yticklabels([str(round(v) + 1) for v in ax.get_yticks()])
                ax.set_xlabel(original_frame_label(field), fontsize=8)
            else:
                ax.text(0.5, 0.5, "无固定轨迹", ha="center", transform=ax.transAxes)
                ax.set_xticks([])
                ax.set_yticks([])
            ax.set_title(
                f"{field['file']} / {field['label']} · {field['egfpLabel']}", loc="left", fontsize=10
            )
        for ax in list(axs.flat)[len(page) :]:
            ax.set_visible(False)
        bar = matplotlib.cm.ScalarMappable(norm=norm, cmap=cmap)
        fig.colorbar(bar, ax=list(axs.flat)[: len(page)], fraction=0.03, label=f"{unit}（近零线性）")
        name = f"主通道逐球热图{suffix}{'-' + str(offset // 15 + 1) if len(fields) > 15 else ''}.png"
        fig.savefig(out / name, dpi=155, facecolor="white")
        plt.close(fig)
        results.append([title, name])
    return results


def count_plots(fields, out):
    pages = []
    for i, field in enumerate(fields):
        if field.get("cohortMode") != "all_frames":
            continue
        counts = field["openFrameCounts"]
        x, unit = x_axis(field)
        fig, ax = plt.subplots(figsize=(8, 3.8), layout="constrained")
        title = f"{field['file']} / {field['label']} · 逐帧全场计数"
        ax.plot(x, [r["observed"] for r in counts], "o-", markersize=3, color="#087d86", label="本帧实测总数")
        ax.plot(
            x, [r["provisional"] for r in counts], "s--", markersize=3, color="#a45b16", label="其中身份待定"
        )
        ax.set(title=title, xlabel=unit, ylabel="GUV 数量", ylim=(0, None))
        ax.legend()
        ax.grid(axis="y", color="#dce6e9")
        name = f"逐帧全场计数_{field['key']}.png"
        fig.savefig(out / name, dpi=150)
        plt.close(fig)
        pages.append([title, name])
    return pages


@serialize_plots
def plot_clear_selection(out, field, rows):
    x = [int(row["原始帧"]) for row in rows]
    fig, axes = plt.subplots(3, 1, figsize=(8.2, 7.5), sharex=True, constrained_layout=True)

    def line(axis, key, label, color):
        y = [float(row[key]) if row[key] else np.nan for row in rows]
        axis.plot(x, y, "o-" if len(rows) < 14 else "-", lw=1.7, ms=4, label=label, color=color)
        return any(np.isfinite(y))

    for key, color in [("大小入围数", "#637282"), ("严格合格数", "#007967"), ("形态排除数", "#b2612e")]:
        line(axes[0], key, key, color)
    axes[0].set_ylabel("观测数")
    axes[0].legend(loc="best", ncol=3, fontsize=9)
    for ax, key, label in [
        (axes[1], "正式面积中位数", f"截面积中位数 ({field['spatialUnit']}²)"),
        (
            axes[2],
            fluor.CORE_MAIN_MEDIAN
            if not rows or fluor.CORE_MAIN_MEDIAN in rows[0]
            else "主通道原始均值的中位数",
            f"{field['egfpLabel']} 固定核心平均荧光\n原始值的中位数({field['signalUnit']})",
        ),
    ]:
        if not line(ax, key, label, "#007967"):
            ax.text(0.5, 0.5, "无合格读数", ha="center", va="center", transform=ax.transAxes)
        ax.set_ylabel(label)
    for ax in axes:
        ax.grid(axis="y", lw=0.55, alpha=0.4)
    axes[0].set_ylim(bottom=0)
    axes[-1].set_xlabel("原始帧")
    axes[0].set_title(f"{field['key']} · {field['label']} · 只统计清晰近圆的单球", loc="left")
    name = f"清晰单球逐帧统计_{field['key']}.png"
    try:
        fig.savefig(out / name, dpi=145)
    finally:
        plt.close(fig)
    return name


@serialize_plots
def plot_figures(fields, out):
    plt.rcParams["font.family"] = report_fonts()
    plt.rcParams.update({"axes.unicode_minus": False, "axes.spines.top": False, "axes.spines.right": False})
    signals = {}
    sizes = {}
    for field in fields:
        signals.setdefault(field.get("signalUnit", "ADU"), []).append(field)
        sizes.setdefault(field.get("spatialUnit", "µm"), []).append(field)
    figures = count_plots(fields, out)
    for index, (unit, group) in enumerate(signals.items(), 1):
        suffix = f"_单位{index}" if len(signals) > 1 else ""
        figures += panel(
            out,
            group,
            5,
            f"GUV 主通道固定核心平均荧光（原始，{unit}）",
            f"已测样本中位数（{unit}）",
            f"主通道绝对强度{suffix}",
        )
        figures += heatmap(out, group, unit, suffix)
    for unit, group in sizes.items():
        suffix = f"_{unit}" if len(sizes) > 1 else ""
        population = "当帧实测" if group[0].get("cohortMode") == "all_frames" else "固定样本"
        figures += panel(
            out, group, 4, f"GUV 等效直径（{unit}）", f"{population}中位数（{unit}）", f"GUV等效直径{suffix}"
        )
    return figures
