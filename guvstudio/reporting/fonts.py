"""Choose a system font with Chinese glyphs for exported figures."""

import sys
from pathlib import Path

from matplotlib import font_manager


def report_fonts():
    if sys.platform == "darwin":
        path = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
    else:
        path = Path("C:/Windows/Fonts/msyh.ttc")
    if path.is_file():
        font_manager.fontManager.addfont(path)
        return [font_manager.FontProperties(fname=path).get_name(), "DejaVu Sans"]
    return ["sans-serif"]
