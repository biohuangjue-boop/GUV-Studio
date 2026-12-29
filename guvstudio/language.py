"""One local, non-project preference. This module is also used by the loopback server."""

import os
import uuid
from pathlib import Path

from guvstudio.project.registry import local_folder


def preference_file() -> Path:
    return local_folder("preferences") / "language.txt"


def preferred_language() -> str:
    try:
        return "en" if preference_file().read_text("ascii").strip() == "en" else "zh"
    except (OSError, UnicodeError):
        return "zh"


def page_language() -> bytes:
    """Prefix the bundled page script without exposing a path or any user record."""
    return b'window.GUVLanguageDefault="' + preferred_language().encode("ascii") + b'";\n'


def save_language(language: str) -> None:
    if language not in ("zh", "en"):
        raise ValueError("Unsupported interface language")
    path = preference_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        pending.write_text(language, encoding="ascii")
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
