"""Replace a local job record or index without exposing a partially written file."""

import json
import os
import time
import uuid
from contextlib import contextmanager


@contextmanager
def status_access(path, *, writing=False):
    """Coordinate only the short status snapshot read/replace, never the computation.

    On Windows the destination of os.replace can be temporarily unavailable to
    concurrent readers. Keep the lock on a separate, stable byte range. Windows
    releases byte-range locks if a client disconnects or a worker exits.
    """
    if os.name != "nt" or path.name != "status.json":
        yield
        return
    import msvcrt

    lock = path.with_name("progress.lock")
    if lock.is_symlink():
        raise PermissionError("Invalid progress lock")
    if not writing and not lock.exists():
        # Backward-compatible reads of jobs created before the lock existed.
        yield
        return
    with lock.open("a+b" if writing else "rb") as gate:
        deadline = time.monotonic() + 0.5
        while True:
            gate.seek(0)
            try:
                msvcrt.locking(gate.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.002)
        try:
            yield
        finally:
            gate.seek(0)
            msvcrt.locking(gate.fileno(), msvcrt.LK_UNLCK, 1)


def atomic_write(path, data):
    tmp = path.with_name(uuid.uuid4().hex + ".writing")
    try:
        with tmp.open("xb") as stream:
            stream.write(data)
        # A concurrent Windows reader may still have the previous file open.
        for delay in (0.015, 0.05, 0.15, 0.35, None):
            try:
                with status_access(path, writing=True):
                    tmp.replace(path)
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf8"))
