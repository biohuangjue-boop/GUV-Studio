"""实验记录转化：把 Benchling 等 protocol 导出件转成可入库的实验记录 JSON。"""

from guvstudio.records.schema import GAPS_KEY, SCHEMA_VERSION, blank_record, spec_prompt, walk_spec

__all__ = [
    "GAPS_KEY",
    "SCHEMA_VERSION",
    "blank_record",
    "convert_pdf",
    "spec_prompt",
    "walk_spec",
]


def convert_pdf(pdf, model=None, text=None, timeout=40):
    """延迟导入 convert，避免只在读记录时也要联网依赖。"""
    from guvstudio.records.convert import convert_pdf as run

    return run(pdf, model=model, text=text, timeout=timeout)
