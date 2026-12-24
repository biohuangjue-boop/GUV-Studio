"""Serve the offline study as JSON without compiling a large JavaScript literal."""

import os
import re

# Both historical and current projects use this envelope. Only inspect bounded
# windows, even for multi-GB studies on a network share. The browser parses JSON.
_START = re.compile(rb"(?:\xef\xbb\xbf)?\s*window\.GUV_STUDY\s*=\s*(?=\{)")
_END = re.compile(rb"\}\s*;?\s*\Z")
_SCRIPT = re.compile(rb'(<script\s+(?:defer\s+)?)src=(?="[\w./-]+\.js"(?:\s+defer)?>)')


def desktop_html(html):
    """Only the bundled desktop entry uses the asynchronous loader."""
    marker = b'<script src="data/study.js" defer>'
    at = html.index(marker)
    return html[:at] + _SCRIPT.sub(rb"\1data-guv-src=", html[at:])


def seek_json(stream):
    """Position at the first JSON byte and return the exact byte count."""
    size = os.fstat(stream.fileno()).st_size
    start = _START.match(stream.read(4096))
    offset = max(0, size - 4096)
    stream.seek(offset)
    end = _END.search(stream.read(4096))
    if not start or not end or offset + end.start() <= start.end():
        raise ValueError("项目数据不完整或格式无法识别")
    stream.seek(start.end())
    return offset + end.start() + 1 - start.end()


def copy_json(stream, out, remaining):
    """Do not send the JS suffix or read a replacement file on a retry."""
    while remaining:
        part = stream.read(min(remaining, 256 * 1024))
        if not part:
            raise OSError("项目读取中断")
        out.write(part)
        remaining -= len(part)
