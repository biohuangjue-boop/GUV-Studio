"""One traversal for independent project copies and portable ZIP archives."""

import shutil
import stat
from pathlib import Path

from guvstudio.project.marks import SNAPSHOT_NAME, snapshot
from guvstudio.project.templates import TEMPLATES, install_current_templates


def project_files(root, check, *, skip=()):
    """Yield original files only, with stable ordering and no external link targets."""
    root = Path(root).resolve(strict=True)
    skipped = {Path(name).as_posix().casefold() for name in skip}
    skipped.add(".experiment-history")

    def visit(folder):
        check()
        for path in sorted(folder.iterdir()):
            check()
            rel = path.relative_to(root).as_posix()
            if rel.casefold() in skipped:
                continue
            attributes = path.lstat()
            if stat.S_ISLNK(attributes.st_mode) or path.is_junction():
                raise ValueError(f"项目内的链接可能指向其他目录，请使用包含实际文件的项目。\n{rel}")
            if stat.S_ISDIR(attributes.st_mode):
                if not path.name.endswith(".running") and path.name not in {"__pycache__", ".git"}:
                    yield from visit(path)
            elif stat.S_ISREG(attributes.st_mode):
                yield path, rel, attributes.st_size

    yield from visit(root)


def copy_project(root, destination, check, *, skip=()):
    """Copy independently. No shared mutable files between review versions."""
    destination = Path(destination)
    if destination.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("请在源项目目录之外保存新版本。")
    for source, rel, size in project_files(root, check, skip=skip):
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if size <= 8 * 1024**2:
            shutil.copy2(source, target)
        else:
            # Keep cancellation responsive even for multi-GB candidate databases.
            with source.open("rb") as src, target.open("xb") as dest:
                while chunk := src.read(4 * 1024**2):
                    check()
                    dest.write(chunk)
            shutil.copystat(source, target)
    check()


def copy_for_review(project, stage, check, *, study_id=None, remeasure=False):
    """Copy retained artifacts once. Rebuild only the derived files written below."""
    from guvstudio.library import experiment
    from guvstudio.measurement.region_signal import CACHE_FILE
    from guvstudio.project.offline import PART_DIR

    skip = {"正式统计", SNAPSHOT_NAME, "data/study.js", "data/review_context.json", PART_DIR, experiment.FILENAME, *TEMPLATES}
    experiment.inherit(project.root, stage)
    if study_id is not None:
        from guvstudio.reporting.motion_audit import LINKS, SPLITS

        skip.update({"results/逐帧全场计数.csv", f"results/{LINKS}", f"results/{SPLITS}"})
    if remeasure:
        skip.update({"results/多通道荧光实测.csv", "data/" + CACHE_FILE})
    copy_project(project.root, stage, check, skip=skip)
    for folder in ("data", "results"):
        (stage / folder).mkdir(exist_ok=True)
    marks = snapshot(project.root, loaded_study=project.study)
    if marks and study_id is not None:
        marks = dict(marks, study=study_id)
    install_current_templates(stage, marks)
