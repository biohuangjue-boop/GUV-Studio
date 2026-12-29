"""Translate display text only. Never translate model values, paths or saved projects."""

import json
import re
from functools import lru_cache

from guvstudio.language import preferred_language, save_language
from guvstudio.project.templates import VIEWER

_active = None


def language():
    global _active
    if _active is None:
        _active = preferred_language()
    return _active


def use_language(value):
    global _active
    save_language(value)
    _active = value


@lru_cache(maxsize=1)
def catalog():
    # The same strict JSON table ships in desktop and offline HTML projects.
    # Read data, never execute a viewer script.
    from guvstudio.desktop.native_words import DESKTOP

    raw = (VIEWER / "ui_words.js").read_text("utf8")
    content = raw.removeprefix("window.GUVWords = ").strip().removesuffix(";")
    return {**json.loads(content), **DESKTOP}


@lru_cache(maxsize=1)
def rules():
    from guvstudio.desktop.native_words import PATTERNS

    return [(re.compile(p), replacement) for p, replacement in PATTERNS]


def tr(text):
    if not isinstance(text, str) or not text or language() != "en":
        return text
    if not re.search(r"[\u3400-\u9fff]", text):
        return text
    return _translate(text)


def _translate(text):
    translated = catalog().get(text)
    if translated is not None:
        return translated
    for regex, template in rules():
        match = regex.fullmatch(text)
        if match:
            return template.format(*[catalog().get(v, v) if v else "" for v in match.groups()])
    if "\n" in text:
        return "\n".join(tr(line) for line in text.split("\n"))
    if " · 预计" in text:
        parameters, scope = text.split(" · 预计", 1)
        return ", ".join(tr(part) for part in parameters.split("、")) + " · " + tr(scope)
    if text.startswith("已同步试跑页 · "):
        title, parameters = text.split(" · ", 1)
        return tr(title) + " · " + ", ".join(tr(part) for part in parameters.split("、"))
    if " · " in text and not re.search(r"[/\\][^ ]", text):
        return " · ".join(tr(part.strip()) for part in text.split(" · "))
    return text
