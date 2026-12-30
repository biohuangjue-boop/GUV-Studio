"""Keep agent calls in the workspaces selected by the person launching the process."""

import os
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from guvstudio.project.manifest import MANIFEST, REPORT, REVIEW, STUDY, TRIAL, inspect_project


class RequestError(ValueError):
    """A validation error that may be sent to an agent."""


def require(ok, text):
    if not ok:
        raise RequestError(text)


def checked(base, rel, *, optional=False):
    """Resolve only plain relative names, checking each component before descending."""
    require(
        isinstance(rel, str) and rel and not PureWindowsPath(rel).anchor and not Path(rel).is_absolute(),
        "请输入授权目录内的相对名称。",
    )
    p = base
    for name in re.split(r"[/\\]", rel):
        require(
            name not in ("", ".", "..")
            and not name.endswith((" ", "."))
            and ":" not in name
            and not any(ord(c) < 32 for c in name)
            and not getattr(os.path, "isreserved", lambda _: False)(name),
            "名称无效或超出授权目录。",
        )
        p = p / name
        require(not p.is_symlink() and not p.is_junction(), "不能通过链接访问其他目录。")
    require(p.resolve().is_relative_to(base), "路径超出授权目录。")
    require(optional or p.exists(), "找不到指定的项目或文件。")
    return p


def project_file(folder, filename):
    f = checked(folder, filename)
    require(f.is_file(), "缺少必要的项目文件。")
    return f


def plain_tree(folder):
    """Analysis can reuse older candidates. Check the project before handing it to the engine."""

    def abort(_):
        raise RequestError("无法核对目录内容。")

    for path, dirs, files in folder.walk(on_error=abort):
        for name in (*dirs, *files):
            entry = path / name
            require(not entry.is_symlink() and not entry.is_junction(), "请使用不含目录链接的本地项目。")


@dataclass(frozen=True)
class Scope:
    projects: Path
    inputs: Path | None = None
    allow_run: bool = False
    max_workers: int = 4
    only_projects: tuple[str, ...] = ()
    edit_experiment: str | None = None

    def __post_init__(self):
        for k in ("projects", "inputs"):
            folder = getattr(self, k)
            if folder is not None:
                p = Path(folder).expanduser().resolve()
                require(
                    p.is_dir() or (k == "projects" and not p.exists()), "配置的根目录不存在或格式不正确。"
                )
                object.__setattr__(self, k, p)
        if self.edit_experiment is not None:
            require(
                isinstance(self.edit_experiment, str) and self.edit_experiment.strip()
                and not self.only_projects and self.inputs is None and not self.allow_run,
                "--edit-experiment 只能单独授权一个项目，不能同时指定读取名单、原图或计算权限。",
            )
            object.__setattr__(self, "only_projects", (self.edit_experiment,))
        if self.only_projects:
            object.__setattr__(self, "only_projects", tuple(dict.fromkeys(self.only_projects)))
            require(self.inputs is None and not self.allow_run, "指定 --only-project 时仅允许读取所选项目。")
            for name in self.only_projects:
                require(
                    isinstance(name, str)
                    and not name.startswith(".")
                    and "/" not in name
                    and "\\" not in name,
                    "授权项目名无效。",
                )
                checked(self.projects, name, optional=True)
        require(not self.allow_run or self.inputs is not None, "启动计算需同时指定 --inputs 和 --allow-run。")
        from guvstudio.core.models import MAX_WORKERS

        require(type(self.max_workers) is int and 1 <= self.max_workers <= MAX_WORKERS, f"进程上限应为 1 至 {MAX_WORKERS}。")

    def project(self, name, *, require_data=True):
        require(
            isinstance(name, str)
            and not name.startswith(".")
            and "/" not in name
            and "\\" not in name
            and not name.endswith(".running"),
            "请使用 guv_projects 返回的项目目录名。",
        )
        require(not self.only_projects or name in self.only_projects, "项目不在本次授权名单中。")
        folder = checked(self.projects, name)
        require(folder.is_dir(), "未找到项目目录。")
        for part in (MANIFEST, STUDY, REPORT, REVIEW, TRIAL, "正式统计/统计设置.json", "index.html"):
            checked(folder, part, optional=True)
        entry = inspect_project(folder)
        require(entry is not None, "未找到 GUV 项目。")
        if require_data:
            require(
                not entry.issue and entry.stage in ("trial", "review", "confirmed"),
                "请使用文件完整的智能分析项目。",
            )
            project_file(folder, MANIFEST)
            project_file(folder, STUDY)
        return entry

    def source(self, name):
        require(self.inputs is not None, "未指定输入目录。")
        p = self.inputs if name == "." else checked(self.inputs, name)
        if p.is_dir():
            for item in p.iterdir():
                require(not item.is_symlink() and not item.is_junction(), "图片序列不允许包含链接。")
        else:
            require(p.is_file(), "输入应为普通文件或图片目录。")
        return p

    def original(self, value):
        """An existing trial may refer to another computer or an unauthorized directory."""
        require(
            self.inputs is not None and isinstance(value, str) and Path(value).is_absolute(),
            "试跑来源不完整。",
        )
        try:
            rel = Path(value).relative_to(self.inputs)
        except ValueError:
            raise RequestError("原始文件超出 --inputs 指定的目录。") from None
        return self.source(str(rel))
