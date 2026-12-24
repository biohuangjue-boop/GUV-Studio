"""Own temporary output until a job finishes, then rename it in the same directory."""

import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import sleep
from uuid import uuid4


def publish_project(stage, final, cancel):
    """An output directory is a version. Never replace an existing version."""
    for delay in (0.1, 0.25, 0.5, 1.0, 2.0, None):
        cancel()
        if final.exists() or final.is_symlink():
            raise FileExistsError(f"输出目录已存在，原目录已保留。请另选位置。\n{final}")
        try:
            stage.rename(final)
            return
        except PermissionError as exc:
            # Windows may briefly hold a file immediately after close.
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33) or final.exists():
                raise
            sleep(delay)


def _new_stage(parent, publish):
    # mkdtemp uses 0700. On Windows 3.13+ a subsequent rename keeps the
    # protected ACL, so an ordinary teammate cannot see even the final output.
    # Build *published* folders with the same inheritance as New Folder at the
    # chosen destination. Never inspect or change the ACL of an existing path.
    if os.name != "nt" or not publish:
        return Path(tempfile.mkdtemp(prefix=".GUV-", suffix=".running", dir=parent))
    # A non-dot name also avoids marking a completed project hidden on some SMB
    # servers. The .running suffix keeps incomplete folders out of the browser.
    for _ in range(10):
        stage = parent / f"GUV-{uuid4().hex[:16]}.running"
        try:
            stage.mkdir()
        except FileExistsError:
            continue
        return stage
    raise FileExistsError(f"无法在所选目录创建新的项目，请重试。\n{parent}")


@contextmanager
def staged_directory(final, cancel, *, publish=True, accept_existing=None):
    """Use an owned sibling directory for analysis, filtering, previews and reports.

    Every successfully published directory is independent of its source.
    A failed or cancelled operation removes only the directory it created.
    A concurrent confirmation may reuse an equivalent, fully checked result.
    """
    final = Path(final).absolute()
    cancel()
    final.parent.mkdir(exist_ok=True, parents=True)
    stage = _new_stage(final.parent, publish)
    identity = stage.stat()
    try:
        yield stage
        if publish:
            try:
                publish_project(stage, final, cancel)
            except OSError:
                if accept_existing is None or not accept_existing(final):
                    raise
    finally:
        # Do not follow a junction or clean up a pre-existing directory when
        # another process wins a race or the stage was already published.
        if stage.exists():
            if stage.is_symlink() or stage.is_junction() or stage.stat().st_ino != identity.st_ino:
                logging.warning("Temporary output changed during job, preserved %s", stage)
            else:
                try:
                    shutil.rmtree(stage)
                except OSError:
                    logging.warning("Could not remove temporary output %s", stage, exc_info=True)
