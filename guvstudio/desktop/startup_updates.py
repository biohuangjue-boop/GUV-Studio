"""Opt-in single startup notification. Manual installation is always a separate, verified action."""

import json
import os
import time
import uuid
from queue import Empty, Queue
from threading import Event, Thread

from guvstudio import __version__, updates
from guvstudio.project.registry import local_folder

DAY = 24 * 60 * 60


class StartupNotice:
    def __init__(self, root):
        self.root = root
        self.path = local_folder("preferences") / "update-check.json"
        self.enabled = False
        self.latest = None
        self.last = 0
        self.timer = None
        self.cancel = Event()
        self.result = Queue()
        self.buttons = set()
        try:
            if self.path.is_file() and self.path.stat().st_size < 2048:
                data = json.loads(self.path.read_text("utf8"))
                if isinstance(data, dict) and data.get("enabled") is True:
                    last = data.get("last", 0)
                    if type(last) not in (int, float) or not 0 <= last <= time.time():
                        last = 0
                    version = data.get("latest")
                    if version:
                        updates.version_number(version)
                    self.last, self.latest, self.enabled = last, version, True
        except (OSError, ValueError, updates.UpdateError):
            pass
        if self.enabled and self.due():
            self.timer = self.root.after(2400, self.start)

    def register(self, button):
        self.buttons.add(button)
        button.bind("<Destroy>", lambda e: self.buttons.discard(button), add="+")
        self.refresh()

    def due(self):
        return self.enabled and time.time() - self.last >= DAY

    def refresh(self):
        newer = self.latest and updates.version_number(self.latest) > updates.version_number(__version__)
        for button in self.buttons:
            button.configure(text=("发现新版" if newer else "检查更新"))

    def _write(self):
        data = dict(enabled=self.enabled, latest=self.latest, last=int(self.last))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            temp.write_text(json.dumps(data), "utf8")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def toggle(self, enabled):
        previous = self.enabled
        self.enabled = bool(enabled)
        try:
            self._write()
        except OSError:
            self.enabled = previous
            raise
        if not self.enabled:
            self.close()
        self.refresh()

    def record(self, release):
        if release is not None:
            self.latest = release.version
        self.last = time.time()
        if self.enabled:
            try:
                self._write()
            except OSError:
                pass
        self.refresh()

    def start(self):
        self.timer = None
        if not self.due() or self.cancel.is_set():
            return
        cancel, result = self.cancel, self.result

        def worker():
            try:
                release = updates.check_latest(cancel)
            except Exception:
                release = None
            if not cancel.is_set():
                result.put(release)

        Thread(target=worker, name="GUV startup version check", daemon=True).start()
        self.poll()

    def poll(self):
        self.timer = None
        if not self.enabled or self.cancel.is_set():
            return
        try:
            self.record(self.result.get_nowait())
        except Empty:
            self.timer = self.root.after(200, self.poll)

    def close(self):
        self.cancel.set()
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
