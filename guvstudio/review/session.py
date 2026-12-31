"""Serve a desktop review and its apply action on a private loopback session."""

import json
import logging
import ntpath
import os
import secrets
import shutil
import threading
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from guvstudio.project.offline import AUXILIARY, desktop_auxiliary
from guvstudio.project.templates import TEMPLATES, VIEWER, _uses_simple_viewer
from guvstudio.review.settings import validate_update as _settings
from guvstudio.review.study_stream import copy_json, desktop_html, seek_json

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
}


def _reserved(s):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(s)
    return PureWindowsPath(s).is_reserved()


def _safe_parts(parts):
    for s in parts:
        if (
            not s
            or s in (".", "..")
            or any(c in s for c in "/\\:")
            or s[-1] in " ."
            or any(ord(c) < 32 for c in s)
            or _reserved(s)
        ):
            raise ValueError("无效的项目文件路径")
    return parts


@dataclass
class _Project:
    root: Path
    token: str
    status: dict = field(default_factory=lambda: dict(status="idle", message="", completed=0, total=0))
    settings: dict | None = None
    current_templates: bool = False
    profiles: dict = field(default_factory=dict, repr=False)
    experiment_stamp: tuple | None = None
    output: Path | None = None
    output_page: str = ""
    # One initial index per project. The notes and bookmarks requests arrive
    # together, and an lru_cache alone allows duplicate concurrent misses.
    marks_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def result_available(self):
        return bool(
            self.output
            and (self.output / "data/study.js").is_file()
            and (self.output / self.output_page).is_file()
        )


class _Loopback(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    server_version = "GUV Studio"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, format, *args):
        # Project URLs contain a local session capability.
        pass

    def _headers(self, status, mime, size):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        framed = mime.startswith("text/html")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if framed else "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors "
            + ("'self'" if framed else "'none'"),
        )
        self.end_headers()

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf8")
        try:
            self._headers(status, "application/json; charset=utf-8", len(body))
            if self.command != "HEAD":
                self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            # A tab may have moved to another frame/version while a read was in flight.
            self.close_connection = True

    def _route(self):
        session = self.server.session
        if self.headers.get_all("Host") != [session.host]:
            self._json(403, dict(message="本机地址无效"))
            return None
        origin = self.headers.get_all("Origin")
        if (
            (origin is not None and origin != [session.origin])
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
            or (self.command == "POST" and origin is None)
        ):
            self._json(403, dict(message="请从桌面程序打开的当前复核页提交"))
            return None
        try:
            path = urlsplit(self.path)
            if path.scheme or path.netloc or not path.path.startswith("/"):
                raise ValueError()
            parts = path.path[1:].split("/")
            token = parts[0]
            names = _safe_parts([unquote(p, errors="strict") for p in parts[1:]])
        except (UnicodeError, ValueError):
            self._json(404, dict(message="无此文件"))
            return None
        with session.lock:
            project = session.projects.get(token)
        if project is None or not names:
            self._json(404, dict(message="项目未在当前桌面会话中打开"))
            return None
        return session, project, names

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        route = self._route()
        if route is None:
            return
        session, project, parts = route
        if parts == ["review-api", "study"]:
            self._study(project)
            return
        if parts == ["review-api", "experiment"]:
            self._experiment(project)
            return
        if parts == ["review-api", "draft"]:
            self._draft(project)
            return
        if parts == ["review-api", "marks"]:
            try:
                self._marks(project)
            except (ConnectionError, TimeoutError):
                # A refresh or a closed tab can interrupt a long first read.
                self.close_connection = True
            return
        if parts == ["review-api", "status"]:
            with session.lock:
                state = project.status.copy()
            self._json(200, state)
            return
        if parts == ["review-api", "region-progress"]:
            self._json(200, session.region_preview.progress(project.root))
            return
        if parts[0] == "review-api":
            self._json(405, dict(message="此操作不接受读取请求"))
            return
        base = project.root
        if project.current_templates and len(parts) == 1 and parts[0] in TEMPLATES:
            base = VIEWER
            path = base / TEMPLATES[parts[0]]
        else:
            path = base.joinpath(*parts)
        try:
            resolved = path.resolve(strict=True)
            if (
                not resolved.is_relative_to(base)
                or not resolved.is_file()
                or resolved.suffix.lower() not in TYPES
            ):
                raise FileNotFoundError()
            if base == VIEWER and parts[0] in ("单球原图与轨迹.html", *AUXILIARY):
                html = resolved.read_bytes()
                if parts[0] == "单球原图与轨迹.html":
                    html = desktop_html(html)
                else:
                    html = desktop_auxiliary(html, project.root)
                self._headers(200, TYPES[".html"], len(html))
                if self.command != "HEAD":
                    self.wfile.write(html)
                return
            prefix = b""
            if base == VIEWER and parts == ["ui_locale.js"]:
                from guvstudio.language import page_language

                prefix = page_language()
            if base == VIEWER and project.current_templates and parts == ["review_flow.js"]:
                from guvstudio.review.drafts import script_seed

                prefix = script_seed(project.root)
            with resolved.open("rb") as f:
                self._headers(200, TYPES[resolved.suffix.lower()], len(prefix) + os.fstat(f.fileno()).st_size)
                if self.command != "HEAD":
                    if prefix:
                        self.wfile.write(prefix)
                    shutil.copyfileobj(f, self.wfile, 128 * 1024)
        except (FileNotFoundError, PermissionError, RuntimeError):
            self._json(404, dict(message="无此项目文件"))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _study(self, project):
        # Match the same root and file restrictions as the offline study.js route.
        try:
            path = (project.root / "data/study.js").resolve(strict=True)
            if not path.is_relative_to(project.root) or path.suffix.lower() != ".js" or not path.is_file():
                raise FileNotFoundError()
            with path.open("rb") as source:
                length = seek_json(source)
                try:
                    self._headers(200, TYPES[".json"], length)
                    if self.command != "HEAD":
                        copy_json(source, self.wfile, length)
                except OSError:
                    # A short response causes fetch to reject. Never append an error
                    # page to an already-started JSON response.
                    self.close_connection = True
        except ValueError:
            self._json(422, dict(message="项目数据不完整，请等待文件写入或同步完成后重新打开。"))
        except (OSError, RuntimeError):
            self._json(503, dict(message="暂时读不到项目数据，请确认结果目录仍可访问。"))

    def _experiment_import(self):
        """Return suggestions, without passing either a project path or a write handle."""
        from guvstudio.library.record_import import REQUEST_LIMIT, import_draft

        if self.headers.get_content_type() != "application/json":
            self._json(415, dict(message="请选择 JSON 格式"))
            return
        lengths = self.headers.get_all("Content-Length") or []
        if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1:
            self._json(411, dict(message="缺少请求长度"))
            return
        try:
            length = int(lengths[0])
            if not 0 < length <= REQUEST_LIMIT:
                self._json(413, dict(message="请选不超过 12 MiB 的 PDF 或粘贴不超过 25 万字的文本。"))
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("记录未完整发送。")
            data = import_draft(json.loads(raw.decode("utf-8")))
        except (ValueError, TypeError, RecursionError, OSError) as exc:
            self._json(422, dict(message=str(exc) or "无法读取记录，请核对文件。"))
            return
        self._json(200, data)

    def _experiment(self, project, body=None):
        from guvstudio.library import experiment

        session = self.server.session
        if not project.current_templates:
            self._json(404, dict(message="此项目不支持实验记录。"))
            return
        try:
            if self.command != "POST":
                self._json(200, dict(record=experiment.load(project.root), canArchive=bool(session.on_library)))
                return
            if not isinstance(body, dict):
                raise ValueError("所提交的记录内容无效。")
            if body.get("action") == "library" and set(body) == {"action", "base"}:
                if not session.on_library:
                    raise ValueError("请在桌面程序中打开项目库。")
                record = experiment.load(project.root)
                if (record or {}).get("version") != body["base"]:
                    raise experiment.StaleExperiment("记录已改变，请先重新载入。")
                session.on_library(project.root)
                self._json(200, dict(message="请在桌面选择项目库，并核对要归档的版本。"))
                return
            if body.get("action") != "save" or set(body) != {"action", "base", "data"}:
                raise ValueError("请选择保存实验记录或存入项目库。")
            if not session.task_lock.acquire(blocking=False):
                self._json(409, dict(message="分析正在另存版本，请在完成后核对当前项目再保存实验记录。"))
                return
            try:
                record = experiment.save(project.root, body["data"], base=body["base"])
            finally:
                session.task_lock.release()
            self._json(200, dict(record=record))
        except experiment.StaleExperiment:
            self._json(409, dict(message="其他窗口已保存新版。当前输入仍保留，请导出草稿后重新载入核对。"))
        except (ValueError, TypeError) as exc:
            self._json(422, dict(message=str(exc)))
        except (OSError, RuntimeError):
            self._json(503, dict(message="实验记录暂时不可用，请检查项目目录的连接和读写权限。"))

    def _draft(self, project, body=None):
        from guvstudio.review import drafts

        if not project.current_templates:
            self._json(404, dict(message="该项目不支持复核草稿"))
            return
        try:
            if self.command != "POST":
                self._json(200, drafts.snapshot(project.root))
                return
            result = drafts.save(project.root, body)
        except drafts.StaleDraft:
            self._json(409, dict(message="项目或草稿已更新，请刷新后再修改。"))
            return
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            self._json(400, dict(message="请检查复核参数和手动名单。"))
            return
        except (OSError, RuntimeError):
            self._json(503, dict(message="本机暂时无法保存复核草稿。"))
            return
        notify = self.server.session.on_draft
        if notify:
            try:
                notify(project.root, result["value"])
            except Exception:
                logging.getLogger(__name__).exception("Could not refresh desktop draft state")
        self._json(200, dict(revision=result["revision"]))

    def _marks(self, project, body=None):
        from guvstudio.project.marks import access

        try:
            with project.marks_lock:
                result = access(project.root, body)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            self._json(400, dict(message="复核记录与此项目的视野、帧或编号不符"))
            return
        except (OSError, RuntimeError):
            self._json(503, dict(message="本机暂时无法保存复核记录，请保留导出的 JSON"))
            return
        self._json(200, result)

    def do_POST(self):
        route = self._route()
        if route is None:
            return
        session, project, parts = route
        if parts == ["experiment-import"]:
            self._experiment_import()
            return
        draft = parts == ["review-api", "draft"]
        experiment_request = parts == ["review-api", "experiment"]
        marks = parts == ["review-api", "marks"]
        preview = parts == ["review-api", "region-preview"]
        profile = parts == ["review-api", "region-profile"]
        contour = parts == ["review-api", "contour-preview"]
        window = parts == ["review-api", "window-preview"]
        window_status = parts == ["review-api", "window-status"]
        planning = parts == ["review-api", "plan"]
        cancelling = parts == ["review-api", "cancel"]
        if (
            not marks
            and not experiment_request
            and not draft
            and not preview
            and not profile
            and not contour
            and not window
            and not window_status
            and not planning
            and not cancelling
            and parts != ["review-api", "apply"]
        ):
            self._json(404, dict(message="无此操作"))
            return
        if self.headers.get_content_type() != "application/json":
            self._json(415, dict(message="请选择 JSON 格式"))
            return
        if (
            self.headers.get_all("Transfer-Encoding")
            or len(self.headers.get_all("Content-Length") or []) != 1
        ):
            self._json(411, dict(message="缺少请求长度"))
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 10 * 1024 * 1024:
                self._json(413, dict(message="参数过长或为空"))
                return
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("参数未读完")
            decoded = json.loads(body.decode("utf8"))
            if experiment_request:
                self._experiment(project, decoded)
                return
            if draft:
                self._draft(project, decoded)
                return
            if cancelling:
                if (
                    not isinstance(decoded, dict)
                    or set(decoded) != {"job"}
                    or type(decoded["job"]) is not int
                ):
                    raise ValueError("缺少有效任务号。")
                with session.lock:
                    ok = session.active is project and session.cancel(decoded["job"])
                if ok:
                    self._json(200, dict(status="cancelling", job=decoded["job"], message="已请求取消"))
                else:
                    self._json(409, dict(message="该任务已结束或来自其他项目。"))
                return
            if planning:
                try:
                    result = session.plan(project, decoded)
                except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
                    self._json(422, dict(message="暂时无法估算。" + str(exc)))
                    return
                self._json(200, result)
                return
            if window_status:
                self._json(200, session.window_preview.status(project.root, decoded))
                return
            if window:
                if session.active is not None:
                    self._json(409, dict(message="桌面正在计算，完成后可预览。"))
                    return
                try:
                    from contextlib import nullcontext

                    shared = session.shared_workers
                    with shared.bind() if shared is not None else nullcontext():
                        value = session.window_preview.read(project.root, decoded)
                except Exception as exc:
                    self._json(422, dict(message="局部预览未完成。" + str(exc)))
                    return
                self._json(200, value)
                return
            if contour:
                if session.active is not None:
                    self._json(409, dict(message="桌面任务完成后可继续修正轮廓。"))
                    return
                try:
                    value = session.contour_preview.read(project.root, decoded)
                except Exception as exc:
                    self._json(422, dict(message="轮廓预览未完成。" + str(exc)))
                    return
                self._json(200, value)
                return
            if profile:
                if not project.current_templates:
                    self._json(404, dict(message="请从桌面打开全段复核。"))
                    return
                if session.active is not None:
                    self._json(409, dict(message="请等待当前分析完成后再估计膜区。"))
                    return
                try:
                    result = session.region_preview.profile(project.root, decoded)
                except (ValueError, OSError, KeyError, IndexError, TypeError, RuntimeError) as exc:
                    self._json(422, dict(message="无法估计膜区。" + str(exc)))
                    return
                if result.get("ok") and result.get("scope") != "fields":
                    token = secrets.token_urlsafe(20)
                    with session.lock:
                        if len(project.profiles)>=32:
                            project.profiles.pop(next(iter(project.profiles)))
                        project.profiles[token] = result
                    result = dict(result, token=token)
                self._json(200, result)
                return
            if preview:
                try:
                    value = session.region_preview.read(project.root, decoded)
                except (ValueError, OSError, KeyError, IndexError, RuntimeError) as exc:
                    self._json(422, dict(message="本帧预览未完成。" + str(exc)))
                    return
                self._json(200, value if isinstance(value, dict) else dict(values=value))
                return
            if marks:
                if not isinstance(decoded, dict):
                    raise ValueError("复核修改格式无效")
                self._marks(project, decoded)
                return
            proof = decoded.pop("regionProfileToken", None) if isinstance(decoded, dict) else None
            params = _settings(decoded)
            if proof is not None:
                with session.lock:
                    result = project.profiles.get(proof) if isinstance(proof,str) else None
                if (
                    not result
                    or params.get("action") != "full"
                    or params.get("regionWidths") != result["widths"]
                    or (params.get("regionPolicy") or {}).get("channelName")
                ):
                    raise ValueError("膜区建议已失效，请在原图重新估计或改用手动参数。")
                params = dict(params, _regionCalibration=result)
        except (
            UnicodeError,
            OverflowError,
            RecursionError,
            TimeoutError,
            TypeError,
            KeyError,
            json.JSONDecodeError,
        ):
            self._json(400, dict(message="设置无效，请检查大小范围、追踪程度与帧数"))
            return
        except ValueError as err:
            self._json(400, dict(message=str(err)))
            return
        code, response = session.submit(project, params)
        self._json(code, response)


class DesktopReviewServer:
    """Lazily start one private listener. All opened projects share one analysis worker."""

    def __init__(self, notify=None, *, activity=None, task_lock=None, workers=None):
        self.shared_workers = workers
        self.notify = notify
        self.on_draft = None
        self.on_library = None
        self.activity = activity
        self.task_lock = task_lock if task_lock is not None else threading.Lock()
        from guvstudio.review.region_preview import RegionPreview

        self.region_preview = RegionPreview()
        from guvstudio.review.contour_preview import ContourPreview

        self.contour_preview = ContourPreview()
        from guvstudio.review.window import WindowPreview

        self.window_preview = WindowPreview()
        self.plan_lock = threading.Lock()
        self.plan_cache = None
        self.job = 0
        self.cancelled = threading.Event()
        self.lock = threading.RLock()
        self.projects = {}
        self.by_root = {}
        self.server = None
        self.listener = None
        self.active = None
        self.worker = None
        self.closed = threading.Event()
        self.host = ""
        self.origin = ""

    def _start(self):
        if self.closed.is_set():
            raise RuntimeError("桌面复核会话已关闭")
        if self.server is not None:
            return
        server = _Loopback(("127.0.0.1", 0), _Handler)
        server.session = self
        self.server = server
        self.host = "127.0.0.1:" + str(server.server_port)
        self.origin = "http://" + self.host
        self.listener = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.1}, name="GUV review", daemon=True
        )
        self.listener.start()

    def _url(self, root, page, query=None):
        root = Path(root).resolve(strict=True)
        if not root.is_dir() or not (root / "data/study.js").is_file():
            raise ValueError("请选择有效的 GUV 项目")
        parts = _safe_parts(str(page).split("/"))
        current = _uses_simple_viewer(root)
        use_template = current and len(parts) == 1 and parts[0] in TEMPLATES
        directory = VIEWER if use_template else root
        target = (VIEWER / TEMPLATES[parts[0]] if use_template else root.joinpath(*parts)).resolve(
            strict=True
        )
        if not target.is_relative_to(directory) or not target.is_file() or target.suffix.lower() not in TYPES:
            raise ValueError("找不到可供查看的项目页面")
        with self.lock:
            self._start()
            project = self.by_root.get(root)
            if project is None:
                project = _Project(root, secrets.token_urlsafe(32), current_templates=current)
                self.projects[project.token] = project
                self.by_root[root] = project
        url = self.origin + "/" + project.token + "/" + "/".join(quote(p, safe="") for p in parts)
        if query:
            terms = parse_qsl(query.lstrip("?"), keep_blank_values=True) if isinstance(query, str) else query
            url += "?" + urlencode(terms, doseq=True)
        return url

    def open(self, project, page="index.html", query=None, *, fragment=None):
        url = self._url(project, page, query)
        if fragment:
            url += "#" + quote(fragment, safe="")
        if webbrowser.open(url) is False:
            raise RuntimeError("系统未能启动默认浏览器。请检查默认浏览器后，从「打开项目」重试。")
        return url

    @property
    def running(self):
        with self.lock:
            return self.active is not None

    def _emit(self, project, output=None):
        if self.activity:
            try:
                self.activity(dict(project.status, action=project.settings["action"], output=output))
            except Exception:
                logging.getLogger(__name__).exception("Unable to update the desktop task display")

    def cancel(self, job):
        with self.lock:
            if self.active is None or job != self.job:
                return False
            self.cancelled.set()
            self.active.status.update(message="正在取消，等待当前图像任务结束", countLabel="")
            self._emit(self.active)
            return True

    def plan(self, project, settings):
        from guvstudio.review.plan import plan_update, read_context

        stamp = (project.root / "data/study.js").stat()
        key = (project.root, stamp.st_size, stamp.st_mtime_ns)
        with self.plan_lock:
            if self.plan_cache is None or self.plan_cache[0] != key:
                self.plan_cache = (key, read_context(project.root))
            view = self.plan_cache[1]
        return plan_update(view, settings).describe()

    def submit(self, project, settings):
        try:
            meta = (project.root / "experiment.json").stat()
            stamp = (meta.st_size, meta.st_mtime_ns)
        except OSError:
            stamp = None
        with self.lock:
            if self.closed.is_set():
                return 503, dict(message="桌面复核会话已结束")
            if self.active is not None:
                if self.active is project and settings == project.settings:
                    return 202, project.status.copy()
                return 409, dict(message="已有复核任务正在计算，请稍后再应用")
            if (
                project.settings == settings
                and project.experiment_stamp == stamp
                and project.status["status"] == "done"
                and project.result_available()
            ):
                return 200, project.status.copy()
            if not self.task_lock.acquire(blocking=False):
                return 409, dict(message="桌面已有任务正在运行，请等待完成后再开始")
            self.window_preview.cancel()
            self.job += 1
            self.cancelled.clear()
            project.settings = settings
            project.experiment_stamp = stamp
            project.status = dict(
                status="running", message="正在准备任务", completed=0, total=0, countLabel="", job=self.job
            )
            self.active = project
            # A cancelled analysis must finish its own atomic staging cleanup when the window closes.
            self.worker = threading.Thread(
                target=self._work, args=(project, settings), name="GUV apply review", daemon=False
            )
            try:
                self._emit(project)
                self.worker.start()
            except RuntimeError:
                self.active = None
                project.status.update(status="error", message="无法启动后台任务，请稍后重试")
                self._emit(project)
                self.task_lock.release()
                return 503, project.status.copy()
            return 202, project.status.copy()

    def _work(self, project, settings):
        def progress(n, total, message):
            with self.lock:
                if self.cancelled.is_set() or self.closed.is_set():
                    return
                project.status.update(
                    completed=int(n),
                    total=int(total),
                    message=str(message),
                    countLabel=progress_unit(message),
                )
                self._emit(project)

        try:
            if self.closed.is_set():
                return
            from contextlib import nullcontext

            from guvstudio.review.apply import apply

            with self.shared_workers.bind() if self.shared_workers is not None else nullcontext():
                if settings["action"] == "contour":
                    cached = self.contour_preview.take(project.root)
                    output = Path(apply(project.root, settings, progress, self.cancelled.is_set,
                                        contour_snapshot=cached))
                else:
                    self.contour_preview.take(None)
                    # A preview is immutable until handed to a single analysis job.
                    snapshot = (
                        self.region_preview.take(project.root) if settings["action"] == "full" else None
                    )
                    extra = dict(contour_snapshot=snapshot) if snapshot is not None else {}
                    if "_regionCalibration" in settings:
                        request = dict(settings)
                        evidence = request.pop("_regionCalibration")
                        output = Path(
                            apply(
                                project.root,
                                request,
                                progress,
                                self.cancelled.is_set,
                                region_calibration=evidence,
                                **extra,
                            )
                        )
                    else:
                        output = Path(apply(project.root, settings, progress, self.cancelled.is_set, **extra))
            page, message = {
                "trial": ("GUV预览.html", "试跑完成"),
                "full": ("单球原图与轨迹.html", "全段测量完成，请复核"),
                "confirm": ("正式统计/index.html", "已确认并导出正式统计"),
                "contour": ("单球原图与轨迹.html", "轮廓已保存，已更新测量与统计"),
            }[settings["action"]]
            if output == project.root and settings["action"] != "confirm":
                message = "参数和名单未变，继续使用当前项目"
            with self.lock:
                if self.closed.is_set():
                    return
                url = self._url(output, page)
                project.output = output
                project.output_page = page
                project.status.update(
                    status="done", url=url, message=message, completed=1, total=1, countLabel=""
                )
                self._emit(project, output)
            if self.notify:
                try:
                    self.notify(output, settings["action"])
                except Exception:
                    logging.getLogger(__name__).exception("Unable to notify the desktop review window")
        except Exception as err:
            with self.lock:
                from guvstudio.core.models import Cancelled

                project.status.update(
                    status="cancelled" if isinstance(err, Cancelled) else "error",
                    message=str(err) or "未能应用设置",
                    countLabel="",
                )
                if not self.closed.is_set():
                    self._emit(project)
        finally:
            with self.lock:
                self.active = None
                self.task_lock.release()

    def close(self):
        self.window_preview.cancel()
        with self.lock:
            if self.closed.is_set():
                return
            self.closed.set()
            self.cancelled.set()
            server = self.server
            worker = self.worker
            self.active = None
            self.projects.clear()
            self.by_root.clear()
        if server is not None:
            server.shutdown()
            server.server_close()
            self.listener.join(timeout=1)
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=0.3)


def progress_unit(message):
    if message.startswith(("检测 · ", "复用初检候选 · ")):
        return "已处理帧"
    if message.startswith("相邻帧运动 · "):
        return "本视野已比对帧对"
    if message.startswith("逐帧关联 · "):
        return "本方案已关联帧"
    if message.startswith("原图轮廓测量 · "):
        return "本视野已核对轮廓帧"
    if message.startswith("复核追踪方案 · "):
        return "已计算方案"
    if message.startswith(("原位邻域寻回 · ", "整段连续追踪（首遍） · ", "整段连续追踪（回扫） · ")):
        return "本轮检查帧"
    if message.startswith("逐帧定量 · "):
        return "本视野已定量帧"
    if message.endswith(" 帧统计"):
        return "已统计帧"
    return ""
