"""Bounded frame scheduling, cancellation and timings shared across the pipeline."""

import csv
import json
import os
from collections import deque
from concurrent.futures import FIRST_COMPLETED, wait
from time import perf_counter

from guvstudio.imaging import sources as source_io


def available_memory():
    if os.name != "nt":
        return None
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("load", ctypes.c_ulong),
            ("total", ctypes.c_ulonglong),
            ("available", ctypes.c_ulonglong),
            ("commit_limit", ctypes.c_ulonglong),
            ("commit_available", ctypes.c_ulonglong),
            ("remaining", ctypes.c_ulonglong * 3),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        # Windows may have free physical pages but reject a new allocation
        # because total committed bytes already approach the paging limit.
        return min(status.available, status.commit_available)
    return None


class TrackingImages:
    """Private field cache shared by gap checks and alternate fits.

    Repeated sequential reads can evict a whole movie from a conventional LRU
    on each pass. Retain only the leading subset which fits in the byte budget.
    """

    def __init__(self, budget=None, *, locator=None, frames=0, temporary=None):
        self.dynamic = budget is None
        if budget is None:
            available = available_memory()
            mib = 1024**2
            budget = (
                128 * mib if available is None else min(1024 * mib, max(0, (available - 1536 * mib) // 4))
            )
        self.remaining = budget
        self.locator = locator
        self.frames = frames
        self.cached_locator = 0
        self.values = {}
        self.hits = self.loads = 0
        self.peak = self.used = 0
        self.temporary = None
        if temporary is not None and frames > 1:
            from guvstudio.core.temporary_planes import TemporaryPlanes

            self.temporary = TemporaryPlanes(temporary)

    def close(self):
        self.values.clear()
        if self.temporary is not None:
            self.temporary.close()

    def _overflow(self, key, raw):
        if self.temporary is not None and raw is not None:
            self.temporary.put(key, raw)
        return raw

    def get(self, key, load):
        if self.dynamic and self.remaining + self.used and (self.hits + self.loads) % 16 == 0:
            available = available_memory()
            if available is not None and available < 1024**3:
                self.values.clear()
                self.remaining = self.used = 0
        if key in self.values:
            self.hits += 1
            return self.values[key]
        if self.temporary is not None:
            cached = self.temporary.get(key)
            if cached is not None:
                self.hits += 1
                return cached
        self.loads += 1
        raw = load()
        if raw is not None and 0 < raw.nbytes <= self.remaining:
            # Keep a complete sweep of the locator before caching a second dye.
            # A few additional planes must not displace repeatedly checked rims.
            primary = self.locator is not None and key[1] == self.locator
            if not primary and self.locator is not None:
                reserve = max(0, self.frames - self.cached_locator) * raw.nbytes
                if raw.nbytes + reserve > self.remaining:
                    return self._overflow(key, raw)
            if raw.base is not None:
                try:
                    raw = raw.copy()
                except MemoryError:
                    return raw
            self.values[key] = raw
            if primary:
                self.cached_locator += 1
            self.remaining -= raw.nbytes
            self.used += raw.nbytes
            self.peak = max(self.used, self.peak)
            return raw
        return self._overflow(key, raw)


def tracking_plane(plan, t, channel):
    from guvstudio.imaging import sources as source_io

    src = plan["source"]

    def load():
        return source_io.source_data(src).plane(plan["scene"], src.z, plan["times"][t], channel)

    cache = plan.get("_tracking_images")
    return load() if cache is None else cache.get((plan["times"][t], channel), load)


def _drain(tasks, cancel):
    remaining = set(tasks)
    while remaining:
        cancel()
        _, remaining = wait(remaining, timeout=0.15)
    cancel()


def completed_jobs(pool, limit, function, jobs, cancel):
    """Submit at most limit jobs, honour cancellation before reading more pixels.

    Each job is (context, args, kwargs). Results may arrive out of order. Callers
    store them at their original positions before any time-dependent computation.
    """
    if limit < 1:
        raise ValueError("并发限制应大于 0")
    pending = {}
    work = iter(jobs)
    try:
        while True:
            while len(pending) < limit:
                cancel()
                try:
                    context, args, kwargs = next(work)
                except StopIteration:
                    break
                pending[pool.submit(function, *args, **kwargs)] = (context, args, kwargs)
            if not pending:
                return
            finished, _ = wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
            for task in finished:
                cancel()
                context, args, kwargs = pending.pop(task)
                try:
                    result = task.result()
                except MemoryError:
                    # Only independent frame jobs use this queue. Drain peers,
                    # retry once alone and never advance past a failed frame.
                    limit = 1
                    _drain(pending, cancel)
                    retry = pool.submit(function, *args, **kwargs)
                    _drain([retry], cancel)
                    result = retry.result()
                yield context, result
                del result
            finished.clear()
    finally:
        for task in pending:
            task.cancel()


def ordered_frames(pool, limit, fn, work, cancel):
    """Bound uncommitted frames and preserve time order even on uneven workloads."""
    if limit < 1:
        raise ValueError("并发限制应大于 0")
    pending = deque()

    def take():
        nonlocal limit
        task, context, args = pending[0]
        while not task.done():
            cancel()
            wait((task,), timeout=0.15)
        cancel()
        pending.popleft()
        try:
            return context, task.result()
        except MemoryError:
            limit = 1
            _drain([t for t, _, _ in pending], cancel)
            retry = pool.submit(fn, *args)
            _drain([retry], cancel)
            return context, retry.result()

    try:
        for context, args in work:
            cancel()
            if pool is None:
                yield context, fn(*args)
            else:
                if limit > 1:
                    available = available_memory()
                    if available is not None and available < 768 * 1024**2:
                        limit = 1
                while len(pending) >= limit:
                    yield take()
                if limit == 1:
                    yield context, fn(*args)
                else:
                    pending.append((pool.submit(fn, *args), context, args))
                    if len(pending) >= limit:
                        yield take()
        while pending:
            yield take()
    finally:
        for task, _, _ in pending:
            task.cancel()


class StageLog:
    """Measure nonoverlapping elapsed intervals. Worker times must never be added."""

    def __init__(self, initial, clock=perf_counter):
        self.clock = clock
        self.started = self.last = clock()
        self.active = (initial, "")
        self.records = []
        self.fields = {}

    def begin(self, name, key=""):
        now = self.clock()
        if self.active is not None:
            previous, field = self.active
            self.records.append((field, previous, now - self.last))
        self.last = now
        self.active = (name, key) if name else None

    def field(self, key, frames, cached, candidates, measured, calibration=""):
        self.fields[key] = dict(
            frames=int(frames),
            replayed=int(cached),
            candidates=int(candidates),
            observations=int(measured),
            calibration=calibration,
        )

    def save(self, stage, *, project, workers=None, plan=None):
        self.begin(None)
        summary = {}
        for _, name, seconds in self.records:
            summary[name] = summary.get(name, 0) + seconds
        data = dict(
            version=1,
            project=project,
            workers=workers,
            wallSeconds=round(self.last - self.started, 4),
            stages={key: round(seconds, 4) for key, seconds in summary.items()},
            fields=self.fields,
        )
        if plan is not None:
            data["updatePlan"] = plan
        with (stage / "计算记录.json").open("w", encoding="utf8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        with (stage / "results" / "各阶段耗时.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["视野", "处理阶段", "用时（秒）", "本次耗时占比（%）"])
            for field, name, seconds in self.records:
                writer.writerow(
                    [
                        field or "全局",
                        name,
                        round(seconds, 4),
                        round(100 * seconds / max(1e-9, self.last - self.started), 2),
                    ]
                )
        return data


def frame_concurrency(plan, workers):
    # Limit extra floating-point shape maps and decoded planes on large images.
    if getattr(source_io.source_data(plan["source"]), "kind", None) in ("视频", "动画"):
        return 1
    available = available_memory()
    budget = 768 * 1024**2
    if available is not None:
        budget = min(budget, max(0, available - 768 * 1024**2) // 2)
    return min(workers, max(1, budget // max(1, plan["width"] * plan["height"] * 36)))


def analysis_pool_size(requested, plans):
    """Keep room for the desktop and raw frames on memory-constrained Windows PCs."""
    cpu_count = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    limit = min(requested, cpu_count)
    available = available_memory()
    if available is None:
        return limit
    mib = 1024**2
    pixels = max(p["width"] * p["height"] for p in plans)
    per_worker = 384 * mib + 64 * pixels
    reserve = 1536 * mib if sum(len(p["times"]) for p in plans) > 100 else 1024 * mib
    budget = max(0, available - max(reserve, available // 4))
    return min(limit, max(1, budget // per_worker))
