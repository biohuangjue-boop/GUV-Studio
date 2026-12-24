"""Desktop frame jobs share one bounded process pool. CLI runs remain independent."""

from concurrent.futures import ProcessPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar
from threading import BoundedSemaphore, Condition, RLock

from guvstudio.core.models import validate_workers

_ACTIVE = ContextVar("guv_shared_workers", default=None)


class _Lease:
    """Only cancel or drain this project's submitted futures, including on error."""

    def __init__(self, executor, limit, capacity, cancel):
        self.executor = executor
        self.capacity = capacity
        self.limit = min(limit, capacity)
        self.cancel = cancel
        self.slots = BoundedSemaphore(self.limit)
        self.lock = RLock()
        self.futures = set()

    def submit(self, fn, *args, **kwargs):
        while not self.slots.acquire(timeout=0.12):
            self.cancel()
        try:
            self.cancel()
            task = self.executor.submit(fn, *args, **kwargs)
        except BaseException:
            self.slots.release()
            raise
        with self.lock:
            self.futures.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task):
        with self.lock:
            self.futures.discard(task)
        self.slots.release()

    def settle(self):
        with self.lock:
            pending = list(self.futures)
        for future in pending:
            future.cancel()
        if pending:
            wait(pending)


class SharedWorkers:
    """Bind only to an individual analysis thread, never share Tk state with a worker."""

    def __init__(self, capacity, factory=ProcessPoolExecutor):
        self.lock = Condition()
        self.closing = False
        self.factory = factory
        self.requested = validate_workers(capacity)
        self.pool = None
        self.capacity = self.clients = self.peak_clients = 0

    def configure(self, requested):
        # Existing workers finish under their original cap. Never grow a live pool.
        with self.lock:
            self.requested = validate_workers(requested)

    def state(self):
        with self.lock:
            return self.clients, self.capacity, self.requested

    @contextmanager
    def bind(self):
        token = _ACTIVE.set(self)
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    @contextmanager
    def acquire(self, limit, cancel, *, plans=None):
        limit = validate_workers(limit)
        cancel()
        with self.lock:
            while self.closing:
                self.lock.wait(0.12)
                cancel()
            if self.pool is None:
                # A short trial may join first. Cap the pool by machine resources,
                # not the trial's three frames. The executor starts workers on
                # demand. Each lease still enforces its own image and task limits.
                capacity = min(self.requested, limit)
                if plans:
                    from guvstudio.core.runtime import analysis_pool_size

                    capacity = analysis_pool_size(self.requested, plans)
                self.pool = self.factory(max_workers=capacity)
                self.capacity = capacity
            self.clients += 1
            self.peak_clients = max(self.peak_clients, self.clients)
            lease = _Lease(self.pool, min(self.requested, limit), self.capacity, cancel)
        try:
            yield lease
        finally:
            try:
                lease.settle()
            finally:
                old = None
                with self.lock:
                    self.clients -= 1
                    if not self.clients:
                        old, self.pool = self.pool, None
                        self.closing = True
                if old is not None:
                    # Keep the UI responsive while shutdown joins the worker processes.
                    try:
                        old.shutdown(wait=True)
                    finally:
                        with self.lock:
                            self.capacity = 0
                            self.closing = False
                            self.lock.notify_all()


@contextmanager
def analysis_pool(limit, cancel, executor, plans=None):
    manager = _ACTIVE.get()
    if manager is None:
        with executor(max_workers=limit) as pool:
            yield pool
    else:
        with manager.acquire(limit, cancel, plans=plans) as pool:
            yield pool


@contextmanager
def frame_pool(job, executor, plans=None):
    manager = _ACTIVE.get()
    if manager is None or job.request.live:
        if job.request.review:
            job.progress(
                0, job.total, f"准备计算 · 本次进程池 {job.workers} · 设置上限 {job.options.workers}"
            )
        with executor(max_workers=job.workers) as pool:
            yield pool
        return
    with manager.acquire(job.workers, job.cancel, plans=plans) as pool:
        job.workers = pool.limit
        job.progress(
            0, job.total,
            f"准备计算 · 共享上限 {pool.capacity} · 本项目最多 {job.workers} 个进程",
        )
        yield pool
