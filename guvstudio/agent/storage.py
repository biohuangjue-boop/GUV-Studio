"""Replace a local job record or index without exposing a partially written file."""

import json
import time
import uuid


def atomic_write(path, data):
    tmp = path.with_name(uuid.uuid4().hex + ".writing")
    try:
        with tmp.open("xb") as stream:
            stream.write(data)
        # A concurrent Windows reader may still have the previous file open.
        for delay in (0.015, 0.05, 0.15, 0.35, None):
            try:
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
