"""Build one self-contained, offline guide from the two bundled Markdown files."""

import argparse
import base64
import re
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEWER = ROOT / "viewer"
GUIDE = VIEWER / "使用说明.html"
USER_IDS = (
    "workflow",
    "practice",
    "start",
    "scale",
    "outline",
    "review",
    "changes",
    "time",
    "example",
    "tune",
    "signal",
    "acquisition",
    "events",
    "sheets",
    "files",
    "resume",
    "memory",
    "install",
    "where",
    "connect",
)
AI_IDS = ("assistant", "access", "read", "meaning", "compute")


GROUPS = {
    "workflow": "开始分析",
    "review": "复核与筛选",
    "sheets": "统计与分享",
    "memory": "设置与帮助",
    "connect": "AI 助手",
}
SHORT = {
    "workflow": "操作总览",
    "start": "导入和运行",
    "scale": "标定与尺寸单位",
    "outline": "找球与疑似黏连",
    "review": "查编号和改名单",
    "changes": "改参数要重算吗",
    "time": "时间范围和入组帧",
    "example": "示例 · 第 10 帧入组",
    "tune": "接回和质量优选",
    "signal": "单球荧光与膜区",
    "acquisition": "曝光与成像条件",
    "events": "漂移、分裂与尺寸事件",
    "sheets": "自定义简表",
    "files": "正式统计和文件",
    "resume": "继续分析与分享",
    "memory": "多项目与进程",
    "where": "下载离线说明书",
    "connect": "如何连接助手",
    "access": "检查权限",
    "read": "只读查询",
    "meaning": "解读数据",
    "compute": "授权计算",
}
RELATED = {
    "start": ("scale", "outline", "review"),
    "practice": ("start", "time", "signal"),
    "scale": ("start", "acquisition", "files"),
    "outline": ("review", "changes", "tune"),
    "review": ("time", "tune", "changes"),
    "changes": ("review", "signal", "files"),
    "time": ("example", "review", "changes"),
    "example": ("practice", "tune", "sheets"),
    "tune": ("changes", "time", "files"),
    "signal": ("acquisition", "sheets", "events"),
    "acquisition": ("scale", "signal", "files"),
    "events": ("time", "signal", "changes"),
    "sheets": ("files", "resume"),
    "files": ("sheets", "acquisition", "resume"),
    "resume": ("files", "review"),
    "memory": ("start", "resume"),
    "install": ("start", "where"),
    "where": ("practice", "connect"),
    "connect": ("assistant", "access"),
    "assistant": ("access", "read"),
    "access": ("read", "compute"),
    "read": ("meaning", "compute"),
    "meaning": ("signal", "acquisition"),
    "compute": ("access", "review"),
}


def inline(text):
    # Escape first. Only our internal anchors and explicit HTTPS links are interactive.
    pattern = r"(\x60[^\x60]+\x60|\*\*[^*]+\*\*|\[[^\]]+\]\((?:#[a-z]+|https://[a-zA-Z0-9./_-]+)\)|https://[a-zA-Z0-9./_-]+)"
    parts = re.split(pattern, text)
    for i, token in enumerate(parts):
        safe = escape(token)
        if token.startswith("\x60"):
            safe = "<code>" + safe[1:-1] + "</code>"
        elif token.startswith("**"):
            safe = "<strong>" + safe[2:-2] + "</strong>"
        elif token.startswith("[") and "](" in token and i % 2:
            label, url = safe[1:-1].split("](", 1)
            extra = "" if url.startswith("#") else ' target="_blank" rel="noopener noreferrer"'
            safe = f'<a href="{url}"{extra}>{label}</a>'
        elif token.startswith("https://"):
            safe = f'<a href="{safe}" target="_blank" rel="noopener noreferrer">{safe}</a>'
        parts[i] = safe
    return "".join(parts)


def content(lines):
    # Small subset in the two source guides, so no external Markdown runtime is needed.
    mode = ""
    code = []
    out = []
    for line in [*lines, ""]:
        if line.startswith("```"):
            if mode == "code":
                out.append("<pre><code>" + escape("\n".join(code)) + "</code></pre>")
                mode, code = "", []
            else:
                assert not mode
                mode = "code"
            continue
        if mode == "code":
            code.append(line)
            continue
        if line.startswith("### "):
            assert not mode
            out.append(f"<h3>{inline(line[4:])}</h3>")
            continue
        if line.startswith("|"):
            if re.fullmatch(r"[| :\-]+", line):
                continue
            kind = "td" if mode == "table" else "th"
            if not mode:
                out.append('<div class="sheet"><table>')
                mode = "table"
            out.append(
                "<tr>"
                + "".join(f"<{kind}>{inline(c.strip())}</{kind}>" for c in line.strip("|").split("|"))
                + "</tr>"
            )
            continue
        if not line.strip():
            if mode:
                out.append("</table></div>" if mode == "table" else f"</{mode}>")
            mode = ""
            continue
        match = re.match(r"^(-|[0-9]+\.) (.*)$", line)
        if match:
            tag = "ul" if match[1] == "-" else "ol"
            if mode != tag:
                assert not mode
                out.append(f"<{tag}>")
                mode = tag
            out.append(f"<li>{inline(match[2])}</li>")
        else:
            assert not mode, line
            out.append(f"<p>{inline(line)}</p>")
    if mode:
        raise ValueError("Unclosed guide block")
    return "\n".join(out)


def chapters(raw, ids):
    title, *sections = raw.strip().split("\n## ")
    if len(sections) != len(ids):
        raise ValueError(f"Update the section links for {title.strip()}")
    for key, section in zip(ids, sections, strict=True):
        heading, *lines = section.splitlines()
        yield key, heading, content(lines)


def render():
    raw = (VIEWER / "阅读说明.md").read_text("utf8")
    ai = (VIEWER / "给AI的说明.md").read_text("utf8")
    from guvstudio import __version__

    if not all(doc.startswith(f"# GUV Studio {__version__} ") for doc in (raw, ai)):
        raise ValueError("Update both guide version headings.")
    template = (ROOT / "tools/guide_shell.html").read_text("utf8")
    buttons = {}
    for key, title, doc in (("assistant", "给AI的说明", ai), ("where", "阅读说明", raw)):
        download = base64.b64encode(doc.encode("utf8")).decode("ascii")
        label = "保存 AI 说明" if key == "assistant" else "下载文字版"
        action = '<button id="copy" type="button">复制给 AI</button>' if key == "assistant" else ""
        buttons[key] = (
            '<div class="actions">'
            + action
            + f'<a class="secondary" download="{title}.md" href="data:text/markdown;charset=utf-8;base64,{download}">'
            f"{label} ↓</a></div>"
        )
    articles, nav = [], []
    entries = [*chapters(raw, USER_IDS), *chapters(ai, AI_IDS)]
    labels = {k: escape(SHORT.get(k, title)) for k, title, _ in entries}
    for key, title, body in entries:
        if key in GROUPS:
            group = GROUPS[key]
            nav.append(f"<strong>{group}</strong>")
        nav.append(f'<a href="#{key}">{labels[key]}</a>')
        if key in ("workflow", "practice", "scale", "signal"):
            widget = (ROOT / f"tools/guide_{key}.html").read_text("utf8")
            if key == "scale":
                body = body.replace("<h3>自动标定的范围", widget + "<h3>自动标定的范围")
            elif key == "signal":
                body = body.replace('<div class="sheet">', widget + '<div class="sheet">', 1)
            else:
                body = widget if key == "workflow" else widget + body
        if key == "assistant":
            body = '<div id="prompt">' + body + '</div><span id="copied" role="status"></span>'
        related = "".join(f'<a href="#{k}">{labels[k]} ↗</a>' for k in RELATED.get(key, ()))
        if related:
            related = '<div class="related"><span>接下来</span>' + related + "</div>"
        articles.append(
            f'<section id="{key}" tabindex="-1" data-group="{group}"><h2>{escape(title)}</h2>\n'
            f"{body}\n{buttons.get(key, '')}{related}</section>"
        )
    return (
        template.replace("@@VERSION@@", __version__)
        .replace("@@LESSON_STYLE@@", (ROOT / "tools/guide_lesson.css").read_text("utf8"))
        .replace("@@LESSON_SCRIPT@@", (ROOT / "tools/guide_lesson.js").read_text("utf8"))
        .replace("@@GUIDE_SCRIPT@@", (ROOT / "tools/guide_navigation.js").read_text("utf8"))
        .replace("@@NAV@@", "\n".join(nav))
        .replace("@@SECTIONS@@", "\n".join(articles))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    page = render()
    if args.check:
        if GUIDE.read_bytes() != page.encode("utf8"):
            raise SystemExit("Offline guide changed. Run python -m tools.build_guide")
    else:
        GUIDE.write_text(page, "utf8", newline="\n")


if __name__ == "__main__":
    main()
