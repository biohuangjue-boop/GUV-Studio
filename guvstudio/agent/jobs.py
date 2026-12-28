"""Asynchronous local jobs with idempotent submission and cooperative cancellation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread

from guvstudio.agent.access import RequestError, require
from guvstudio.agent.storage import atomic_json, status_access
from guvstudio.project.registry import local_folder

FINISHED = {"succeeded", "cancelled", "failed", "interrupted"}


def _key(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def _folder(scope, job):
    require(not scope.only_projects, "限项目只读模式不提供任务访问。")
    require(isinstance(job, str) and re.fullmatch("[a-f0-9]{32}", job), "任务编号无效。")
    base = local_folder("Agent任务") / _key(os.path.normcase(str(scope.projects)))[:32]
    path = base / job
    require(not path.is_symlink() and not path.is_junction(), "任务目录无效。")
    return path


class ProgressBusy(Exception):
    """The current job is still owned by the worker. Only the status read needs retrying."""


def _read(file):
    for delay in (0.015, 0.04, 0.10, 0.25, None):
        try:
            with status_access(file):
                require(not file.is_symlink(), "任务文件无效。")
                content = file.read_bytes()
            return json.loads(content)
        except FileNotFoundError:
            if not file.parent.is_dir() or delay is None:
                raise RequestError("任务不存在或尚未就绪。") from None
        except OSError as exc:
            if not isinstance(exc, PermissionError) and getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            if delay is None:
                raise ProgressBusy from None
        time.sleep(delay)


def _running(pid):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes as wt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
        kernel.CloseHandle.argtypes = (wt.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def status(scope, job):
    folder = _folder(scope, job)
    data = _read(folder / "status.json")
    if data["status"] not in FINISHED:
        now = time.time()
        if now - data["updated"] > 5:
            pid = data.get("pid")
            if (pid and not _running(pid)) or (not pid and now - data["created"] > 90):
                data.update(status="interrupted", message="后台任务中断，未确认有完整输出。")
        if data["status"] not in FINISHED and (folder / "cancel").is_file():
            data["status"] = "cancelling"
        data["elapsed_seconds"] = round(max(0, now - data["created"]), 2)
    if data.get("status") == "succeeded" and data.get("project"):
        scope.project(data["project"])
    data.pop("pid", None)
    return data


def cancel(scope, job):
    require(scope.allow_run, "未授权取消。")
    folder = _folder(scope, job)
    current = status(scope, job)
    if current["status"] not in FINISHED:
        (folder / "cancel").touch(exist_ok=True)
    return status(scope, job)


def _command(scope, job):
    frozen = getattr(sys, "frozen", False)
    # Keep the virtual environment interpreter when it is a symlink on macOS.
    app = Path(sys.executable)
    prefix = [str(app)] if frozen else [str(app), "-B", "-X", "utf8", "-m", "guvstudio.agent"]
    cwd = app.parent if frozen else Path(__file__).resolve().parents[2]
    return [
        *prefix,
        "--projects",
        str(scope.projects),
        "--inputs",
        str(scope.inputs),
        "--max-workers",
        str(scope.max_workers),
        "--allow-run",
        "worker",
        job,
    ], cwd


def _stamp(scope, task, args):
    return _key(
        json.dumps(
            [os.path.normcase(str(scope.inputs)), scope.max_workers, task, args],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def start(scope, task, args):
    require(scope.allow_run, "未授权计算。")
    unique = args["request_id"]
    job = _key("agent-v1:" + unique)[:32]
    folder = _folder(scope, job)
    stamp = _stamp(scope, task, args)

    def reuse():
        # Simultaneous retries can arrive before the owner has finished publishing both files.
        for delay in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8):
            if (folder / "status.json").is_file():
                break
            time.sleep(delay)
        require(
            _read(folder / "request.json")["stamp"] == stamp,
            "同一 request_id 已用于不同参数。请更换请求编号。",
        )
        return dict(status(scope, job), reused=True)

    if folder.exists():
        return reuse()
    if task == "guv_analyze":
        from guvstudio.records.submission import read

        scope.source(args["source"])
        try:
            read(args["record_id"])
        except ValueError as exc:
            raise RequestError(str(exc)) from None
    else:
        require(
            task == "guv_extend_trial" and scope.project(args["project"]).stage == "trial",
            "只有试跑项目可以继续全跑。",
        )
    scope.projects.mkdir(exist_ok=True, parents=True)
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return reuse()
    now = time.time()
    record = dict(
        job=job,
        task=task,
        status="queued",
        created=now,
        updated=now,
        done=0,
        total=0,
        message="等待计算进程启动",
        elapsed_seconds=0,
    )
    atomic_json(folder / "request.json", dict(task=task, args=args, stamp=stamp))
    atomic_json(folder / "status.json", record)
    command, cwd = _command(scope, job)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    try:
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # A persistent MCP server must reap its children. Closing a short-lived
        # CLI must not wait for the analysis to finish.
        Thread(target=proc.wait, daemon=True, name="GUV job waiter").start()
    except OSError:
        record.update(status="failed", message="无法启动后台进程。")
        atomic_json(folder / "status.json", record)
    return status(scope, job)


def worker(scope, job):
    from guvstudio.agent.compute import execute
    from guvstudio.agent.tools import validate
    from guvstudio.core.models import Cancelled

    folder = _folder(scope, job)
    request = _read(folder / "request.json")
    state = folder / "status.json"
    record = _read(state)
    require(record["job"] == job and record["status"] == "queued", "该任务已启动或已结束。")
    with (folder / "started").open("x", encoding="ascii") as f:
        f.write(str(os.getpid()))
    last = 0.0

    def save(**values):
        now = time.time()
        record.update(updated=now, elapsed_seconds=round(max(0, now - record["created"]), 2), **values)
        atomic_json(state, record)

    def stop():
        return (folder / "cancel").is_file()

    def report(done, total, message):
        nonlocal last
        current = time.monotonic()
        if current - last < 0.35 and total == record["total"] and done != total and done:
            return
        last = current
        try:
            save(done=int(done), total=int(total), message=str(message)[:450])
        except PermissionError:
            # An external reader may not allow replacement. Drop only this
            # progress sample. Starting and terminal states still require a write.
            return

    save(pid=os.getpid(), status="running", message="准备分析")
    try:
        task, args = request["task"], request["args"]
        require(
            scope.allow_run
            and task == record["task"]
            and task in ("guv_analyze", "guv_extend_trial")
            and request["stamp"] == _stamp(scope, task, args),
            "任务描述不一致。",
        )
        validate(scope, task, args)
        if stop():
            raise Cancelled()
        folder_out = execute(scope, task, args, report, stop)
        entry = scope.project(folder_out.name)
        require(entry.root.resolve() == folder_out.resolve(), "结果目录与提交目录不一致。")
        save(
            status="succeeded",
            project=folder_out.name,
            stage=entry.stage,
            frames=entry.frames,
            observations=entry.observations,
            message="已保存，等待复核",
        )
        return 0
    except Cancelled:
        save(status="cancelled", message="已安全取消。")
        return 0
    except Exception as exc:
        message = (
            str(exc) if isinstance(exc, (ValueError, RequestError)) else "计算未完成，请核对文件和设置。"
        )
        for path in (scope.projects, scope.inputs, Path.home()):
            if path:
                message = message.replace(str(path), "<本地目录>")
        save(status="failed", message=message[:450], error=type(exc).__name__)
        return 1
