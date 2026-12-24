"""Accept native file drops on the desktop window."""

import ctypes
import sys
from collections import deque


def attach(root, callback):
    if sys.platform == "darwin":
        return FinderDrop(root, callback)
    return FileDrop(root, callback)


class FinderDrop:
    def __init__(self, root, callback):
        self.root = root

        def dropped(event):
            paths = root.tk.splitlist(event.data)
            root.after_idle(callback, paths)
            return "copy"

        root.drop_target_register("DND_Files")
        root.dnd_bind("<<Drop>>", dropped)

    def close(self):
        # Aqua tkdnd releases the native drop target when Tk destroys the window.
        self.root.unbind("<<Drop>>")


class FileDrop:
    def __init__(self, root, callback):
        from ctypes import wintypes

        self.root = root
        self._pending = deque()
        self._callback = callback
        root.update_idletasks()
        self.handle = int(root.tk.call("wm", "frame", root._w), 0)
        user = ctypes.WinDLL("user32", use_last_error=True)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        pointer = ctypes.c_ssize_t
        wndproc = ctypes.WINFUNCTYPE(pointer, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.set_proc = user.SetWindowLongPtrW
        self.set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        self.set_proc.restype = ctypes.c_void_p
        invoke = user.CallWindowProcW
        invoke.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        invoke.restype = pointer
        self.accept = shell.DragAcceptFiles
        self.accept.argtypes = [wintypes.HWND, wintypes.BOOL]
        query = shell.DragQueryFileW
        query.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        query.restype = wintypes.UINT
        finish = shell.DragFinish
        finish.argtypes = [wintypes.HANDLE]
        window = ctypes.cast(self.handle, ctypes.c_void_p)

        @wndproc
        def handler(hwnd, message, wparam, lparam):
            if message != 0x233:
                return invoke(self.previous, hwnd, message, wparam, lparam)
            try:
                paths = []
                for i in range(query(wparam, 0xFFFFFFFF, None, 0)):
                    n = query(wparam, i, None, 0)
                    value = ctypes.create_unicode_buffer(n + 1)
                    query(wparam, i, value, n + 1)
                    paths.append(value.value)
                if paths:
                    # The native callback may be nested inside Tcl's own wait loop.
                    # Re-entering Tk here can abort the entire interpreter.
                    self._pending.append(tuple(paths))
            finally:
                finish(wparam)
            return 0

        self.handler = handler
        self.previous = self.set_proc(window, -4, ctypes.cast(handler, ctypes.c_void_p))
        if not self.previous:
            raise ctypes.WinError(ctypes.get_last_error())
        self.accept(window, True)

    def dispatch(self):
        # Each import may begin a background probe. Leave any following batches
        # in the queue until the window is ready for the next one.
        if self._pending:
            self._callback(self._pending.popleft())

    def close(self):
        self._pending.clear()
        self.accept(self.handle, False)
        self.set_proc(self.handle, -4, self.previous)
