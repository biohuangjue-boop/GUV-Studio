"""Create a portable archive without touching the source project."""

import json
import os
from itertools import count
from pathlib import Path
from time import monotonic
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from guvstudio.core import models


def _identical(left, right, check):
    try:
        if left.stat().st_size != right.stat().st_size:
            return False
        with left.open("rb") as a, right.open("rb") as b:
            while True:
                check()
                block = a.read(1024**2)
                if block != b.read(1024**2):
                    return False
                if not block:
                    return True
    except OSError:
        return False


def _publish_share(package, target, check):
    """Reuse identical bytes. A changed package must not replace a prior share."""
    for n in count(1):
        check()
        dest = target if n == 1 else target.with_name(f"{target.stem} ({n}).zip")
        if dest.is_symlink() or dest.is_junction():
            continue
        if dest.exists():
            if dest.is_file() and _identical(package, dest, check):
                return dest
            continue
        try:
            if os.name == "nt":
                package.rename(dest)  # Windows never replaces an existing rename target.
            else:
                os.link(package, dest)
        except FileExistsError:
            continue
        return dest


def _asset(z, name, data):
    # Template bytes and annotations have no original mtime. Stable ZIP headers
    # allow repeat exports to be compared byte for byte across different days.
    z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED, compresslevel=5)


def archive(root, progress=lambda *_: None, stopped=lambda: False):
    from uuid import uuid4

    from guvstudio.project.marks import SNAPSHOT_NAME, snapshot
    from guvstudio.project.templates import TEMPLATES, VIEWER, _uses_simple_viewer

    root = Path(root).resolve()
    from guvstudio.records.submission import LINK, project_id

    if any((root / name).exists() for name in ("分析参数.json", "data/study.js", LINK, "index.html")):
        project_id(root)
    target = root.with_name(root.name + ".zip")
    tmp = target.with_suffix("." + uuid4().hex + ".tmp")

    def check():
        if stopped():
            raise models.Cancelled("已取消打包")

    check()
    marks = snapshot(root)
    # A 1.22 project already opened with the current desktop UI should offer
    # the same review controls in its portable copy, without editing the source.
    templates = dict(TEMPLATES) if _uses_simple_viewer(root) else {}
    if (root / "review_marks.js").is_file():
        templates["review_marks.js"] = "review_marks.js"
    replaced = {*templates, SNAPSHOT_NAME}
    from guvstudio.project.files import project_files

    files = [
        (path, size) for path, _, size in project_files(root, check, skip=replaced)
        if "实验记录" not in path.name and path.name.lower() not in ("key.txt", "link.txt")
        and not path.name.lower().endswith((".bak", ".pdf", ".local.json"))
    ]
    unit = 1024 * 1024
    total = max(1, sum(size for _, size in files))
    completed = 0
    last = 0
    try:
        with ZipFile(tmp, "w", ZIP_DEFLATED, compresslevel=5) as z:
            for path, size in files:
                check()
                name = path.relative_to(root.parent).as_posix()
                info = ZipInfo.from_file(path, name)
                info.compress_type = (
                    ZIP_STORED if path.suffix.lower() in (".webp", ".png", ".xlsx", ".jpg") else ZIP_DEFLATED
                )
                if hasattr(info, "compress_level"):
                    info.compress_level = 5
                with path.open("rb") as source, z.open(info, "w", force_zip64=size >= 2**31) as out:
                    while block := source.read(unit):
                        check()
                        out.write(block)
                        completed += len(block)
                        now = monotonic()
                        if now - last >= 0.12:
                            progress(
                                completed, total, f"正在打包 · {completed / unit:.1f} / {total / unit:.1f} MB"
                            )
                            last = now
            for name, source in templates.items():
                check()
                data = (VIEWER / source).read_bytes()
                if name == "review_marks.js" and marks:
                    # An external script can carry validated JSON under file://,
                    # where browsers normally disallow fetch() for local files.
                    data = (
                        "window.GUV_SHARED_REVIEW="
                        + json.dumps(marks, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
                        + ";\n"
                    ).encode("ascii") + data
                _asset(z, root.name + "/" + name, data)
            if marks:
                _asset(
                    z,
                    root.name + "/" + SNAPSHOT_NAME,
                    json.dumps(marks, ensure_ascii=False, indent=2).encode("utf8"),
                )
        check()
        return _publish_share(tmp, target, check)
    finally:
        if tmp.is_file():
            tmp.unlink()
