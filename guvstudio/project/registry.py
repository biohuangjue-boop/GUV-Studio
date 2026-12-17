"""Only keep raw paths on the computer that created the project."""

import hashlib
import json
import os
import sys
import uuid
from dataclasses import asdict
from pathlib import Path


def local_folder(name):
    base = Path.home()
    if sys.platform == "darwin":
        base = base / "Library" / "Application Support"
    return Path(os.environ.get("LOCALAPPDATA") or base) / "GUV Studio" / name


def _local_record(project_name):
    directory = local_folder("复核来源")
    return directory / (hashlib.sha256(project_name.encode("utf8")).hexdigest() + ".json")


def remember_sources(project_name, sources):
    """Paths stay on the acquisition computer. Portable results contain source basenames."""
    file = _local_record(project_name)
    temp = file.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps([asdict(s) for s in sources], ensure_ascii=False), "utf8")
        temp.replace(file)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
