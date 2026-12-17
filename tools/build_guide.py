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
    "where",
    "install",
    "start",
    "example",
    "resume",
    "review",
    "time",
    "tune",
    "outline",
    "signal",
    "files",
    "memory",
    "connect",
)
AI_IDS = ("assistant", "access", "read", "meaning", "compute")


def inline(text):
    """Only fixed formatting in our authored text. Never load HTML from a project."""
    parts = re.split(r"(`[^`]+`|https://[a-zA-Z0-9./_-]+)", text)
    for i, token in enumerate(parts):
        safe = escape(token)
        if token.startswith("`"):
            safe = "<code>" + safe[1:-1] + "</code>"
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
    for key, title, body in [*chapters(raw, USER_IDS), *chapters(ai, AI_IDS)]:
        if key in ("where", "assistant"):
            nav.append("<strong>" + ("软件操作" if key == "where" else "给 AI 使用") + "</strong>")
        nav.append(f'<a href="#{key}">{escape(title)}</a>')
        if key == "assistant":
            body = '<div id="prompt">' + body + '</div><span id="copied" role="status"></span>'
        articles.append(
            f'<section id="{key}" tabindex="-1"><h2>{escape(title)}</h2>\n'
            f"{body}\n{buttons.get(key, '')}</section>"
        )
    return (
        template.replace("@@VERSION@@", __version__)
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
