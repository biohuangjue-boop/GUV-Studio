"""Exercise desktop project isolation and the shared compute budget with synthetic inputs."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.core.models import Cancelled, MAX_WORKERS, Options, validate_workers
from guvstudio.core.workers import SharedWorkers, analysis_pool
from guvstudio.desktop.compute_usage import ProcessLoad
from guvstudio.desktop.startup_updates import StartupNotice
from guvstudio.desktop.window import App


class SharedBudget(unittest.TestCase):
    @patch("guvstudio.desktop.compute_usage.time.monotonic", side_effect=[4, 5, 6, 7, 8])
    def test_meter_counts_only_cpu_deltas_and_handles_worker_exit(self, _clock):
        read = Mock(side_effect=[
            (10, {0: 5, **{k: 0.2 for k in range(1, 11)}}),
            (10, {0: 5, **{k: 1.2 for k in range(1, 11)}}),
            (0, {0: 5.5}),
            (1, {0: 5.6}),  # a closed handle, no estimate
            (0, {0: 5.7}),
            OSError("finished"),
        ])
        meter = ProcessLoad(read=read, total=24)
        self.assertIsNone(meter.sample().percent)
        load = meter.sample()
        self.assertEqual((load.workers, load.percent), (10, 42))
        self.assertAlmostEqual(load.cores, 10)
        self.assertAlmostEqual(meter.sample().cores, .5)
        self.assertIsNone(meter.sample().percent)
        self.assertIsNone(meter.sample().percent)
        self.assertIsNone(meter.sample())
        self.assertIsNone(meter.last)

    def test_limit_and_memory_guard(self):
        from guvstudio.core.runtime import analysis_pool_size

        self.assertEqual(Options.workers, 10)
        self.assertEqual(validate_workers(32), MAX_WORKERS)
        for bad in (True, 0, -1, 33):
            with self.assertRaises(ValueError):
                validate_workers(bad)
        with patch("guvstudio.core.runtime.available_memory", return_value=1400 * 1024**2):
            self.assertEqual(analysis_pool_size(32, [dict(width=4000, height=4000, times=range(300))]), 1)

    def test_lease_isolation_and_reuse(self):
        group = SharedWorkers(4, factory=ThreadPoolExecutor)
        stop = Event()

        def check():
            if stop.is_set():
                raise Cancelled("only first")

        with group.bind(), patch("guvstudio.core.runtime.analysis_pool_size", return_value=4):
            # A one-frame project must not permanently constrain a concurrent long one.
            with analysis_pool(1, check, None, [dict()]) as small:
                with analysis_pool(10, lambda: None, None) as large:
                    self.assertEqual(group.state(), (2, 4, 4))
                    self.assertIs(small.executor, large.executor)
                    self.assertEqual((small.limit, large.limit), (1, 4))
                    self.assertEqual(small.submit(sum, [1, 2]).result(4), 3)
                    stop.set()
                    with self.assertRaises(Cancelled):
                        small.submit(sum, [])
                    self.assertEqual(large.submit(sum, [8]).result(4), 8)
                self.assertEqual(group.state(), (1, 4, 4))
        self.assertEqual(group.state(), (0, 0, 4))
        group.configure(2)
        with group.acquire(8, lambda: None) as next_run:
            self.assertEqual(next_run.limit, 2)
            self.assertIsNot(small.executor, next_run.executor)
        with analysis_pool(2, lambda: None, ThreadPoolExecutor) as cli:
            self.assertIsInstance(cli, ThreadPoolExecutor)

    def test_one_failed_job_does_not_close_others(self):
        group = SharedWorkers(2, factory=ThreadPoolExecutor)
        with group.acquire(2, lambda: None) as first:
            with self.assertRaises(ZeroDivisionError), group.acquire(1, lambda: None) as second:
                second.submit(lambda: 1 / 0).result(4)
            self.assertEqual(group.state(), (1, 2, 2))
            self.assertEqual(first.submit(max, [3, 9]).result(4), 9)
        self.assertIsNone(group.pool)


class NoticeChecks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patched = patch.dict(os.environ, {"LOCALAPPDATA": temp.name})
        patched.start()
        self.addCleanup(patched.stop)
        self.root = Mock()

    @patch("guvstudio.desktop.startup_updates.updates.check_latest")
    def test_opt_in_offline_throttle_and_indicator(self, latest):
        notice = StartupNotice(self.root)
        self.assertFalse(notice.enabled)
        notice.start()
        latest.assert_not_called()
        self.root.after.assert_not_called()
        notice.toggle(True)
        again = StartupNotice(self.root)
        self.assertTrue(again.due())
        self.root.after.assert_called_once()
        again.close()
        notice.record(SimpleNamespace(version="99.0.0"))
        third = StartupNotice(self.root)
        self.assertFalse(third.due())
        b = Mock()
        third.register(b)
        b.configure.assert_called_with(text="发现新版")
        third.toggle(False)
        self.assertFalse(StartupNotice(self.root).enabled)
        latest.assert_not_called()

    def test_invalid_preferences_are_ignored(self):
        saved = StartupNotice(self.root)
        saved.path.parent.mkdir(parents=True, exist_ok=True)
        for bad in ('{"enabled":true, "latest":"bad"}', '{}', 'broken'):
            saved.path.write_text(bad, encoding="utf8")
            self.assertFalse(StartupNotice(self.root).enabled)


class DesktopProjects(unittest.TestCase):
    def test_two_tabs_one_budget_and_independent_controls(self):
        with (TemporaryDirectory() as td, patch.dict(os.environ, {"LOCALAPPDATA": td}),
              patch("guvstudio.desktop.window.updates.cleanup_cache")):
            root = tk.Tk()
            root.withdraw()
            errors = []
            root.report_callback_exception = lambda *exc: errors.append(exc)
            first = App(root)
            desk = first.desk
            try:
                first.directory.set(td)
                first.simple.strength_value.set(12)
                first.simple.limit_enabled.set(True)
                first.simple.limit_value.set("7")
                desk.add.invoke()
                second = desk.active
                self.assertIsNot(second, first)
                self.assertEqual(second.directory.get(), td)
                self.assertFalse(second.simple.limit_enabled.get())
                self.assertEqual(first.simple.strength_value.get(), 12)
                self.assertNotEqual(first.simple.strength_value.get(), second.simple.strength_value.get())
                desk.accelerate.invoke()
                self.assertEqual(first.worker_count(), min(MAX_WORKERS, desk.logical))
                desk.worker_var.set("16")
                for i, panel in enumerate((first, second)):
                    self.assertEqual(panel.worker_count(), 16)
                    file = Path(td) / f"data_{i}.png"
                    Image.new("L", (96, 80), i).save(file)
                    panel.add([file])
                root.update_idletasks()
                self.assertEqual(desk.ready(), [first, second])
                self.assertNotEqual(first.sources, second.sources)
                self.assertIsNot(first.task_lock, second.task_lock)
                with (patch.object(first.simple, "primary") as one,
                      patch.object(second.simple, "primary") as two):
                    desk.all_button.invoke()
                    one.assert_called_once()
                    two.assert_called_once()
                first.set_busy("simple_full")
                desk.refresh()
                self.assertTrue(desk.running())
                if sys.platform == "win32":
                    self.assertIsNotNone(desk.sample_timer)
                self.assertEqual(str(desk.worker_box["state"]), "disabled")
                self.assertFalse(desk.remove(first, ask=False))
                self.assertEqual(desk.ready(), [second])
                with patch.object(first, "request_cancel") as cancel:
                    desk.cards[first].action.invoke()
                    cancel.assert_called_once()
                self.assertIs(desk.active, second)
                self.assertFalse(second.cancelling.is_set())
                first.set_busy()
                first.cancelling.set()
                first.status.set("任务已取消")
                self.assertEqual(desk.ready(), [second])
                self.assertEqual(desk.cards[first].choice()[1], "重试")
                self.assertTrue(desk.remove(first, ask=False))
                self.assertIsNone(desk.sample_timer)
                self.assertIs(desk.active, second)
                root.update_idletasks()
                self.assertFalse(errors)
            finally:
                for panel in desk.cards:
                    if panel.busy:
                        panel.set_busy()
                first.close()


if __name__ == "__main__":
    unittest.main()
