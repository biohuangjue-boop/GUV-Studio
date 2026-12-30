"""读取 protocol 导出的 PDF 文本。未读到文字时转为手填。"""

import shutil
import subprocess
from pathlib import Path


def text_from_pypdf(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception:
        return None
    body = "\f".join(pages)
    return (body, len(pages)) if body.strip() else None


def text_from_poppler(path):
    tool = shutil.which("pdftotext")
    if not tool:
        return None
    try:
        result = subprocess.run(
            [tool, "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    body = result.stdout.decode("utf-8", "replace").rstrip("\f\n ")
    if not body:
        return None
    pages = body.count(chr(12)) + 1
    return body, pages


def extract_text(pdf):
    """返回 (文本, 页数)。两条路都失败时返回 (None, None)，由调用方提示手填。"""
    path = Path(pdf).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"找不到 PDF：{path}")
    return text_from_poppler(path) or text_from_pypdf(path) or (None, None)


def read_bytes(pdf):
    return Path(pdf).expanduser().read_bytes()


def page_markers(text):
    """把 PDF 的分页符换成可读的页码标记，方便回填证据出处。"""
    parts = text.split(chr(12))
    if len(parts) < 2:
        return text
    return "\n".join(f"【第 {i} 页】\n{part}" for i, part in enumerate(parts, 1))
