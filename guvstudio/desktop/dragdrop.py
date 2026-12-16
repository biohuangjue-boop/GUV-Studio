"""Accept Explorer file drops on a Tk top-level window on Windows."""

import ctypes
from ctypes import wintypes


class FileDrop:
    def __init__(self, root, callback):
        self.root = root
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
                    root.after_idle(lambda: callback(paths))
            finally:
                finish(wparam)
            return 0

        self.handler = handler
        self.previous = self.set_proc(window, -4, ctypes.cast(handler, ctypes.c_void_p))
        if not self.previous:
            raise ctypes.WinError(ctypes.get_last_error())
        self.accept(window, True)

    def close(self):
        self.accept(self.handle, False)
        self.set_proc(self.handle, -4, self.previous)
