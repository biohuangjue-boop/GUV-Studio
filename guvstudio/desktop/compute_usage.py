"""Live CPU time for this desktop and its own computation processes on Windows."""

from dataclasses import dataclass
import os
import sys
import time


@dataclass(frozen=True)
class Load:
    workers: int
    percent: int | None
    cores: float | None


def _read_windows():
    # Never enumerate unrelated processes or sample the entire machine's workload.
    import ctypes
    from ctypes import wintypes
    from multiprocessing import active_children

    times = ctypes.windll.kernel32.GetProcessTimes
    children = active_children()
    seconds = {os.getpid(): time.process_time()}
    for child in children:
        try:
            pid, handle = child.pid, child.sentinel
        except ValueError:
            # A worker just finished, and its owner has already closed the handle.
            continue
        stamps = (ctypes.c_ulonglong * 4)()
        if times(wintypes.HANDLE(handle), *(ctypes.byref(stamps, n * 8) for n in range(4))):
            seconds[pid] = (stamps[2] + stamps[3]) * 1e-7
    return len(children), seconds


class ProcessLoad:
    """Measure changes in CPU seconds per elapsed second. No polling while idle."""

    def __init__(self, *, read=None, total=None):
        self.read = read or (_read_windows if sys.platform == "win32" else None)
        self.total = total or os.cpu_count() or 1
        self.last = None

    def reset(self):
        self.last = None

    def sample(self):
        if self.read is None:
            return None
        try:
            workers, seconds = self.read()
        except (ValueError, OSError, RuntimeError, AttributeError):
            self.reset()
            return None
        now = time.monotonic()
        previous = self.last
        self.last = (now, seconds)
        if len(seconds) != workers + 1:
            self.reset()
            return Load(workers, None, None)
        if previous is None or now - previous[0] < 0.25:
            return Load(workers, None, None)
        since, before = previous
        # Exited workers are no longer sampled. Do not subtract their lifetime CPU
        # time from surviving workers or ascribe their work to another project.
        delta = sum(max(0.0, value - before.get(key, 0.0)) for key, value in seconds.items())
        cores = min(float(self.total), delta / (now - since))
        return Load(workers, round(100 * cores / self.total), cores)
