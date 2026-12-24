"""Bounded, field-local storage for decoded planes that do not fit in the RAM cache."""

import os
import shutil
import tempfile
import zlib
from contextlib import suppress

import numpy as np

MIB = 1024**2


class TemporaryPlanes:
    """Use a private auto-deleting file. A read failure falls back to the original image."""

    def __init__(self, directory):
        self.directory = directory
        self._private = None
        self.file = None
        self.entries = {}
        self.used = self.hits = 0
        self.limit = 0
        self.disabled = False

    def put(self, key, raw):
        if self.disabled or key in self.entries or raw.dtype.hasobject or raw.nbytes <= 0:
            return
        try:
            if self.file is None:
                # On Windows the output may be visible to a whole team. Keep
                # uncompressed source planes in a private, per-job temp directory.
                if os.name == "nt":
                    self._private = tempfile.TemporaryDirectory(prefix="GUV-planes-")
                    self.directory = self._private.name
                free = shutil.disk_usage(self.directory).free
                self.limit = min(1024 * MIB, max(0, free - 2048 * MIB) // 4)
                if self.limit < raw.nbytes:
                    self.close()
                    return
                self.file = tempfile.TemporaryFile(
                    mode="w+b", dir=self.directory, prefix=".guv-planes-", buffering=0
                )
            if self.used + raw.nbytes > self.limit:
                return
            data = memoryview(np.ascontiguousarray(raw)).cast("B")
            self.file.seek(self.used)
            if self.file.write(data) != raw.nbytes:
                raise OSError("Short cache write")
            self.entries[key] = (self.used, raw.shape, raw.dtype, zlib.crc32(data))
            self.used += raw.nbytes
        except (MemoryError, OSError, ValueError, BufferError):
            self.close()

    def get(self, key):
        entry = self.entries.get(key)
        if entry is None:
            return None
        offset, shape, dtype, checksum = entry
        try:
            self.file.seek(offset)
            raw = np.empty(shape, dtype=dtype)
            if self.file.readinto(raw) != raw.nbytes or zlib.crc32(raw) != checksum:
                raise OSError("Incomplete cached plane")
        except (MemoryError, OSError, ValueError, BufferError):
            self.close()
            return None
        self.hits += 1
        return raw

    def close(self):
        self.disabled = True
        self.entries.clear()
        if self.file is not None:
            with suppress(OSError):
                self.file.close()
            self.file = None
        if self._private is not None:
            with suppress(OSError):
                self._private.cleanup()
            self._private = None
