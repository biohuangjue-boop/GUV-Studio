"""GUV 实验记录的字段定义。

记录用一份字段表（SPEC）描述：路径、中文名、单位、类型和是否必填。字段表同时用于
三处，避免口径分叉：

1. 送给模型的抽取清单（spec_prompt），模型只按路径回填数值；
2. 校验与缺口清单（find_gaps），缺的必填项交给手工输入；
3. 空白记录模板（blank_record），供「先手填再补抽取」的顺序使用。

列表字段用 `groups[].name` 这样的路径表示，写回时落在同名列表里。
"""

import copy
import datetime
import math
import re

SCHEMA_VERSION = 1
GAPS_KEY = "gaps"
LIST_MARK = "[]"

# 每个叶子节点：label 中文名、type 类型、unit 固定单位、required 必填、hint 补充说明。
SPEC = {
    "meta": {
        "label": "记录抬头",
        "fields": {
            "title": {"label": "记录标题", "type": "text", "required": True},
            "date": {
                "label": "实验日期",
                "type": "date",
                "hint": "格式 YYYY-MM-DD。protocol 里只写星期或月日时，结合文件名的 8 位日期判断。",
                "required": True,
            },
            "operator": {"label": "实验人", "type": "string"},
            "purpose": {"label": "实验目的或结论", "type": "text"},
            "source_name": {"label": "来源文件名", "type": "string"},
            "source_url": {"label": "来源链接", "type": "string", "hint": "Benchling 分享链接。"},
            "system_volume_ul": {"label": "单管体系体积", "unit": "µL", "type": "number"},
        },
    },
    "inner_phase": {
        "label": "内相体系（GUV 包封的混合液）",
        "fields": {
            "lipids": {
                "table": {
                    "id": "name", "sections": ("lipid", "lipids", "脂质"),
                    "attributes": ("stock_mg_per_ml",), "measure": "volume_ul",
                    "axes": ("tube", "管号", "sample", "样品"),
                    "columns": {
                        "name": ("lipid", "脂质", "脂质名称"),
                        "volume_ul": ("volume", "用量", "体积"),
                        "stock_mg_per_ml": ("stock", "母液浓度"),
                    },
                },
                "label": "脂质",
                "type": "list",
                "required": True,
                "item": {
                    "fields": {
                        "name": {"label": "脂质名称", "type": "string", "required": True},
                        "layer": {"label": "脂质层", "type": "string",
                                  "hint": "仅在明确指定时记录 inner 或 outer，未区分则留空，不自动复制。"},
                        "stock_mg_per_ml": {
                            "label": "母液浓度",
                            "unit": "mg/mL",
                            "type": "number",
                            "required": True,
                        },
                        "volume_ul": {
                            "label": "脂质配制用量", "unit": "µL", "type": "number", "required": True,
                            "hint": "按脂质配制表对应列原样记录，不是最终内相分配量。重复次数单独备注，不乘除。",
                        },
                        "mol_pct": {"label": "摩尔比例", "unit": "mol%", "type": "number"},
                        "channel": {
                            "label": "对应通道",
                            "type": "string",
                            "hint": "荧光脂质标记的采集通道，例如 Atto655 用于膜区。",
                        },
                        "note": {"label": "备注", "type": "text"},
                    }
                },
            },
            "crowder": {
                "label": "大分子拥挤剂",
                "fields": {
                    "name": {"label": "名称", "type": "string", "hint": "例如 Ficoll70。"},
                    "stock_g_per_l": {"label": "母液浓度", "unit": "g/L", "type": "number"},
                    "volume_ul": {"label": "用量", "unit": "µL", "type": "number"},
                    "final_g_per_l": {"label": "终浓度", "unit": "g/L", "type": "number"},
                },
            },
            "bsa": {
                "label": "BSA 封闭剂",
                "fields": {
                    "stock_g_per_l": {"label": "母液浓度", "unit": "g/L", "type": "number"},
                    "volume_ul": {"label": "用量", "unit": "µL", "type": "number"},
                    "final_g_per_l": {"label": "终浓度", "unit": "g/L", "type": "number"},
                },
            },
            "atp": {
                "label": "能量底物 ATP",
                "fields": {
                    "stock_mm": {"label": "母液浓度", "unit": "mM", "type": "number"},
                    "volume_ul": {"label": "用量", "unit": "µL", "type": "number"},
                    "final_mm": {"label": "终浓度", "unit": "mM", "type": "number", "required": True},
                    "regeneration": {"label": "是否有再生体系", "type": "text"},
                },
            },
            "scaffolds": {
                "table": {
                    "id": "name", "sections": ("dna", "支架", "scaffolds"),
                    "attributes": ("conc_ng_per_ul",), "measure": "volume_ul",
                    "axes": ("tube", "管号", "sample", "样品"),
                    "columns": {
                        "name": ("dna", "支架", "scaffold"), "volume_ul": ("volume", "体积"),
                        "mass_ng": ("mass", "质量"), "amount_fmol": ("amount", "投入量"),
                        "length_bp": ("length", "长度"),
                    },
                },
                "label": "DNA 支架",
                "type": "list",
                "required": True,
                "item": {
                    "fields": {
                        "name": {"label": "支架名称", "type": "string", "required": True},
                        "construct": {
                            "label": "完整构建",
                            "type": "text",
                            "hint": "按原文记录构建体全名。",
                        },
                        "length_bp": {"label": "长度", "unit": "bp", "type": "number"},
                        "amount_fmol": {"label": "投入量", "unit": "fmol", "type": "number"},
                        "mass_ng": {"label": "质量", "unit": "ng", "type": "number"},
                        "conc_ng_per_ul": {"label": "工作液浓度", "unit": "ng/µL", "type": "number"},
                        "volume_ul": {"label": "用量", "unit": "µL", "type": "number"},
                        "final_nM": {"label": "终浓度", "unit": "nM", "type": "number"},
                        "note": {"label": "备注", "type": "text"},
                    }
                },
            },
            "protein": {
                "label": "纯蛋白",
                "fields": {
                    "name": {"label": "蛋白名称", "type": "string", "hint": "按原文保留标签和名称。"},
                    "stock_mg_per_ml": {"label": "母液浓度", "unit": "mg/mL", "type": "number"},
                    "stock_um": {"label": "母液摩尔浓度", "unit": "µM", "type": "number"},
                    "final_um": {"label": "终浓度", "unit": "µM", "type": "number", "required": True},
                    "volume_ul": {"label": "用量", "unit": "µL", "type": "number"},
                    "tag": {"label": "荧光标签", "type": "string", "hint": "例如 mCherry，用于确认通道归属。"},
                },
            },
            "proteins": {
                "label": "其他纯蛋白", "type": "list",
                "item": {"fields": {
                    "name": {"label":"蛋白名称", "type":"string", "required":True},
                    "volume_ul": {"label":"使用量", "type":"number", "unit":"µL"},
                    "stock_um": {"label":"母液浓度", "type":"number", "unit":"µM"},
                    "final_um": {"label":"终浓度", "type":"number", "unit":"µM"},
                }},
            },
            "mix_components": {
                "label": "Mix 原料", "type": "list",
                "item": {"fields": {
                    "name": {"label":"原料名称", "type":"string", "required":True},
                    "volume_ul": {"label":"本批加入量", "type":"number", "unit":"µL"},
                }},
            },
            "mix_tubes": {"label":"本批管数", "type":"number", "hint":"批量记录的管数，不自行均分。"},
            "water_volume_ul": {"label": "补水体积", "unit": "µL", "type": "number"},
            "mix_note": {"label": "Mix 配方原文", "type": "text"},
            "taken_ul": {
                "label": "取作内相的体积",
                "unit": "µL",
                "type": "number",
                "hint": "混合后取多少体积去做 GUV 内相。",
            },
        },
    },
    "membrane": {
        "label": "GUV 制备",
        "fields": {
            "method": {"label": "制备方法", "type": "string", "hint": "水合、电形成或微流控。"},
            "lipid_solvent": {"label": "脂质溶剂原名", "type": "string"},
            "lipid_solvent_ul": {"label": "脂质溶剂体积", "type": "number", "unit": "µL"},
            "mineral_oil_ul": {"label": "矿物油体积", "type": "number", "unit": "µL"},
            "agitation": {"label": "是否振荡", "type": "bool", "hint": "未确认留空，不等同于否。"},
            "dissolution_note": {"label": "溶解顺序与振荡记录", "type": "text"},
            "chip_or_tube": {"label": "载体", "type": "string"},
            "emulsification": {"label":"乳化记录", "type":"text"},
            "centrifugation_rcf_g": {
                "label": "离心力",
                "unit": "g",
                "type": "number",
                "required": True,
                "hint": "protocol 写 600g 时填 600，不是转速。",
            },
            "centrifugation_min": {"label": "离心时间", "unit": "min", "type": "number", "required": True},
            "pellet_handling": {"label": "取样的方式", "type": "text", "hint": "例如取 50 µL GUV 悬液。"},
            "rb_name": {"label": "外液缓冲液名称", "type": "string", "hint": "例如 RB、purefrex2.0。"},
            "rb_volume_ul": {"label": "外液体积", "unit": "µL", "type": "number"},
            "rb_recipe": {"label": "外液缓冲液配方", "type": "text"},
        },
    },
    "incubation": {
        "label": "孵育与观察时机",
        "fields": {
            "temperature_c": {"label": "孵育温度", "unit": "°C", "type": "number", "required": True},
            "duration_min": {"label": "孵育时间", "unit": "min", "type": "number", "required": True},
            "first_observation_min": {
                "label": "首次观察时间",
                "unit": "min",
                "type": "number",
                "hint": "加样后多久开始第一次采图。",
            },
            "note": {"label": "备注", "type": "text"},
        },
    },
    "groups": {
            "table": {
                "id": "name", "sections": ("groups", "分组"),
                "columns": {
                    "name": ("group", "分组", "组名"), "mix_ul": ("mix", "内相混合液"),
                    "water_ul": ("water", "补水"), "bsa_ul": ("bsa",), "atp_ul": ("atp",),
                },
            },
        "label": "分组",
        "type": "list",
        "required": True,
        "item": {
            "fields": {
                "name": {"label": "分组名", "type": "string", "required": True},
                "mix_ul": {"label": "内相混合液用量", "unit": "µL", "type": "number"},
                "bsa_ul": {"label": "BSA 用量", "unit": "µL", "type": "number"},
                "atp_ul": {"label": "ATP 用量", "unit": "µL", "type": "number"},
                "scaffold_name": {"label": "所选支架", "type": "string"},
                "scaffold_ul": {"label": "支架用量", "unit": "µL", "type": "number"},
                "protein_name": {"label":"另加蛋白名称", "type":"string"},
                "protein_ul": {"label":"另加蛋白用量", "type":"number", "unit":"µL"},
                "no_enzyme": {"label": "是否为无酶对照", "type": "bool"},
                "water_ul": {"label": "补水体积", "unit": "µL", "type": "number"},
                "note": {"label": "备注", "type": "text"},
            }
        },
    },
    "imaging": {
        "label": "显微成像",
        "fields": {
            "microscope": {"label": "显微镜", "type": "string"},
            "objective": {"label": "物镜", "type": "string"},
            "size_unit": {
                "label": "尺寸单位",
                "type": "string",
                "required": True,
                "hint": "原文或仪器日志明确写了已标定才填 µm，明确写了未标定才填 px。两者都没写就留空，不要按常规默认。对应 GUV Studio 的 size_unit。",
            },
            "pixel_size_um": {"label": "像素标定", "unit": "µm/px", "type": "number"},
            "channels": {
                "table": {
                    "id": "name", "sections": ("channels", "通道"),
                    "measure": "exposure_ms", "axes": ("exposure", "曝光", "曝光时间"),
                    "columns": {"name": ("channel", "通道", "通道名称"),
                                "exposure_ms": ("exposure", "曝光时间", "曝光")},
                },
                "label": "通道",
                "type": "list",
                "item": {
                    "fields": {
                        "index": {"label": "通道编号", "type": "number", "hint": "从 1 开始，与 CSV 一致。"},
                        "name": {"label": "通道名称", "type": "string"},
                        "fluorophore": {"label": "荧光基团", "type": "string"},
                        "role": {
                            "label": "用途",
                            "type": "string",
                            "hint": "定位、膜标记或内部信号，对应 GUV Studio 的定位通道与主通道。",
                        },
                        "exposure_ms": {"label": "曝光时间", "unit": "ms", "type": "number"},
                        "note": {"label": "备注", "type": "text"},
                    }
                },
            },
            "timepoints": {
                "table": {
                    "id": "label", "sections": ("timepoints", "时间点"),
                    "columns": {"label": ("timepoint", "时间点"), "minutes": ("minutes", "时间")},
                },
                "label": "时间点",
                "type": "list",
                "item": {
                    "fields": {
                        "label": {"label": "时间点名称", "type": "string"},
                        "minutes": {"label": "加样后时间", "unit": "min", "type": "number"},
                    }
                },
            },
            "fields_per_sample": {"label": "视野数", "type": "number"},
            "frames_per_field": {"label": "每视野帧数", "type": "number"},
            "frame_interval_s": {"label": "帧间隔", "unit": "s", "type": "number"},
            "temperature_control": {"label": "温控", "type": "text"},
        },
    },
    "analysis": {
        "label": "分析参数（可与 GUV Studio 项目对接）",
        "fields": {
            "project_name": {"label": "对应项目名", "type": "string"},
            "diameter_min_um": {"label": "入选直径下限", "unit": "µm", "type": "number"},
            "diameter_max_um": {"label": "入选直径上限", "unit": "µm", "type": "number"},
            "clarity": {"label": "清晰单球规则", "type": "string", "hint": "relaxed、standard 或 strict。"},
            "primary_channel": {"label": "主通道", "type": "number"},
            "locator_channel": {"label": "定位通道", "type": "number"},
            "membrane_in_px": {"label": "膜区向内宽度", "unit": "px", "type": "number"},
            "membrane_out_px": {"label": "膜区向外宽度", "unit": "px", "type": "number"},
        },
    },
    "steps": {
        "label": "操作步骤（原文顺序）", "type": "list",
        "item": {"fields": {
            "action": {"label": "操作原文", "type": "text", "required": True},
            "group": {"label": "适用分组", "type": "string"},
            "page": {"label": "原文页码", "type": "number"},
        }},
    },
    "raw_notes": {"label": "未被字段表收纳的原文要点", "type": "text"},
}


def walk_spec(spec=None, prefix=""):
    """按顺序产出 (路径, 节点)。列表内部的路径带 `[]`。"""
    for name, node in (spec or SPEC).items():
        path = f"{prefix}{name}"
        if node.get("type") == "list":
            yield path, node
            for item_path, item_node in walk_spec(node["item"]["fields"], f"{path}{LIST_MARK}."):
                yield item_path, item_node
        elif "fields" in node:
            yield path, node
            yield from walk_spec(node["fields"], f"{path}.")
        else:
            yield path, node


def field_index():
    """叶子和列表节点。中间层（可以整块赋值的）走 container_index。"""
    return {path: node for path, node in walk_spec() if "fields" not in node}


def leaf_index():
    return {path: node for path, node in walk_spec() if "fields" not in node and node.get("type") != "list"}


def container_index():
    """可以整块赋值的中间路径，例如 inner_phase.atp 一次给一个字典。"""
    return {path: node for path, node in walk_spec() if "fields" in node}


def path_in_sections(path, sections):
    """路径是否属于给定的几节。sections 可以给顶层节名，也可以给到具体的父路径。"""
    return any(
        path == head or path.startswith(head + ".") or path.startswith(head + "[") for head in sections
    )


def spec_prompt(sections=None):
    """生成给模型的抽取清单文本。sections 限定只列其中的路径。"""
    wanted = tuple(sections or ())
    lines = []
    for path, node in walk_spec():
        if node.get("type") in ("list",) or "fields" in node:
            continue
        if wanted and not path_in_sections(path, wanted):
            continue
        marks = []
        if node.get("unit"):
            marks.append("单位 " + node["unit"])
        if node.get("required"):
            marks.append("必填")
        if node.get("hint"):
            marks.append(node["hint"])
        line = f"- {path}: {node['label']}"
        if marks:
            line += "（" + "；".join(marks) + "）"
        lines.append(line)
    return "\n".join(lines)


def blank_record():
    """字段表对应的空记录，用于先手填再抽取。"""
    return _blank(SPEC)


def _blank(spec):
    out = {}
    for node in spec.values():
        name = spec_name(spec, node)
        if node.get("type") == "list":
            out[name] = []
        elif "fields" in node:
            out[name] = _blank(node["fields"])
        else:
            out[name] = None
    return out


def spec_name(spec, node):
    for key, value in spec.items():
        if value is node:
            return key
    raise KeyError(node)


def coerce(path, value, node=None):
    """按字段表校正单个取值。返回 (取值, 问题说明)。"""
    node = node or leaf_index().get(path)
    if value is None or value == "":
        return None, None
    if not node:
        return value, f"字段表里没有 {path}"
    kind = node.get("type")
    if kind != "list" and isinstance(value, (list, dict)):
        return None, f"{path} 需要单个值，不能使用数组或对象"
    if path == "imaging.size_unit":
        unit = {"um": "µm", "μm": "µm"}.get(str(value).strip(), str(value).strip())
        return (unit, None) if unit in ("px", "µm") else (None, "尺寸单位请选择 px 或 µm")
    if kind == "bool":
        values = {"是": True, "否": False, "true": True, "false": False, "1": True, "0": False}
        key = str(value).strip().lower()
        return (values[key], None) if key in values else (None, f"{path} 请填写是或否")
    if kind == "number":
        text = str(value).strip()
        match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)\s*(.*)", text)
        unit = node.get("unit", "")
        if match:
            suffix = match[2].replace("μ", "µ").replace("ul", "µL").replace("uL", "µL")
            number = float(match[1])
            if suffix in ("", unit, unit + " 体系") and math.isfinite(number):
                if number < 0 and unit != "°C":
                    return None, f"{path} 不能为负数"
                return number, None
        return None, f"{path} 需要有效数字" + (f"（{unit}）" if unit else "")
    if kind == "date":
        digits = re.sub(r"\D", "", str(value))
        if len(digits) == 8:
            try:
                return datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:])).isoformat(), None
            except ValueError:
                pass
        return None, f"{path} 需要有效日期 YYYY-MM-DD"
    if kind == "list":
        rows = value if isinstance(value, list) else [value]
        fields = node["item"]["fields"]
        cleaned, problems = [], []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = {}
            for key, child in fields.items():
                got, problem = coerce(f"{path}{LIST_MARK}.{key}", row.get(key), child)
                item[key] = got
                if problem:
                    problems.append(problem)
            if any(v not in (None, "") for v in item.values()):
                cleaned.append(item)
        return cleaned, "；".join(problems) or None
    return str(value).strip(), None


def fill(record, values, evidence=None):
    """把模型或人给出的扁平取值写进记录。返回问题清单。"""
    evidence = evidence or {}
    problems = []
    index = field_index()
    containers = container_index()
    for raw_path, raw_value in (values or {}).items():
        path = raw_path.strip().lstrip("$").replace("$.", "")
        node = index.get(path)
        if node is None:
            container = containers.get(path)
            if container is not None and isinstance(raw_value, dict):
                # 模型有时按分组整块返回，例如 inner_phase.atp 给一个字典。
                for key, sub_value in raw_value.items():
                    problems.extend(fill(record, {f"{path}.{key}": sub_value}))
                continue
            problems.append(f"未知的字段路径「{raw_path}」，已忽略")
            continue
        value, problem = coerce(path, raw_value, node)
        if problem:
            problems.append(problem)
        if value is None:
            if raw_value == "":
                _assign(record, path, None)  # 显式传空表示清空这一项
            continue
        _assign(record, path, value)
    return problems


def _assign(record, path, value):
    parts = path.split(".")
    cursor = record
    for depth, part in enumerate(parts):
        last = depth == len(parts) - 1
        if LIST_MARK in part:
            name = part.replace(LIST_MARK, "")
            rows = cursor.get(name)
            if not isinstance(rows, list):
                rows = []
                cursor[name] = rows
            if last:
                # 列表整体赋值，例如 groups 直接给了一个数组。
                if isinstance(value, list):
                    cursor[name] = value
                    return
                if not rows:
                    rows.append({})
                cursor = rows[-1]
                continue
            if not rows:
                rows.append({})
            cursor = rows[-1]
            continue
        if last:
            cursor[part] = value
            return
        if not isinstance(cursor.get(part), dict):
            cursor[part] = {}
        cursor = cursor[part]


def find_gaps(record, exemptions=()):
    """列出必填但还没有取值的字段。"""
    gaps = []
    for path, node in walk_spec():
        if not node.get("required") or path in exemptions:
            continue
        if node.get("type") == "list":
            if not _get(record, path):
                gaps.append(dict(path=path, label=node["label"], hint="至少添加一行"))
            continue
        owner, field = path.rsplit(".", 1)
        in_list = LIST_MARK in owner
        base = owner.replace(LIST_MARK, "")
        if in_list:
            rows = _get(record, base) or []
            if not rows:
                continue
            missing = [i for i, row in enumerate(rows) if _empty(row.get(field) if isinstance(row, dict) else None)]
            if missing:
                gaps.append(
                    {
                        "path": f"{owner}.{field}",
                        "label": node["label"],
                        "unit": node.get("unit"),
                        "rows": missing,
                        "hint": node.get("hint"),
                    }
                )
            continue
        top = _get(record, owner)
        if isinstance(top, list):
            continue
        if _empty(_get(record, path)):
            gaps.append(
                {"path": path, "label": node["label"], "unit": node.get("unit"), "hint": node.get("hint")}
            )
    return gaps


def list_gaps(record):
    return find_gaps(record.get("record") or {}, record.get("not_applicable", {}))


def _empty(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _get(record, path):
    cursor = record
    for part in path.split("."):
        if LIST_MARK in part:
            cursor = cursor.get(part.replace(LIST_MARK, "")) if isinstance(cursor, dict) else None
            if isinstance(cursor, list) and cursor:
                cursor = cursor[-1]
            continue
        if isinstance(cursor, list):
            cursor = cursor[-1] if cursor else None
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(part)
        if cursor is None:
            return None
    return cursor


def new_document(record=None, source=None):
    record = copy.deepcopy(record or blank_record())
    return {
        "schema_version": SCHEMA_VERSION,
        "record": record,
        "sources": {},
        GAPS_KEY: [],
        "origin": {"file": (source or {}).get("file"), "pages": (source or {}).get("pages")},
    }
