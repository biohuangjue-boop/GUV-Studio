"""Bounded offline reader for large projects. Never change the canonical study.js."""

import base64
import re
import zlib
from pathlib import Path

from guvstudio.review.study_stream import seek_json

# Keep the usual deferred script on small projects. A single JS literal can
# crash a renderer before any application error handler runs on larger ones.
LIMIT = 384 * 1024**2
PART_BYTES = 3 * 1024**2
PART_DIR = "data/offline"
AUXILIARY = ("GUV预览.html", "参数与追踪复核.html", "数据简表.html", "筛选后导出.html")
_PART = PART_DIR + "/{:06d}.js"
_SCRIPT = re.compile(rb'(<script\s+(?:defer\s+)?)src=(?="[\w./-]+\.js"(?:\s+defer)?>)')
_STUDY = re.compile(rb'<script (?:defer )?src="data/study\.js"(?: defer)?></script>')


def build_parts(study, emit, check):
    """Send independently loadable pieces of one checksummed stream to disk or ZIP."""
    if not study.is_file() or study.stat().st_size < LIMIT:
        return None
    pending = bytearray()
    parts = 0

    def output(data):
        nonlocal parts
        check()
        # A script is the portable transport under file://. Only ASCII base64
        # goes inside the literal. The decoded project is strictly JSON.
        emit(_PART.format(parts), b'window.GUV_OFFLINE_PART="' + base64.b64encode(data) + b'";\n')
        parts += 1

    with study.open("rb") as source:
        remaining = size = seek_json(source)
        compressor = zlib.compressobj(level=1, wbits=31)
        while remaining:
            check()
            chunk = source.read(min(1024**2, remaining))
            if not chunk:
                raise OSError("项目数据读取中断。")
            remaining -= len(chunk)
            pending.extend(compressor.compress(chunk))
            if not remaining:
                pending.extend(compressor.flush())
            while len(pending) >= PART_BYTES:
                output(pending[:PART_BYTES])
                del pending[:PART_BYTES]
    if pending:
        output(pending)
    return size, parts


def offline_html(html, info):
    if not info:
        return html
    size, parts = info
    return _wrap_page(html, f"startOfflineStudy({size},{parts});".encode("ascii"))


def desktop_auxiliary(html, root):
    """Large tables opened through the app can stream the original, even for older projects."""
    study = root / "data/study.js"
    if study.is_file() and study.stat().st_size >= LIMIT:
        return _wrap_page(html, b'startStudyPage(() => fetch("review-api/study", {cache:"no-store"}));')
    return html


def _wrap_page(html, run):
    """Wrap only the app's own templates. Inline the same parser used by the desktop server."""
    match = _STUDY.search(html)
    if not match:
        return html
    from guvstudio.project.templates import VIEWER

    module = (VIEWER / "study_stream.js").read_bytes()
    if b"</script" in module.lower():
        raise ValueError("离线读取组件格式异常。")
    bootstrap = (
        b'<script type="module" id="offline-study">\n'
        + module
        + b"\n" + run + b"\n"
        + b"</script>"
    )
    # The local reader loads all dependencies in their original order, after
    # decompression. The full project must never be requested as JS as well.
    return html[: match.start()] + bootstrap + _SCRIPT.sub(rb"\1data-guv-src=", html[match.end() :])


def prepare_offline(root, check):
    """Run only in a newly staged result, before it is made visible."""
    root = Path(root)
    study = root / "data/study.js"

    def emit(name, data):
        dest = root / name
        dest.parent.mkdir(exist_ok=True)
        with dest.open("xb") as f:
            f.write(data)

    info = build_parts(study, emit, check)
    if info:
        for name in ("单球原图与轨迹.html", "index.html", *AUXILIARY):
            check()
            page = root / name
            if not page.is_file():
                continue
            raw = page.read_bytes()
            updated = offline_html(raw, info)
            if raw != updated:
                page.write_bytes(updated)
    return info
