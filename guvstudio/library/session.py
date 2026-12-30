"""Desktop-only bridge to a user-selected shared library. No drive paths from HTTP."""

import json
import secrets
import threading
import webbrowser
from pathlib import Path

from guvstudio.library import experiment, results, store
from guvstudio.project.templates import VIEWER
from guvstudio.review.session import TYPES, _Handler, _Loopback

ASSETS = frozenset(
    {"ui_words.js", "review_words.js", "ui_locale.js", "workspace_ui.css", "library.html", "ranking_rule.js", "library.js", "library.css", "experiment_template.js", "experiment_template.css"}
)


class Cancelled(Exception):
    pass


class Workspace:
    """Bind a single tab to a library, an optional source and a fixed destination."""

    def __init__(self, library, source, destination, author, on_author=None):
        self.library = library
        self.source = source
        self.destination = Path(destination)
        self.author = author
        self.on_author = on_author
        self.on_review = None
        self.pending = results.inspect_result(source) if source else None
        self.lock = threading.RLock()
        self.job = 0
        self.cancelled = threading.Event()
        self.state = {}
        self.closed = False

    @property
    def running(self):
        with self.lock:
            return self.state.get("status") == "running"

    def close(self):
        with self.lock:
            self.closed = True
            self.cancelled.set()

    def call(self, body):
        if not isinstance(body, dict) or not isinstance(body.get("action"), str):
            raise ValueError("请选择项目库操作。")
        action = body["action"]
        if self.closed:
            raise ValueError("本窗口已关闭，请从桌面重新打开项目库。")
        if action == "list" and len(body) == 1:
            records = self.library.list_records()
            return dict(
                name=self.library.path.parent.name or "项目库",
                libraryId=self.library.library_id,
                records=records,
                warnings=list(self.library.warnings),
                pending=self.pending,
                pendingRecord=experiment.load(self.source) if self.source else None,
                canOpenReview=self.on_review is not None,
                author=self.author,
            )
        with self.lock:
            if self.closed:
                raise ValueError("本窗口已关闭，请从桌面重新打开项目库。")
            if action in ("status", "cancel") and set(body) == {"action", "job"}:
                if type(body["job"]) is not int or not self.job or body["job"] != self.job:
                    raise ValueError("不是这个窗口的当前任务，请刷新版本列表。")
                if action == "cancel" and self.running:
                    self.cancelled.set()
                    self.state["message"] = "正在停止，已完成的版本不会被删除"
                return self.state.copy()
            if self.running:
                raise ValueError("请等待当前保存或取回完成。")
            if action == "review" and set(body) == {"action", "job"}:
                if (
                    type(body["job"]) is not int
                    or body["job"] != self.job
                    or self.state.get("status") != "done"
                    or not self.state.get("output")
                    or not self.on_review
                ):
                    raise ValueError("请先取回当前分析版本，再从桌面打开复核。")
                self.on_review(Path(self.state["output"]))
                return dict(status="done", message="已通知桌面打开取回的复核副本。")
            if action == "save" and set(body) - {"bindBase"} == {"action", "parent", "data", "attach"}:
                clean = store._normalize(body["data"])
                attachment = body["attach"]
                if attachment not in ("inherit", "pending", "none"):
                    raise ValueError("请选择有效的分析结果。")
                if attachment == "pending" and not self.pending:
                    raise ValueError("请在桌面选择需要归档的分析项目。")
                if "bindBase" in body:
                    if attachment != "pending":
                        raise ValueError("只可将所选分析项目与本次实验关联。")
                    if body["bindBase"] is not None:
                        store._identifier(body["bindBase"])
                if body["parent"] is not None:
                    store._identifier(body["parent"])
                request = dict(body, data=clean)
            elif action == "restore" and set(body) == {"action", "version"}:
                store._identifier(body["version"])
                request = body
            else:
                raise ValueError("操作不支持或参数不完整。")
            self.cancelled.clear()
            self.job += 1
            self.state = dict(status="running", job=self.job, completed=0, total=0, message="正在核对项目库")
            try:
                threading.Thread(
                    target=self._run, args=(request,), name="GUV library transfer", daemon=False
                ).start()
            except RuntimeError:
                self.state.update(status="error", message="无法启动工作线程，请重试。")
            return self.state.copy()

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def _progress(self, done, total, message):
        self._check()
        with self.lock:
            self.state.update(message=str(message), completed=int(done), total=int(total))

    def _run(self, request):
        try:
            self._check()
            self.library._check()
            if request["action"] == "save":
                prior = self.library.get(request["parent"]) if request["parent"] else None
                result = prior["result"] if prior and request["attach"] == "inherit" else None
                if request["attach"] == "pending":
                    self._progress(0, 0, "正在核对待归档的分析版本")
                    if "bindBase" in request:
                        current = experiment.load(self.source)
                        if (current or {}).get("version") != request["bindBase"]:
                            raise ValueError("复核页中的记录已改变，请保留编辑内容，刷新后再核对。")
                    if results.inspect_result(self.source) != self.pending:
                        raise ValueError("所选分析结果已变化，请从桌面重新选择后再归档。")
                    result = results.archive_result(
                        self.source, self.library.path, progress=self._progress, check=self._check
                    )
                    if any(result.get(k) != v for k, v in self.pending.items()):
                        raise ValueError("归档期间项目已改变，未提交本次记录。")
                self._progress(0, 0, "正在保存独立实验版本")
                data = request["data"]
                record = self.library.save(data, parent=request["parent"], result=result)
                warning = ""
                if "bindBase" in request:
                    try:
                        experiment.attach(
                            self.source, record, self.library.library_id, base=request["bindBase"]
                        )
                    except (ValueError, OSError, RuntimeError):
                        warning = "项目库已保存。本机分析目录不可写或另有修改，未同步本地记录。请取回此版，无需重复提交。"
                self.author = data["author"]
                if self.on_author:
                    try:
                        self.on_author(self.author)
                    except Exception:
                        # Remembering the display name is optional. The version is committed.
                        pass
                final = dict(status="done", record=record, message="实验版本已保存", warning=warning)
            else:
                record = self.library.get(request["version"])
                result = record["result"]
                if not result or not result.get("archiveId"):
                    raise ValueError("此版本没有归档分析结果。")
                self.destination.mkdir(parents=True, exist_ok=True)
                output = results.restore_result(
                    self.library.path,
                    result,
                    self.destination,
                    progress=self._progress,
                    check=self._check,
                    record=record,
                    library_id=self.library.library_id,
                )
                final = dict(status="done", output=str(output), message="完整结果已取回，请从桌面打开项目")
        except Cancelled:
            final = dict(status="cancelled", message="操作已取消，可重新提交")
        except (ValueError, OSError, RuntimeError) as exc:
            final = dict(status="error", message=str(exc) or "共享目录不可用，恢复连接后再试。")
        except Exception:
            final = dict(status="error", message="无法核对实验或分析结果，请确认目录完整并重新连接。")
        with self.lock:
            self.state.update(final)


class LibraryHandler(_Handler):
    """Use the existing host, origin and private session-token checks. Serve only bundled assets."""

    def do_GET(self):
        route = self._route()
        if route is None:
            return
        parts = route[2]
        if len(parts) != 1 or parts[0] not in ASSETS:
            self._json(404, dict(message="无此资源"))
            return
        target = VIEWER / parts[0]
        data = target.read_bytes()
        if parts == ["ui_locale.js"]:
            from guvstudio.language import page_language

            data = page_language() + data
        self._headers(200, TYPES[target.suffix], len(data))
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_POST(self):
        route = self._route()
        if route is None:
            return
        _, space, parts = route
        if parts == ["experiment-import"]:
            self._experiment_import()
            return
        if parts != ["library-api"]:
            self._json(404, dict(message="无此操作"))
            return
        if self.headers.get_content_type() != "application/json" or self.headers.get_all("Transfer-Encoding"):
            self._json(415, dict(message="请选择 JSON 格式"))
            return
        try:
            raw = self.headers.get_all("Content-Length") or []
            if len(raw) != 1 or not 0 < int(raw[0]) <= 5 * 1024**2:
                raise ValueError("请检查记录大小。")
            body = self.rfile.read(int(raw[0]))
            if len(body) != int(raw[0]):
                raise ValueError("记录未完整发送。")
            data = space.call(json.loads(body.decode("utf8")))
        except (ValueError, OSError, RecursionError, TypeError, KeyError) as exc:
            self._json(422, dict(message=str(exc) or "项目库读取失败，请检查内网连接。"))
            return
        self._json(200, data)


class DesktopLibrary:
    """One localhost listener per desktop. Each new tab receives an independent capability."""

    def __init__(self):
        self.lock = threading.RLock()
        self.projects = {}
        self.server = _Loopback(("127.0.0.1", 0), LibraryHandler)
        self.server.session = self
        self.host = "127.0.0.1:" + str(self.server.server_port)
        self.origin = "http://" + self.host
        self.listener = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="GUV local library",
            daemon=True,
        )
        self.listener.start()

    def url(self, space):
        key = secrets.token_urlsafe(32)
        with self.lock:
            self.projects[key] = space
        return f"{self.origin}/{key}/library.html"

    def open(self, space):
        if webbrowser.open(self.url(space)) is False:
            raise RuntimeError("无法打开浏览器，请检查默认浏览器。")

    @property
    def running(self):
        with self.lock:
            return any(space.running for space in self.projects.values())

    def close(self):
        with self.lock:
            for space in self.projects.values():
                space.close()
            self.projects.clear()
        self.server.shutdown()
        self.server.server_close()
        self.listener.join(timeout=1)
